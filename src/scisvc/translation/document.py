"""Collect document-wide label, bibliography, figure and keyword evidence."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

import pymupdf

from scisvc.classification.annotations import (
    keyword_row_key,
)
from scisvc.classification.bibliography import (
    bibliography_line_regions,
    bibliography_prefix,
)
from scisvc.classification.decision import classify_row
from scisvc.classification.figures import (
    FigureTextProvenance,
)
from scisvc.classification.people import address_line, has_readable_prose, is_author_line
from scisvc.classification.provenance import BibliographyProvenance, bibliography_row_key
from scisvc.classification.rows import (
    normalize_text,
)
from scisvc.classification.surface import (
    DocumentVocabulary,
    plain_text,
)
from scisvc.inspection.pages import SourcePages
from scisvc.text_shape import URL_PATTERN
from scisvc.translation.formula_boxes import variable_accents
from scisvc.translation.graphics import labels
from scisvc.translation.source import punctuation_text
from scisvc.translation.structure import template_rows


def _document_labels(layouts) -> set[str]:
    authors: set[str] = set()
    page_occurrences: dict[str, set[int]] = {}
    body_text: set[str] = set()
    for page_number, (height, blocks) in enumerate(layouts):
        for block in blocks:
            if len(block) < 5:
                continue
            text = str(block[4]).strip()
            # Layout detection can detach an author from the affiliation
            # printed immediately beneath it in the original PDF block.
            if page_number == 0 and block[1] < height / 2:
                # A standalone address supplies layout evidence independent
                # of a callback which can merge names, affiliations and emails.
                if "@" in text:
                    for line in text.splitlines():
                        authors.update(address_line(normalize_text(line)))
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


type Line = tuple[int, str, float]


def _text_lines(number: int, blocks):
    for block in blocks:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            spans = line.get("spans", [])
            text = " ".join(span["text"] for span in spans).strip()
            if text and spans:
                yield block["number"], (number, text, max(float(span["size"]) for span in spans))


def _document_bibliography_rows(lines: list[Line], regions: list[bool]) -> BibliographyProvenance:
    reference_lines: list[str] = []
    non_reference_lines: dict[int, list[str]] = {}
    for (page_number, text, _size), inside in zip(lines, regions, strict=True):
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


def _document_figure_rows(lines: list[Line], page_count: int) -> FigureTextProvenance:
    """Seed figure provenance with the full document line inventory.

    The layout model registers figure-interior lines as it reaches
    each page; the seeded per-page inventory is what lets a
    callback row prove every occurrence of its text on its page
    is inside a figure, even for pages layout has not processed
    yet, and what identifies a callback batch's page from its
    whole-line rows. Page numbers here are zero-based source
    pages, matching layout registration; _text_lines
    reports one-based pages.
    """
    page_keys: list[list[str]] = [[] for _ in range(page_count)]
    for page_number, text, _size in lines:
        key = bibliography_row_key(text)
        if key and 1 <= page_number <= len(page_keys):
            page_keys[page_number - 1].append(key)
    return FigureTextProvenance(document_page_line_keys=page_keys)


def _document_keyword_rows(layouts) -> set[str]:
    rows: set[str] = set()
    for _, page_blocks in layouts:
        blocks = [
            block for block in page_blocks if len(block) >= 7 and block[6] == 0 and block[4].strip()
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


def _wrapped_urls(layer, blocks) -> dict[str, str]:
    """Use a printed line break only when the address exceeds its whole column."""
    breaks = {}
    for x, _, right, _, text, *_ in blocks:
        if "://" not in text:
            continue
        for match in URL_PATTERN.finditer(text):
            observed = match[0]
            if "\n" not in observed or not observed.lower().startswith(("http://", "https://")):
                continue
            # Searching the original spelling includes line breaks. Repeated
            # addresses and ambiguous font runs do not prove one long label.
            parts = observed.splitlines()
            runs = layer.search(observed, quads=False)
            if len(runs) == len(parts) and sum(run.width for run in runs) > right - x:
                breaks["".join(parts)] = " ".join(parts)
    return breaks


def selected_reference_prefix(document, first: int, last: int) -> int:
    """Only a count within the selected text layer leaves preflight."""
    if first == 1:
        return 0
    lines = []
    for number in range(1, last + 1):
        layer = document[number - 1].get_textpage(flags=pymupdf.TEXTFLAGS_TEXT)
        lines.extend(line for _, line in _text_lines(number, layer.extractDICT()["blocks"]))
    return bibliography_prefix(lines, first, last)


@dataclass(slots=True)
class DocumentContext:
    """Text and layout evidence for the authorized selection, independent of the PDF handle."""

    source: SourcePages
    labels: set[str]
    keywords: set[str]
    punctuation: str
    wrapped_urls: dict[str, str]
    vocabulary: DocumentVocabulary
    bibliography: BibliographyProvenance
    references_only: bool
    figures: FigureTextProvenance

    @classmethod
    def read(cls, document: pymupdf.Document, reference_prefix: int = 0) -> DocumentContext:
        pages = SourcePages()
        lines: list[Line] = []
        block_ids: list[tuple[int, int]] = []
        layouts = []
        wrapped_urls = {}
        for number, page in enumerate(document, 1):
            # Extract one text layer without image buffers. PyMuPDF block
            # coordinates refer to the unrotated crop box.
            layer = page.get_textpage(flags=pymupdf.TEXTFLAGS_TEXT)
            blocks = layer.extractBLOCKS()
            wrapped_urls.update(_wrapped_urls(layer, blocks))
            pages.add(page, layer.extractText(), blocks)
            if templates := template_rows(page, pages.texts[-1]):
                pages.templates[number] = templates
            if marks := Counter(pair for pair, _ in variable_accents(page)):
                pages.accents[number] = marks
            layouts.append((float(page.cropbox.height), blocks))
            text_blocks = layer.extractDICT()["blocks"]
            if angled := labels(text_blocks):
                pages.oblique[number] = angled
            for block_number, line in _text_lines(number, text_blocks):
                lines.append(line)
                block_ids.append((number, block_number))

        # Routing and final inspection must agree on the exact same lines.
        # A block straddling a section boundary is never exempt as a whole.
        if type(reference_prefix) is not int or not 0 <= reference_prefix <= len(lines):
            raise ValueError("invalid bibliography boundary")
        regions = [True] * reference_prefix + bibliography_line_regions(lines[reference_prefix:])
        outside = {block for block, inside in zip(block_ids, regions, strict=True) if not inside}
        references = set(block_ids) - outside
        pages.references = [
            {i for i, block in enumerate(blocks) if (number, block[5]) in references}
            for number, (_, blocks) in enumerate(layouts, 1)
        ]
        full_text = "\n".join(pages.texts)
        return cls(
            source=pages,
            labels=_document_labels(layouts),
            keywords=_document_keyword_rows(layouts),
            punctuation=punctuation_text(full_text),
            wrapped_urls=wrapped_urls,
            vocabulary=DocumentVocabulary.from_document_text(full_text),
            bibliography=_document_bibliography_rows(lines, regions),
            references_only=0 < reference_prefix == len(lines),
            figures=_document_figure_rows(lines, len(layouts)),
        )
