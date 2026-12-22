"""Collect document-wide label, bibliography, figure and keyword evidence."""

import re

from scisvc.classification.annotations import (
    keyword_row_key,
)
from scisvc.classification.bibliography import (
    bibliography_line_regions,
    bibliography_spans,
)
from scisvc.classification.decision import classify_row
from scisvc.classification.figures import (
    FigureTextProvenance,
)
from scisvc.classification.people import has_readable_prose, is_author_line
from scisvc.classification.provenance import BibliographyProvenance, bibliography_row_key
from scisvc.classification.rows import (
    normalize_text,
)
from scisvc.classification.surface import (
    plain_text,
)


def _document_labels(document) -> set[str]:
    authors: set[str] = set()
    page_occurrences: dict[str, set[int]] = {}
    body_text: set[str] = set()
    for page_number, page in enumerate(document):
        # Text blocks use PyMuPDF's unrotated crop-box coordinates;
        # page.rect is rotation-aware and swaps width/height at 90/270°.
        height = float(page.cropbox.height)
        for block in page.get_text("blocks"):
            if len(block) < 5:
                continue
            text = str(block[4]).strip()
            # Layout detection can detach an author from the affiliation
            # printed immediately beneath it in the original PDF block.
            if page_number == 0 and block[1] < height / 2:
                name, _, affiliation = text.partition("\n")
                if (
                    affiliation
                    and is_author_line(name, allow_single=True)
                    and not classify_row(name, "plain text").should_translate
                    and classify_row(affiliation, "plain text").evidence == "affiliation"
                ):
                    authors.add(normalize_text(name))
            key = normalize_text(text)
            if len(key) < 8 or len(key) > 160 or not has_readable_prose(text):
                continue
            if block[3] <= height * 0.08 or block[1] >= height * 0.92:
                page_occurrences.setdefault(key, set()).add(page_number)
            else:
                body_text.add(key)
    return authors | {
        text
        for text, pages in page_occurrences.items()
        if len(pages) >= 2 and text not in body_text
    }


def _document_text_lines(document) -> list[tuple[int, str, float]]:
    lines: list[tuple[int, str, float]] = []
    for page_number, page in enumerate(document):
        for block in page.get_text("dict")["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                spans = line.get("spans", [])
                text = " ".join(span["text"] for span in spans).strip()
                if text and spans:
                    lines.append(
                        (page_number + 1, text, max(float(span["size"]) for span in spans))
                    )
    return lines


def _document_bibliography_rows(document) -> BibliographyProvenance:
    reference_lines: list[str] = []
    non_reference_lines: dict[int, list[str]] = {}
    lines = _document_text_lines(document)
    for (page_number, text, _size), inside in zip(
        lines, bibliography_line_regions(lines), strict=True
    ):
        key = bibliography_row_key(text)
        if key:
            if inside:
                reference_lines.append(key)
            else:
                non_reference_lines.setdefault(page_number, []).append(key)
    non_reference_text = tuple("".join(page_lines) for page_lines in non_reference_lines.values())
    exact = frozenset(
        row
        for row in reference_lines
        if not any(row in page_text for page_text in non_reference_text)
    )
    return BibliographyProvenance(exact, "".join(reference_lines), non_reference_text)


def _document_figure_rows(document) -> FigureTextProvenance:
    """Seed figure provenance with the full document line inventory.

    The layout model registers figure-interior lines as it reaches
    each page; the seeded per-page inventory is what lets a
    callback row prove every occurrence of its text on its page
    is inside a figure, even for pages layout has not processed
    yet, and what identifies a callback batch's page from its
    whole-line rows. Page numbers here are zero-based source
    pages, matching layout registration; _document_text_lines
    reports one-based pages.
    """
    page_keys: list[list[str]] = [[] for _ in range(document.page_count)]
    for page_number, text, _size in _document_text_lines(document):
        key = bibliography_row_key(text)
        if key and 1 <= page_number <= len(page_keys):
            page_keys[page_number - 1].append(key)
    return FigureTextProvenance(document_page_line_keys=page_keys)


def _document_keyword_rows(document) -> set[str]:
    rows: set[str] = set()
    for page in document:
        blocks = [
            block
            for block in page.get_text("blocks")
            if len(block) >= 7 and block[6] == 0 and block[4].strip()
        ]
        for index, heading in enumerate(blocks):
            heading_text = plain_text(str(heading[4]))
            inline = re.fullmatch(r"keywords?\s*:\s*(.+)", heading_text, re.IGNORECASE)
            if inline:
                rows.add(keyword_row_key(inline.group(1)))
                continue
            if not re.fullmatch(r"keywords?\s*:?", heading_text, re.IGNORECASE):
                continue
            lines = [line.strip() for line in str(heading[4]).splitlines() if line.strip()]
            if len(lines) > 1:
                rows.add(keyword_row_key(" ".join(lines[1:])))
                continue
            heading_height = float(heading[3]) - float(heading[1])
            for block in blocks[index + 1 :]:
                gap = float(block[1]) - float(heading[3])
                if gap < 0:
                    continue
                if gap > max(16.0, heading_height * 2.0):
                    break
                if abs(float(block[0]) - float(heading[0])) <= 24.0:
                    rows.add(keyword_row_key(str(block[4])))
                    break
    return {row for row in rows if row}


def _bibliography_spans(document) -> list[tuple[int, int | None]]:
    """Bibliography page spans of the full source document.

    Line-level extraction: a small-caps References heading shares
    its block with the first entries, so block text never
    full-matches the heading, while the heading line does.
    """
    return bibliography_spans(_document_text_lines(document))
