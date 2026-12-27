"""Integrate layout detection, source geometry and per-page figure evidence."""

from __future__ import annotations

from copy import copy
from itertools import pairwise

import pymupdf

from scisvc.classification.figures import (
    FigureTextProvenance,
    is_panel_caption_row,
    is_sentence_shaped_row,
)
from scisvc.classification.people import address_line, is_affiliation_line, is_author_line
from scisvc.classification.provenance import bibliography_row_key
from scisvc.text_shape import URL_PATTERN
from scisvc.translation.continuations import display_boundaries
from scisvc.translation.diagram import add_panel, prose_panels
from scisvc.translation.formula_boxes import glyph_lines, protect_variable_groups, separate_formulas
from scisvc.translation.geometry import (
    dedupe_plain_text_boxes,
    fit_headings,
    heading_number,
    horizontal_rules,
    layout_class,
    merge_caption_boxes,
    snap_edges,
)
from scisvc.translation.grids import GRID_LAYOUT, align_tables
from scisvc.translation.line_edges import expand_prose, prose_lines, raised_number
from scisvc.translation.structure import assign_steps, split_structured_rows


def keep_byline(result, blocks):
    """A name-shaped line needs independent layout evidence to distinguish it from a heading."""
    titles = [b for b in result.boxes if result.names[int(b.cls)] == "title"]
    if not titles:
        return
    begin = min(float(b.xyxy[3]) for b in titles)
    end = min(
        (b[1] for b in blocks if b[1] > begin and b[4].strip().casefold() == "abstract"),
        default=begin,
    )
    for box in result.boxes:
        x, y, r, z = box.xyxy
        if result.names[int(box.cls)] != "plain text" or not begin <= y < z <= end:
            continue
        lines = [
            line.strip()
            for b in blocks
            if x < (b[0] + b[2]) / 2 < r and y < (b[1] + b[3]) / 2 < z
            for line in b[4].splitlines()
            if line.strip()
        ]
        # A multi-line byline often shares one detector box with addresses
        # and a project link. Match the printed lines before joining them.
        if is_author_line(" ".join(lines)) or (
            any(address_line(line) or is_affiliation_line(line) for line in lines)
            and not any(
                is_sentence_shaped_row(line) and not is_affiliation_line(line) for line in lines
            )
        ):
            box.cls = layout_class(result, GRID_LAYOUT)


def split_footnotes(result, lines):
    """Give each raised label and each stand-alone URL its own text band."""
    markers = []
    addresses = []
    for line in lines:
        if not line:
            continue
        c, lead = line[0]
        x, y = c["origin"]
        if c["c"].isdecimal():
            body = next((f for ch, f in line if f is not lead and ch["c"].strip()), None)
            number = raised_number(lead, body, leading=True)
            if number and len(number) <= 3:
                markers.append((y, x, lead["bbox"][1], int(number)))
        elif c["c"] in "hH" and URL_PATTERN.fullmatch("".join(ch["c"] for ch, _ in line).strip()):
            addresses.append((x, lead["bbox"][1]))
    if len(markers) < 2 and not addresses:
        return
    regions = []
    for box in result.boxes:
        if result.names[int(box.cls)] in {"abandon", "table_footnote"}:
            x, y, r, z = box.xyxy
            marks = sorted(m for m in markers if x <= m[1] < r and y <= m[0] < z)
            if marks and all(
                b == a + 1 and abs(u - v) <= 2 and cut > previous + 1
                for (previous, u, _, a), (_, v, cut, b) in pairwise(marks)
            ):
                cuts = [cut for _, _, cut, _ in marks[1:]]
                cuts.extend(cut for u, cut in addresses if x <= u < r and marks[0][0] < cut < z)
                # Keep the detector label: adjacent bands then resolve by
                # glyph overlap, even when ink from two lines touches.
                for cut in sorted(cuts):
                    if cut <= y + 1:
                        continue
                    note = copy(box)
                    note.xyxy = [x, y, r, cut - 1]
                    regions.append(note)
                    y = cut
                box.xyxy = [x, y, r, z]
        regions.append(box)
    result.boxes = regions


