"""Collect document-wide label, bibliography, figure and keyword evidence."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

import pymupdf

from scisvc.classification.annotations import (
    _is_legal_notice,
    _is_venue_line,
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
from scisvc.classification.people import (
    address_line,
    has_readable_prose,
    indexed_affiliations,
    is_affiliation_line,
    is_author_line,
    is_contact_block,
)
from scisvc.classification.provenance import BibliographyProvenance, bibliography_row_key
from scisvc.classification.rows import (
    normalize_text,
)
from scisvc.classification.surface import (
    DocumentVocabulary,
    plain_text,
)
from scisvc.inspection.pages import SourcePages, hidden_blocks
from scisvc.inspection.rendered import example_strikes
from scisvc.protection import introduced_name, section_model_name
from scisvc.translation.callouts import marked_examples
from scisvc.translation.geometry import horizontal_rules, opening_abstract
from scisvc.translation.graphics import labels, printed_caption, unpainted
from scisvc.translation.grids import captioned_grids
from scisvc.translation.line_edges import printed_prefixes
from scisvc.translation.source import punctuation_text
from scisvc.translation.structure import documented_templates, listing_rows, printed_parameters


def _printed_addresses(page, blocks):
    """The layout engine drops link annotations from intermediate parts.

    Verify letter-spaced URL-only blocks against the actual local link
    before splitting. Do not use a hidden destination as displayed text.
    """
    links = None
    for i, block in enumerate(blocks):
        text = block[4]
        if "http" not in text.lower() or "://" in text:
            continue
        match = re.fullmatch(r"(?:\d+|[*†‡])?(https?://.+)", "".join(text.split()), re.I)
        if not match:
            continue
        if links is None:
            links = page.get_links()
        if any(a.get("uri") == match[1] and a["from"].intersects(block[:4]) for a in links):
            yield i


def _author_blocks(blocks, height):
    """Match the printed byline once for both layout and final position checks."""
    for end, block in enumerate(blocks):
        if not opening_abstract(block, height):
            continue
        # Sidebar metadata can share the address block's last baseline.
        # Count all readable text in it, even outside the detector box.
        for i in range(1, end - 1):
            names, places = blocks[i], blocks[i + 1]
            if not (-1 <= places[1] - names[3] <= 36 and places[3] <= block[1]):
                continue
            if is_author_line(names[4]) and indexed_affiliations(
                names[4],
                " ".join(line for line in places[4].splitlines() if has_readable_prose(line)),
            ):
                return range(i, i + 2)
        count = 0
        start = end
        top = block[1]
        # Work back to a complete block boundary. Leave the title and
        # any block containing other text under ordinary layout control.
        for i in range(end - 1, 0, -1):
            _, y, _, b, text = blocks[i][:5]
            if not -1 <= top - b <= 36:
                break
            for raw in reversed(text.splitlines()):
                if not (line := raw.strip()):
                    continue
                if count % 2 == 0:
                    if not is_affiliation_line(line):
                        break
                elif not is_author_line(line, allow_single=True):
                    break
                count += 1
            else:
                if count >= 4 and count % 2 == 0:
                    start = i
                top = y
                continue
            break
        return range(start, end)
    return ()


def _imprint_lines(lines):
    return all(
        not re.search(r"\b[a-z]{3,}\s+[a-z]{3,}\b", line)
        and (
            _is_venue_line(line)
            or re.match(r"Editors?:\s", line, re.I)
            or re.search(r"\b(?:Proceedings|Publishing|Publishers?|Press)\b", line)
        )
        for line in lines
    )


def _licensed_imprint(blocks, height):
    """Keep a signed license and its publisher beside their original artwork."""
    for i, block in enumerate(blocks):
        if block[1] < 0.8 * height or not re.match(r"\s*(?:©|Copyright\b)", block[4], re.I):
            continue
        lines = [s.strip() for s in block[4].splitlines() if s.strip()]
        # A license on its own line must identify itself. A neighbouring
        # sentence about the rights of a dataset is still body text.
        notice, *tail = lines
        if tail and re.match(
            r"(?:Licensed?\b|Creative Commons\b|All rights reserved\b)", tail[0], re.I
        ):
            notice = tail.pop(0)
        if not _is_legal_notice(notice) or not _imprint_lines(tail):
            continue
        if re.search(r"[a-z0-9][.!?]\s+\w", notice):
            continue
        yield i
        if i + 1 < len(blocks):
            following = blocks[i + 1]
            if (
                -1 <= following[1] - block[3] <= 10
                and block[0] <= following[0] < block[2]
                and _imprint_lines(following[4].strip().splitlines())
            ):
                yield i + 1


def _in_margin(block, height: float) -> bool:
    return block[3] <= height * 0.08 or block[1] >= height * 0.92


def _document_labels(layouts) -> tuple[set[str], set[str]]:
    authors: set[str] = set()
    page_occurrences: dict[str, set[int]] = {}
    body_text: set[str] = set()
    for page_number, (height, blocks) in enumerate(layouts):
        for block in blocks:
            if len(block) < 5:
                continue
            text = str(block[4]).strip()
            # A layout heading may be a name detached from its address
            # or affiliation. The original text block still ties them together.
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
                    and classify_row(affiliation, "plain text").evidence
                    in {"affiliation", "contact"}
                ):
                    authors.add(normalize_text(name))
            key = normalize_text(text)
            if len(key) < 8:
                continue
            if _in_margin(block, height):
                if has_readable_prose(text):
                    page_occurrences.setdefault(key, set()).add(page_number)
            else:
                body_text.add(key)
    margins = {text for text, pages in page_occurrences.items() if len(pages) >= 2}
    # A title may also occur in the body. It needs one validated translation,
    # unlike a running label found only in a margin.
    return authors | (margins - body_text), margins & body_text


def _contact_panel(text, labels):
    """An unchanged contact block needs independent line and address evidence."""
    if "@" not in text or not is_contact_block(text, labels):
        return False
    rows = [s.strip() for s in text.splitlines() if s.strip()]
    return (
        any(address_line(s) for s in rows)
        and any(is_affiliation_line(s) for s in rows)
        and all(
            address_line(s)
            or is_affiliation_line(s)
            or is_author_line(s)
            or re.match(r"^\d{1,2}\s*[A-Z]", s)
            for s in rows
        )
    )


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
    repeated_titles: set[str]
    keywords: set[str]
    punctuation: str
    vocabulary: DocumentVocabulary
    bibliography: BibliographyProvenance
    references_only: bool
    starts_in_references: bool
    figures: FigureTextProvenance
    name: str

    @classmethod
    def read(cls, document: pymupdf.Document, reference_prefix: int = 0) -> DocumentContext:
        pages = SourcePages()
        lines: list[Line] = []
        block_ids: list[tuple[int, int]] = []
        layouts = []
        prefixes = set()
        parameter_counts = Counter()
        project = ""
        for number, page in enumerate(document, 1):
            # Extract one text layer without image buffers. PyMuPDF block
            # coordinates refer to the unrotated crop box.
            layer = page.get_textpage(flags=pymupdf.TEXTFLAGS_TEXT)
            blocks = layer.extractBLOCKS()
            pages.add(page, layer.extractText(), blocks)
            fixed = set(_printed_addresses(page, blocks))
            if number == 1:
                fixed.update(_author_blocks(blocks, page.cropbox.height))
                fixed.update(_licensed_imprint(blocks, page.cropbox.height))
            if fixed:
                pages.fixed_blocks[number] = fixed
            if names := list(printed_parameters(page)):
                pages.parameters[number] = names
                parameter_counts.update(name for name, _ in names)
            listings = listing_rows(page, pages.texts[-1])
            if "{" in pages.texts[-1] or "<" in pages.texts[-1]:
                for _, body in documented_templates(blocks, list(horizontal_rules(page)), page):
                    pages.templates.add(number)
                    listings = [rows for rows in listings if " ".join(rows) not in " ".join(body)]
                    listings.append(body)
            for panel, sample in marked_examples(blocks, page):
                pages.strikes.setdefault(number, Counter()).update(example_strikes(page, panel))
                pages.templates.add(number)
                listings.append(sample)
            if listings:
                pages.listings[number] = listings
            if marks := pages.read_marks(
                page, comma_faces=pages.comma_faces, symbol_faces=pages.symbol_faces
            ):
                pages.accents[number] = marks
            layouts.append((float(page.cropbox.height), blocks))
            text_blocks = layer.extractDICT()["blocks"]
            if number == 1:
                front = pages.texts[0]
                literals = (
                    span["text"].strip()
                    for block in text_blocks
                    for line in block.get("lines", ())
                    for span in line["spans"]
                    if span["flags"] & pymupdf.TEXT_FONT_MONOSPACED and not unpainted(span)
                )
                project = introduced_name(front, front, monospace=literals) or section_model_name(
                    front
                )
            for marker, body in printed_prefixes(text_blocks):
                if key := DocumentVocabulary.prefix_key(marker, body):
                    prefixes.add(key)
            if (invisible := dict(hidden_blocks(text_blocks))) and printed_caption(text_blocks):
                pages.overlays[number] = {
                    i: invisible[b[5]] for i, b in enumerate(blocks) if b[5] in invisible
                }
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
        # Floats may be typeset above the first post-bibliography
        # heading. Reconcile the exact physical blocks on both full
        # and sliced selections before routing, scoring or matching.
        reference_pages = {p for (p, _), inside in zip(block_ids, regions, strict=True) if inside}
        floats = {
            (n, index)
            for n in reference_pages
            for index in captioned_grids(document[n - 1], layouts[n - 1][1])
        }
        if floats:
            regions = [
                inside and block not in floats
                for block, inside in zip(block_ids, regions, strict=True)
            ]
        outside = {block for block, inside in zip(block_ids, regions, strict=True) if not inside}
        references = set(block_ids) - outside
        pages.references = [
            {i for i, block in enumerate(blocks) if (number, block[5]) in references}
            for number, (_, blocks) in enumerate(layouts, 1)
        ]
        full_text = "\n".join(pages.texts)
        labels_only, repeated_titles = _document_labels(layouts)
        if labels_only:
            for number, (height, blocks) in enumerate(layouts, 1):
                pages.fixed_blocks.setdefault(number, set()).update(
                    {
                        i
                        for i, block in enumerate(blocks)
                        if (_in_margin(block, height) and normalize_text(block[4]) in labels_only)
                        or (
                            number == 1
                            and block[3] < height / 2
                            and _contact_panel(block[4], labels_only)
                        )
                    }
                )
        vocabulary = DocumentVocabulary.from_document_text(full_text)
        vocabulary.register_column_breaks(layouts)
        # The detector can split a running citation at an italic span or
        # its DOI. Use exactly the blocks that final inspection will match,
        # including their original positions, even across engine parts.
        vocabulary.fixed_layout = {
            layouts[number - 1][1][index][:5]
            for number, indices in pages.fixed_blocks.items()
            for index in indices
        }
        vocabulary.prefixes = prefixes
        # Do not conflate a matching prose phrase with a command.
        for name, count in parameter_counts.items():
            surface = name.replace("_", " ")
            if name not in full_text and count == len(
                re.findall(r"\b" + re.escape(surface) + r"\b", full_text)
            ):
                vocabulary.parameters[surface] = name
        confirmed = set(vocabulary.parameters.values())
        for page, candidates in pages.parameters.items():
            pages.parameters[page] = [entry for entry in candidates if entry[0] in confirmed]
        return cls(
            source=pages,
            labels=labels_only,
            repeated_titles=repeated_titles,
            keywords=_document_keyword_rows(layouts),
            punctuation=punctuation_text(full_text),
            vocabulary=vocabulary,
            bibliography=_document_bibliography_rows(lines, regions),
            references_only=bool(reference_prefix and all(regions)),
            starts_in_references=bool(reference_prefix and regions[0]),
            figures=_document_figure_rows(lines, len(layouts)),
            name=project,
        )
