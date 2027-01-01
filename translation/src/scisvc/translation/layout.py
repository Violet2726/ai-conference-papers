"""Integrate layout detection, source geometry and per-page figure evidence."""

from __future__ import annotations

from copy import copy
from itertools import pairwise
from statistics import median

import pymupdf

from scisvc.classification.figures import (
    FigureTextProvenance,
    is_panel_caption_row,
    is_sentence_shaped_row,
)
from scisvc.classification.people import (
    address_line,
    indexed_affiliations,
    is_affiliation_line,
    is_author_line,
)
from scisvc.classification.provenance import BibliographyProvenance, bibliography_row_key
from scisvc.classification.rows import normalize_text
from scisvc.text_shape import URL_PATTERN
from scisvc.translation.accents import floating_marks
from scisvc.translation.callouts import (
    compact_fills,
    framed_labels,
    marked_examples,
    reserve_legends,
    reserve_quoted_fields,
)
from scisvc.translation.continuations import display_boundaries
from scisvc.translation.diagram import add_panel, prose_panels
from scisvc.translation.formula_boxes import (
    glyph_lines,
    protect_variable_groups,
    recover_numbered_displays,
    separate_formulas,
    split_display_leads,
    stacked_formulas,
)
from scisvc.translation.geometry import (
    dedupe_text_boxes,
    fit_headings,
    heading_number,
    horizontal_rules,
    layout_class,
    merge_text_fragments,
    opening_abstract,
    overlap_area,
    snap_edges,
)
from scisvc.translation.graphics import printed_caption, unpainted
from scisvc.translation.grids import (
    GRID_LAYOUT,
    align_tables,
    clear_table_edges,
    label_candidates,
    reserve_annotated_tables,
    ruled_cells,
    split_caption_numbers,
)
from scisvc.translation.line_edges import NOTE_SYMBOLS, expand_prose, prose_lines, raised_label
from scisvc.translation.structure import (
    assign_steps,
    documented_templates,
    recover_display_prose,
    replace_region,
    reserve_inline_images,
    split_contents,
    split_structured_rows,
)


def keep_byline(result, blocks, height: float, words=()):
    """A name-shaped line needs independent layout evidence to distinguish it from a heading."""
    titles = [b for b in result.boxes if result.names[int(b.cls)] == "title"]
    if not titles:
        return
    begin = min(float(b.xyxy[3]) for b in titles)
    end = min(
        (b[1] for b in blocks if b[1] > begin and opening_abstract(b, height)),
        default=begin,
    )
    authors = ""
    for box in sorted(result.boxes, key=lambda b: b.xyxy[1]):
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
        text = " ".join(lines)
        names = is_author_line(text)
        # A sidebar may share the address block's last baseline. Resolve
        # the printed indices using only the words inside this column.
        locations = authors and indexed_affiliations(
            authors,
            " ".join(
                w[4] for w in words if x < (w[0] + w[2]) / 2 < r and y < (w[1] + w[3]) / 2 < z
            ),
        )
        authors = text if names else ""
        contacts = {line for line in lines if address_line(line) or is_affiliation_line(line)}
        if (
            names
            or locations
            or (
                contacts
                and not any(is_sentence_shaped_row(line) for line in lines if line not in contacts)
            )
        ):
            box.cls = layout_class(result, GRID_LAYOUT)
            # The detector can also mark one bold author as a nested title.
            # An independently established byline owns the complete name.
            for title in titles:
                a, b, c, d = title.xyxy
                if overlap_area(box.xyxy, title.xyxy) >= 0.9 * (c - a) * (d - b) > 0:
                    title.cls = box.cls