def register_figures(
    figure_rows: FigureTextProvenance, source_page, page_number: int, result
) -> None:
    # Attribute figure-interior text: source lines whose
    # centre falls inside a detected figure box and
    # inside no text box. The engine extracts the
    # horizontal ones as ownerless fallback rows and
    # never extracts the rotated ones; registering both
    # gives routing, the coverage gate, and the final-PDF
    # check one geometry evidence base. A line a text
    # box claims (caption, title, body, table) is not
    # figure text even when a figure box overlaps it,
    # and neither is an enumerated panel heading: it is
    # caption prose whether or not the detector drew a
    # caption box over this particular panel.
    # Registration carries the page's full line
    # inventory so the registry can resolve the
    # absolute source page by content: page_number is
    # relative to the engine's part PDF, and trusting
    # it let later parts overwrite earlier parts'
    # registrations under the same small numbers.
    figure_bounds = {
        tuple(float(value) for value in box.xyxy[:4]): box
        for box in result.boxes
        if result.names.get(int(box.cls), "") in {"figure", GRID_LAYOUT}
    }
    if figure_bounds:
        text_bounds = [
            tuple(float(value) for value in box.xyxy[:4])
            for box in result.boxes
            if result.names.get(int(box.cls), "") in {"plain text", "title", "table", "list_item"}
            or result.names.get(int(box.cls), "").endswith("_caption")
        ]

        def centre_inside(bbox, bounds) -> bool:
            centre_x = (float(bbox[0]) + float(bbox[2])) / 2
            centre_y = (float(bbox[1]) + float(bbox[3])) / 2
            return bounds[0] <= centre_x <= bounds[2] and bounds[1] <= centre_y <= bounds[3]

        charts = set()
        prose = set()
        figure_lines = []
        page_line_keys = []
        for block in source_page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
            if block.get("type") != 0:
                continue
            interior = []
            headings = set()
            for line in block["lines"]:
                text = "".join(span["text"] for span in line["spans"]).strip()
                if not text:
                    continue
                # Same line inventory the worker seeded
                # the registry with (_text_lines
                # joins spans with a space; the key is
                # alphanumeric-only, so both agree).
                page_line_keys.append(bibliography_row_key(text))
                bbox = line["bbox"]
                if any(centre_inside(bbox, bounds) for bounds in figure_bounds) and not any(
                    centre_inside(bbox, bounds) for bounds in text_bounds
                ):
                    interior.append((bbox, text))
                    words = [s for s in line["spans"] if any(c.isalpha() for c in s["text"])]
                    if words and all(s.get("flags", 0) & pymupdf.TEXT_FONT_BOLD for s in words):
                        headings.add(tuple(bbox))
                    for rect in figure_bounds:
                        if not centre_inside(bbox, rect):
                            continue
                        if line.get("dir", (1.0, 0.0))[0] == 0:
                            charts.add(rect)
                        if is_sentence_shaped_row(text):
                            prose.add(rect)
            for label, bounds in prose_panels(interior, headings):
                parent = next(
                    (box for rect, box in figure_bounds.items() if centre_inside(bounds, rect)),
                    None,
                )
                if parent is not None:
                    add_panel(result, bounds, parent, text_bounds, label)
            figure_lines.extend(
                text
                for rect, text in interior
                if not is_panel_caption_row(text)
                and not any(centre_inside(rect, bounds) for bounds in text_bounds)
            )
        # When axes include rotated labels, preserve the whole chart
        # in the source language. Explicit captions and recovered panels
        # have their own higher priority regions.
        for rect in charts - prose:
            figure_bounds[rect].cls = layout_class(result, GRID_LAYOUT)
        if figure_lines:
            figure_rows.register_layout_page(
                page_number if isinstance(page_number, int) else -1,
                page_line_keys,
                figure_lines,
            )


def align_text_boxes(result, source_words, text_label_ids, page_width) -> None:
    # Overlapping plain-text boxes compete for glyphs in the
    # paragraph builder; resolve container/entry duplication
    # before any region logic reads the boxes.
    plain_positions = [
        position
        for position, box in enumerate(result.boxes)
        if result.names.get(int(box.cls), "") == "plain text"
    ]
    if len(plain_positions) >= 2:
        entries = [
            (
                tuple(float(value) for value in result.boxes[position].xyxy[:4]),
                float(getattr(result.boxes[position], "conf", 0.0) or 0.0),
            )
            for position in plain_positions
        ]
        kept = dedupe_plain_text_boxes(entries, source_words)
        if len(kept) < len(entries):
            keep_positions = {plain_positions[position] for position in kept}
            result.boxes = [
                box
                for position, box in enumerate(result.boxes)
                if position not in plain_positions or position in keep_positions
            ]
    # An enclosing detection can cover a whole review page, including
    # its line numbers. Remove it before it can veto a word repair on
    # every individual paragraph below.
    # Snap text box edges out of any word they cut (see class
    # docstring). Neighbour bounds are the pre-snap detector
    # geometry, so snapping one box cannot move another's
    # gutter midpoint.
    if source_words:
        detector_bounds = [tuple(float(value) for value in box.xyxy[:4]) for box in result.boxes]
        lines = list(prose_lines(source_words))
        for index, box in enumerate(result.boxes):
            if int(box.cls) not in text_label_ids:
                continue
            neighbours = [
                bounds
                for position, bounds in enumerate(detector_bounds)
                if position != index and int(result.boxes[position].cls) in text_label_ids
            ]
            bounds = detector_bounds[index]
            if result.names[int(box.cls)] == "plain text":
                obstacles = [b for i, b in enumerate(detector_bounds) if i != index]
                left, right = expand_prose(bounds, lines, obstacles)
                bounds = (left, bounds[1], right, bounds[3])
            left, right = snap_edges(bounds, source_words, neighbours, page_width)
            box.xyxy[0] = left
            box.xyxy[2] = right


class TextBoxLayoutModel:
    """Recover clipped glyphs without merging neighbouring columns in a paper."""

    def __init__(
        self,
        model,
        figure_rows: FigureTextProvenance | None = None,
        display_breaks: set[str] | None = None,
    ):
        self._display_breaks = display_breaks
        self._model = model
        self._figure_rows = figure_rows

    @property
    def stride(self):
        return self._model.stride

    def handle_document(self, pages, mupdf_doc, translate_config, save_debug_image):
        # Bibliography provenance is seeded by the worker from the full
        # document before translation starts. It cannot be seeded here:
        # BabelDOC passes a ModelConfig wrapper (no translator
        # attribute), so any seeding attempt in this method silently
        # does nothing.
        for page, result in self._model.handle_document(
            pages, mupdf_doc, translate_config, save_debug_image
        ):
            page_width = 0.0
            page_number = getattr(page, "page_number", None)
            source_page = None
            if isinstance(page_number, int) and 0 <= page_number < len(mupdf_doc):
                source_page = mupdf_doc[page_number]
                page_width = float(source_page.cropbox.width)

            text_label_ids = {
                int(class_id)
                for class_id, label in result.names.items()
                if label in {"plain text", "title", "figure_caption", "table_caption"}
            }
            # DocLayoutModel's point boxes and PyMuPDF text blocks both use
            # the unrotated, top-left page frame. Keep them in that shared
            # frame while checking source-supported edge corrections.
            source_blocks = (
                [
                    block
                    for block in source_page.get_text("blocks")
                    if len(block) >= 5 and (len(block) < 7 or block[6] == 0) and block[4].strip()
                ]
                if source_page is not None
                else []
            )
            source_words = []
            if source_page is not None and text_label_ids:
                try:
                    source_words = source_page.get_text("words")
                except Exception:
                    # Word geometry only corrects detector edges; a
                    # page whose words cannot be extracted keeps the
                    # detector boxes rather than failing the document.
                    source_words = []

            align_text_boxes(result, source_words, text_label_ids, page_width)
            align_tables(result, source_words, source_blocks)
            if source_page is not None:
                separate_formulas(result, source_blocks, source_words, text_label_ids)
            # Caption slices left by source-region shrinking (or a
            # detector that emits them) rejoin into one caption
            # block before paragraph building and figure
            # attribution read the boxes (see merge_caption_boxes).
            result.boxes = merge_caption_boxes(result.boxes, result.names, source_blocks)

            lines = (
                list(glyph_lines(source_page, ink=True))
                if hasattr(source_page, "get_textpage")
                else []
            )
            # Text recovered inside figures follows the same paragraph and
            # list boundaries as text recognized directly by the detector.
            if self._figure_rows is not None and source_page is not None:
                register_figures(self._figure_rows, source_page, page_number, result)
            prose = [box.xyxy for box in result.boxes if result.names[int(box.cls)] == "plain text"]
            for box in list(result.boxes):
                kind = result.names[int(box.cls)]
                if kind in {"title", "figure_caption", "table_caption"}:
                    box.xyxy = fit_headings(box.xyxy, prose, lines)
                if kind == "title" and (marker := heading_number(box.xyxy, source_words)):
                    number = copy(box)
                    number.xyxy = marker
                    number.cls = layout_class(result, "number")
                    result.boxes.append(number)
            if page_number == 0:
                keep_byline(result, source_blocks)
            rules = (
                list(horizontal_rules(source_page)) if hasattr(source_page, "get_bboxlog") else []
            )
            split_structured_rows(result, source_page, source_blocks, source_words, rules)
            if lines:
                split_footnotes(result, lines)
                assign_steps(result, source_words, rules, lines)
                protect_variable_groups(result, lines, rules)
            if self._display_breaks is not None:
                self._display_breaks.update(display_boundaries(result, source_blocks))
            yield page, result