def _url_runs(page, blocks):
    """Keep each printed URL run intact across line breaks and formula glyphs.

    An underscore may be handed to the typesetter as a separate
    mathematical operator. Preserve the complete line of a standalone
    address when the printed source itself supplies its boundary.
    """
    for x, _, right, _, text, *_ in blocks:
        if "://" not in text:
            continue
        for match in URL_PATTERN.finditer(text):
            observed = match[0]
            if not observed.lower().startswith(("http://", "https://")):
                continue
            separate = "_" in observed and any(
                line.strip().rstrip(".,;:") == observed for line in text.splitlines()
            )
            if not separate and "\n" not in observed:
                continue
            # Searching the original spelling includes line breaks. Repeated
            # addresses and ambiguous font runs do not prove one long label.
            parts = observed.splitlines()
            runs = page.search_for(observed, flags=pymupdf.TEXTFLAGS_TEXT)
            if (
                len(runs) == len(parts)
                and (separate or sum(run.width for run in runs) > right - x)
                and all(min(r.width, r.height) > 2 for r in runs)
            ):
                for r in runs:
                    yield pymupdf.Rect(r.x0 + 1, r.y0 + 1, r.x1 - 1, r.y1 - 1)


def split_footnotes(result, lines):
    """Give each raised label and each stand-alone URL its own text band."""
    markers = []
    addresses = []
    for index, line in enumerate(lines):
        if not line:
            continue
        c, lead = line[0]
        x, y = c["origin"]
        if c["c"].isdecimal() or c["c"] in NOTE_SYMBOLS:
            end = line[-1][0]["bbox"][2]
            body = next((f for ch, f in line if f is not lead and ch["c"].strip()), None)
            # A hanging indent can detach the label entirely. Only attach it
            # to a lower baseline at the expected indent.
            if (
                not body
                and len(line) <= 3
                and index + 1 < len(lines)
                and (after := lines[index + 1])
            ):
                next_char, font = after[0]
                dx, dy = next_char["origin"][0] - end, next_char["origin"][1] - y
                if 0 <= dx <= 1.6 * font["size"] and 0 < dy < 0.7 * font["size"]:
                    body = font
                    end = after[-1][0]["bbox"][2]
            if not body:
                continue
            label = raised_label(lead, body, leading=True)
            if label and len(label) <= 3:
                number = int(label) if label.isdecimal() else None
                markers.append((y, x, lead["bbox"][1], number, end))
        elif c["c"] in "hH" and URL_PATTERN.fullmatch("".join(ch["c"] for ch, _ in line).strip()):
            addresses.append((line, x, y, lead["bbox"][1], lead["size"]))
    if not markers:
        return
    regions = []
    for box in result.boxes:
        if result.names[int(box.cls)] in {"abandon", "table_footnote"}:
            x, y, r, z = box.xyxy
            # A footnote detector can sit entirely inside the line, cutting
            # words at both ends. A raised label owns its printed line.
            marks = sorted(
                (m for m in markers if x <= (m[1] + m[4]) / 2 < r and y <= m[0] < z),
                key=lambda m: m[0],
            )
            if marks and all(
                (a is None or b is None or b == a + 1) and abs(u - v) <= 2 and cut > previous + 1
                for (previous, u, _, a, _), (_, v, cut, b, _) in pairwise(marks)
            ):
                x = min(x, min(m[1] for m in marks))
                r = max(r, max(m[4] for m in marks))
                cuts = [m[2] for m in marks[1:]]
                # Justification or a monospaced link can split ONE
                # physical line into several extraction rows. A URL is
                # standalone only if no other text shares its baseline
                # in this column, regardless of PDF drawing order.
                for address, u, baseline, cut, size in addresses:
                    if not (x <= u < r and marks[0][0] < cut < z):
                        continue
                    if not any(
                        row
                        and row is not address
                        and x <= row[0][0]["origin"][0] < r
                        and abs(row[0][0]["origin"][1] - baseline) < size * 0.35
                        for row in lines
                    ):
                        cuts.append(cut)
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


def _artwork_fonts(page):
    """Fonts used only by embedded forms containing image resources."""
    forms = {owner for *_, owner in page.get_images(full=True) if owner}
    if not forms:
        return set()
    linked = set()
    other = set()
    for ref, _, kind, name, _, _, owner in page.get_fonts(full=True):
        # MuPDF exposes Type 3 fonts by object number in text spans.
        key = f"Type3 ({ref} 0 R)" if kind == "Type3" else name.split("+")[-1]
        (linked if owner in forms else other).add(key)
    return linked - other


def _parallel_specimens(bounds, spans, drawings):
    """An embedded reference image and aligned frames of experimental outputs."""
    x, y, r, b = bounds
    frames = []
    images = []
    for op, rect in drawings:
        if op not in {"stroke-path", "fill-image"}:
            continue
        left, top, right, bottom = rect
        if not (
            x < (left + right) / 2 < r
            and y < (top + bottom) / 2 < b
            and 0.16 * (r - x) < right - left < 0.48 * (r - x)
            and bottom - top > 0.35 * (b - y)
        ):
            continue
        (images if op == "fill-image" else frames).append(rect)
    if not images or len(frames) < 3:
        return False
    for frame in frames:
        a, t, z, h = frame
        if not any(overlap_area(frame, image) > 0.4 * (z - a) * (h - t) for image in images):
            continue
        # Captions outside the frame must not count as sample text.
        peers = sorted(
            (left, right)
            for left, v, right, w in frames
            if (a >= right or left >= z)
            and max(abs(v - t), abs(w - h)) < 2
            and sum(
                left < (s["bbox"][0] + s["bbox"][2]) / 2 < right and v < s["bbox"][1] < w
                for s in spans
            )
            >= 3
        )
        if peers and peers[0][1] <= peers[-1][0]:
            return True
    return False


def compact_artwork(blocks, figures, fonts, drawings=()):
    """Identify dense embedded diagrams whose text must stay on the original paths.

    A multi-panel drawing can contain entire English sentences in 4–6 pt text.
    Assigning them independent text boxes breaks the diagram. Require several
    side-by-side labels, a smaller font than the body, and a font used only by
    the embedded artwork. Ordinary explanatory panels remain editable.
    """
    if not fonts:
        return set()
    spans = [
        s
        for block in blocks
        for line in block.get("lines", [])
        for s in line["spans"]
        if s.get("size") and s.get("font") and s["text"].strip()
    ]
    body = [s["size"] for s in spans if s["font"] not in fonts and len(s["text"].strip()) >= 10]
    if not body:
        return set()
    cutoff = median(body) * 0.72
    fixed = set()
    for rect in figures:
        left, top, right, bottom = rect
        inside = [
            s
            for s in spans
            if left <= (s["bbox"][0] + s["bbox"][2]) / 2 <= right
            and top <= (s["bbox"][1] + s["bbox"][3]) / 2 <= bottom
        ]
        if len(inside) < 12 or any(s["font"] not in fonts for s in inside):
            continue
        if median(s["size"] for s in inside) > cutoff:
            continue
        # A source image can occupy a whole outer third with no PDF text.
        if _parallel_specimens(rect, inside, drawings):
            fixed.add(rect)
            continue
        # Require small text in both outer thirds on at least two baselines.
        third = (right - left) / 3
        lhs = [s["bbox"][1] for s in inside if s["bbox"][0] < left + third]
        rhs = [s["bbox"][1] for s in inside if s["bbox"][0] > right - third]
        if len({round(y / cutoff) for y in lhs if any(abs(y - z) < cutoff for z in rhs)}) >= 2:
            fixed.add(rect)
    return fixed


def overlay_figures(blocks, figures):
    """An OCR layer inside an illustration is not a second painted paragraph.

    The graphic may be vector outlines or an image. Keep the source object
    when it has only invisible text and the page has a printed caption.
    A scanned body page lacking a caption is not a figure on this evidence.
    """
    spans = [
        s for b in blocks for line in b.get("lines", ()) for s in line["spans"] if s["text"].strip()
    ]
    if not any(s.get("alpha") == 0 for s in spans):
        return set()
    if not printed_caption(blocks):
        return set()
    fixed = set()
    for x, y, r, b in figures:
        inside = [
            s
            for s in spans
            if x <= (s["bbox"][0] + s["bbox"][2]) / 2 <= r
            and y <= (s["bbox"][1] + s["bbox"][3]) / 2 <= b
        ]
        if inside and all(map(unpainted, inside)):
            fixed.add((x, y, r, b))
    return fixed


def register_figures(
    figure_rows: FigureTextProvenance, source_page, page_number: int, result, drawings=()
) -> None:
    """Keep chart labels in the figure, while allowing captions and text panels to translate.

    Engine page numbers restart in each part. Register the page's full
    line inventory so figure evidence resolves to its source page.
    """
    figure_bounds = {
        tuple(float(value) for value in box.xyxy[:4]): box
        for box in result.boxes
        if result.names.get(int(box.cls), "") in {"figure", GRID_LAYOUT}
    }
    if figure_bounds:

        def centre_inside(bbox, bounds) -> bool:
            centre_x = (float(bbox[0]) + float(bbox[2])) / 2
            centre_y = (float(bbox[1]) + float(bbox[3])) / 2
            return bounds[0] <= centre_x <= bounds[2] and bounds[1] <= centre_y <= bounds[3]

        blocks = source_page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]
        # Plot labels may have their own title detection, sometimes
        # straddling the figure's top edge. Reflowing even a single
        # extra line would put text over the data. Keep these with
        # their artwork, independently of the translated caption.
        titles = [
            b
            for b in result.boxes
            if result.names[int(b.cls)] == "title"
            and any(overlap_area(b.xyxy, rect) for rect in figure_bounds)
        ]
        fonts = _artwork_fonts(source_page) if hasattr(source_page, "get_images") else set()
        artwork = compact_artwork(blocks, figure_bounds, fonts, drawings)
        fixed = artwork | overlay_figures(blocks, figure_bounds)
        for rect in fixed:
            figure_bounds[rect].cls = layout_class(result, GRID_LAYOUT)
        if titles and fonts:
            for box in titles:
                bounds = tuple(map(float, box.xyxy[:4]))
                used = {
                    span["font"]
                    for block in blocks
                    for line in block.get("lines", [])
                    for span in line["spans"]
                    if span["text"].strip() and centre_inside(span["bbox"], bounds)
                }
                if used and used <= fonts:
                    box.cls = layout_class(result, GRID_LAYOUT)
                    figure_bounds[bounds] = box
        text_bounds = [
            tuple(float(value) for value in box.xyxy[:4])
            for box in result.boxes
            if result.names.get(int(box.cls), "") in {"plain text", "title", "table", "list_item"}
            or result.names.get(int(box.cls), "").endswith("_caption")
        ]

        charts = set()
        prose = set()
        figure_lines = []
        page_line_keys = []
        for block in blocks:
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
                owners = [rect for rect in figure_bounds if centre_inside(bbox, rect)]
                if owners and not any(centre_inside(bbox, bounds) for bounds in text_bounds):
                    interior.append((bbox, text))
                    words = [s for s in line["spans"] if any(c.isalpha() for c in s["text"])]
                    if words and all(s.get("flags", 0) & pymupdf.TEXT_FONT_BOLD for s in words):
                        headings.add(tuple(bbox))
                    if is_sentence_shaped_row(text):
                        prose.update(owners)
                    else:
                        # Nested titles own their own ink, not the whole panel.
                        charts.add(min(owners, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])))
            editable = [
                (rect, text)
                for rect, text in interior
                if not any(centre_inside(rect, artwork) for artwork in fixed)
            ]
            for label, bounds in prose_panels(editable, headings):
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
        # Sparse figure labels are artwork, including horizontal labels
        # with overprinted glyphs. Captions and explanatory panels have
        # their own higher priority regions.
        for rect in charts - prose:
            figure_bounds[rect].cls = layout_class(result, GRID_LAYOUT)
        if figure_lines:
            pages = figure_rows.register_layout_page(
                page_number if isinstance(page_number, int) else -1,
                page_line_keys,
                figure_lines,
            )
            for index in pages:
                figure_rows.fixed_artwork[index] = {
                    r for r in artwork if not any(centre_inside(b, r) for b in text_bounds)
                }


def keep_margins(result, words, height, labels):
    """Lock a complete running label even if the detector changes its role by page."""
    for box in result.boxes:
        if result.names[int(box.cls)] not in {"abandon", "title", "plain text"}:
            continue
        x, y, r, b = box.xyxy
        if b > height * 0.08 and y < height * 0.92:
            continue
        text = " ".join(
            w[4] for w in words if x <= (w[0] + w[2]) / 2 <= r and y <= (w[1] + w[3]) / 2 <= b
        )
        if normalize_text(text) in labels:
            box.cls = layout_class(result, "number")


def align_text_boxes(result, source_words, text_label_ids, page_width, running_labels=None) -> None:
    groups = {}
    for pos, box in enumerate(result.boxes):
        label = result.names.get(int(box.cls), "")
        if int(box.cls) in text_label_ids or label == "abandon":
            groups.setdefault(label, []).append(pos)
    removed = set()
    for label, positions in groups.items():
        if len(positions) < 2:
            continue
        entries = [
            (
                tuple(float(value) for value in result.boxes[position].xyxy[:4]),
                float(getattr(result.boxes[position], "conf", 0.0) or 0.0),
            )
            for position in positions
        ]
        kept = set(dedupe_text_boxes(entries, source_words, paragraphs=label == "plain text"))
        removed.update(pos for i, pos in enumerate(positions) if i not in kept)
    if removed:
        result.boxes = [b for pos, b in enumerate(result.boxes) if pos not in removed]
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
        margins = [
            line
            for line in lines
            if running_labels and normalize_text(" ".join(w[4] for w in line)) in running_labels
        ]
        for index, box in enumerate(result.boxes):
            if int(box.cls) not in text_label_ids:
                # A clipped running header produces detached first/last
                # letters and defeats exact document label recognition.
                if margins and result.names.get(int(box.cls)) == "abandon":
                    bounds = detector_bounds[index]
                    obstacles = [b for i, b in enumerate(detector_bounds) if i != index]
                    box.xyxy[0], box.xyxy[2] = expand_prose(bounds, margins, obstacles)
                continue
            neighbours = [
                bounds
                for position, bounds in enumerate(detector_bounds)
                if position != index and int(result.boxes[position].cls) in text_label_ids
            ]
            bounds = detector_bounds[index]
            obstacles = [b for i, b in enumerate(detector_bounds) if i != index]
            box.xyxy[0], box.xyxy[2] = snap_edges(
                bounds, source_words, neighbours, page_width, lines=lines, obstacles=obstacles
            )


class TextBoxLayoutModel:
    """Recover clipped glyphs without merging neighbouring columns in a paper."""

    def __init__(
        self,
        model,
        figure_rows: FigureTextProvenance | None = None,
        display_breaks: set[str] | None = None,
        bibliography: BibliographyProvenance | None = None,
        running_labels: set[str] | None = None,
        table_labels=None,
        repeated_titles: set[str] | None = None,
        fixed_layout=(),
    ):
        self._fixed_layout = fixed_layout
        self._table_labels = table_labels
        self._running_labels = running_labels or set()
        self._expand_labels = self._running_labels | (repeated_titles or set())
        self._bibliography = bibliography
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

            # A short reference can look like a heading. Resolve it before the
            # engine uses a detected title as context for subsequent paragraphs.
            if self._bibliography:
                for box in result.boxes:
                    if result.names[int(box.cls)] != "title":
                        continue
                    left, top, right, bottom = box.xyxy
                    text = " ".join(
                        w[4]
                        for w in source_words
                        if left < (w[0] + w[2]) / 2 < right and top < (w[1] + w[3]) / 2 < bottom
                    )
                    if bibliography_row_key(text) in self._bibliography:
                        box.cls = layout_class(result, "plain text")
            align_text_boxes(result, source_words, text_label_ids, page_width, self._expand_labels)
            if source_words and self._running_labels:
                keep_margins(result, source_words, source_page.cropbox.height, self._running_labels)
            lines = (
                list(glyph_lines(source_page, ink=True))
                if hasattr(source_page, "get_textpage")
                else []
            )
            rules = (
                list(horizontal_rules(source_page)) if hasattr(source_page, "get_bboxlog") else []
            )
            drawings = source_page.get_bboxlog() if lines else []
            short_rules = [
                (x, r, (y + b) / 2)
                for op, (x, y, r, b) in drawings
                if op == "stroke-path" and b - y <= 1 and 1.5 < r - x < 8
            ]
            # A fraction with a one-letter numerator can have a shorter
            # bar than any list, table or layout separator.
            stacked = list(
                stacked_formulas(lines, [*rules, *(s for s in short_rules if s[1] - s[0] < 4)])
            )
            align_tables(result, source_words, source_blocks, stacked, rules, lines)
            if source_page is not None:
                recover_numbered_displays(result, source_words)
                separate_formulas(result, source_blocks, source_words, text_label_ids)
            result.boxes = merge_text_fragments(
                result.boxes, result.names, source_blocks, source_words, rules
            )

            # Text recovered inside figures follows the same paragraph and
            # list boundaries as text recognized directly by the detector.
            if self._figure_rows is not None and source_page is not None:
                register_figures(self._figure_rows, source_page, page_number, result, drawings)
            prose = [box.xyxy for box in result.boxes if result.names[int(box.cls)] == "plain text"]
            for box in list(result.boxes):
                kind = result.names[int(box.cls)]
                if kind in {"title", "figure_caption", "table_caption"}:
                    box.xyxy = fit_headings(box.xyxy, prose, lines)
                if kind in {"title", "plain text"} and (
                    marker := heading_number(
                        box.xyxy, source_words, prose_lines=lines if kind == "plain text" else None
                    )
                ):
                    number = copy(box)
                    number.xyxy = marker
                    number.cls = layout_class(result, "number")
                    result.boxes.append(number)
            if page_number == 0 and source_page is not None:
                keep_byline(
                    result, source_blocks, getattr(source_page.cropbox, "height", 0), source_words
                )
            fills = compact_fills(drawings)
            split_structured_rows(result, source_page, source_blocks, source_words, rules, fills)
            if lines:
                split_caption_numbers(result, lines)
                reserve_inline_images(
                    result,
                    source_words,
                    [box for op, box in drawings if op == "fill-image"],
                )
                reserve_legends(result, source_blocks, source_words, fills)
                split_footnotes(result, lines)
                tokens = (
                    framed_labels(source_page.get_drawings(), lines)
                    if hasattr(source_page, "get_drawings")
                    and any(
                        op == "stroke-path" and 3 < b - y < 20 and r - x > b - y
                        for op, (x, y, r, b) in drawings
                    )
                    else []
                )
                reserve_quoted_fields(result, tokens, lines, rules, source_words, source_blocks)
                for cells in ruled_cells(result, source_words, rules, drawings):
                    replace_region(result, cells, source_words)
                assign_steps(
                    result,
                    source_words,
                    rules,
                    lines,
                    short_rules,
                    stacked=stacked,
                    drawings=drawings,
                )
                split_display_leads(result, source_words, stacked)
                recover_display_prose(result, source_words)
                protect_variable_groups(
                    result,
                    lines,
                    stacked,
                    _url_runs(source_page, source_blocks),
                    [ink for *_, ink in tokens],
                    page=source_page,
                )
                prose = [b.xyxy for b in result.boxes if result.names[int(b.cls)] == "plain text"]
                for region in floating_marks(source_page, lines, prose):
                    mark = copy(result.boxes[0])
                    mark.cls = layout_class(result, "number")
                    mark.xyxy = region
                    result.boxes.append(mark)
            if lines and hasattr(source_page, "get_drawings"):
                reserve_annotated_tables(result, source_page, source_words, source_blocks, rules)
            if result.boxes:
                for block in source_blocks:
                    if block[:5] in self._fixed_layout:
                        replace_region(result, [(GRID_LAYOUT, list(block[:4]))], source_words)
                for panel, _ in marked_examples(source_blocks, source_page):
                    replace_region(result, [(GRID_LAYOUT, panel)], source_words)
                for panel, _ in documented_templates(source_blocks, rules, source_page):
                    replace_region(result, [(GRID_LAYOUT, panel)], source_words)
            clear_table_edges(result, source_words)
            if self._table_labels is not None:
                self._table_labels(label_candidates(result, source_words))
            split_contents(result, source_words)
            if self._display_breaks is not None:
                self._display_breaks.update(display_boundaries(result, source_words))
            yield page, result
