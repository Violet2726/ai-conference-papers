"""Preserve numeric grids and translate the cells of aligned prose columns together."""

from __future__ import annotations

import re
from bisect import bisect_left
from copy import copy
from itertools import groupby, pairwise
from statistics import median

from scisvc.classification.decision import classify_row
from scisvc.protection import MEASUREMENT
from scisvc.text_shape import CAPTION_PREFIX
from scisvc.translation.geometry import background_rects, layout_class

# In the engine a figure still accepts fallback lines. A form/table region
# outranks those lines but yields to detected captions, footnotes and prose.
GRID_LAYOUT = "form_or_table_hybrid"

_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_VALUE = re.compile(rf"[+−-]?{_NUMBER}(?:[+−±-]{_NUMBER})?[%‰KMGTBx×]?[*†‡]?")


def numeric_grid(bounds, words, stacked=()) -> bool:
    """Recognize aligned measurement and presence columns, even when labelled prose."""
    left, top, right, bottom = bounds
    numbers = []
    labels = 0
    for x0, y0, x1, y1, text, *_ in words:
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        if not (left < x < right and top < y < bottom):
            continue
        # Binary indicators are cells too. Keep the alignment and density
        # checks below so a vertical checklist remains ordinary prose.
        if text in {"✓", "✔", "✗", "✘"} or _VALUE.fullmatch(text) or MEASUREMENT.fullmatch(text):
            # Aligned numerators and denominators in a proof look like two
            # rows of measurements. Only discount them with matching ink
            # on both sides of a short rule, as for protected inline math.
            if not any(lx <= x <= rx and ty <= y <= by for lx, ty, rx, by in stacked):
                numbers.append((y, x0, x1, y1 - y0))
        elif any(c.isalpha() for c in text):
            labels += 1
    if len(numbers) < 6 or len(numbers) * 2 < labels:
        return False

    # Use the cell height, independent of the paper's font and page size.
    tolerance = median(h for *_, h in numbers) / 3
    rows: list[list[tuple[float, float]]] = []
    baseline = 0.0
    for y, x0, x1, _ in sorted(numbers):
        if not rows or y - baseline > tolerance:
            baseline = y
            rows.append([])
        rows[-1].append((x0, x1))

    previous: list[tuple[float, float]] = []
    for row in rows:
        if len(row) < 3:
            continue
        row.sort()
        i = aligned = 0
        for x0, x1 in row:
            while i < len(previous) and previous[i][1] <= x0:
                i += 1
            if i == len(previous):
                break
            a, b = previous[i]
            if min(abs(a - x0), abs(b - x1), abs(a + b - x0 - x1) / 2) <= tolerance:
                i += 1
                aligned += 1
                if aligned == 3:
                    return True
        previous = row
    return False


def _assignment_column(bounds, words) -> float | None:
    """Recover the code side of an algorithm typeset as a table.

    Require numbered rows and repeated assignments. Comments can move
    independently only when a gutter separates them from all expressions.
    """
    left, top, right, bottom = bounds
    region = [
        (x0, x1, (y0 + y1) / 2, text)
        for x0, y0, x1, y1, text, *_ in words
        if left < (x0 + x1) / 2 < right and top < (y0 + y1) / 2 < bottom
    ]
    numbers = sorted(
        (y, int(t[:-1]))
        for x, _, y, t in region
        if x < left + 0.2 * (right - left) and re.fullmatch(r"\d{1,3}:", t)
    )
    if len(numbers) < 3 or any(
        b[1] != a[1] + 1 for a, b in zip(numbers, numbers[1:], strict=False)
    ):
        return None
    assignments = [y for _, _, y, t in region if "←" in t]
    if sum(any(abs(y - anchor) < 4 for y in assignments) for anchor, _ in numbers) < 2:
        return None
    comments = [(x, y) for x, _, y, t in region if t.startswith("▷")]
    if not comments:
        return right
    boundary = min(x for x, _ in comments)
    if any(
        end > boundary and not any(x >= start and abs(y - cy) < 4 for start, cy in comments)
        for x, end, y, _ in region
    ):
        return right
    return boundary


def caption_bounds(bounds, blocks):
    """The detector may see only part of a caption on a very wide table."""
    left, top, right, bottom = bounds
    hits = []
    for x0, y0, x1, y1, text, *_ in blocks:
        if not CAPTION_PREFIX.match(text.strip()):
            continue
        overlap = min(right, x1) - max(left, x0)
        height = min(bottom, y1) - max(top, y0)
        if overlap >= 0.55 * min(right - left, x1 - x0) and height >= 0.65 * (y1 - y0):
            hits.append((x0, x1))
    if len(hits) != 1:
        return bounds
    x0, x1 = hits[0]
    return [min(left, x0), top, max(right, x1), bottom]


def _unassigned_captions(result, blocks) -> None:
    # Some numbered captions have no layout box. A caption next to a
    # graphic needs its own region even when the graphic floats through
    # a bibliography. Never claim text already assigned to another box.
    labels = {value: key for key, value in result.names.items()}
    for left, top, right, bottom, text, *_ in blocks:
        if not CAPTION_PREFIX.match(text.strip()):
            continue
        kind = "table_caption" if text.lstrip().lower().startswith("table") else "figure_caption"
        if kind not in labels:
            continue
        parent = None
        line_height = (bottom - top) / max(1, len(text.strip().splitlines()))
        for box in result.boxes:
            a, b, c, d = box.xyxy[:4]
            if min(right, c) <= max(left, a):
                continue
            gap = max(top - d, b - bottom)
            if gap < 0:
                parent = None
                break
            if gap <= 1.5 * line_height and result.names.get(int(box.cls)) in {
                "figure",
                "table",
                GRID_LAYOUT,
            }:
                parent = box
        if parent is not None:
            caption = copy(parent)
            caption.cls = labels[kind]
            caption.xyxy = [left, top, right, bottom]
            result.boxes.append(caption)


def _align_cells(result, table, words) -> None:
    """Split PDF text blocks on the gutters of a prose table.

    A block can be one wrapped cell, a row of independent labels or several
    rows in reading order. A gutter has to stay clear of every printed line.
    """
    left, top, right, bottom = table.xyxy
    body = [
        w
        for w in words
        if len(w) == 8 and left < (w[0] + w[2]) / 2 < right and top < (w[1] + w[3]) / 2 < bottom
    ]
    if not body:
        return
    lines = []
    for _, line in groupby(body, key=lambda w: w[5:7]):
        spans = list(line)
        lines.append((min(w[0] for w in spans), max(w[2] for w in spans)))
    gap = median(w[3] - w[1] for w in body) / 3
    end = min(lines)[0]
    cuts = []
    for x, r in sorted(lines):
        if x - end > gap:
            cuts.append((x + end) / 2)
        end = max(end, r)
    if not cuts:
        return
    cells = []
    starts: dict[int, list[float]] = {}
    by_column: dict[int, list[str]] = {}
    for (_, column), run in groupby(body, key=lambda w: (w[5], bisect_left(cuts, w[0]))):
        cell = list(run)
        by_column.setdefault(column, []).append(" ".join(w[4] for w in cell))
        if len(cell) < 2 or not any(w[4].isalpha() for w in cell):
            continue
        x = min(w[0] for w in cell)
        if sum(len(w[4]) > 1 and w[4].isalpha() for w in cell) >= 3:
            starts.setdefault(column, []).append(x)
        cells.append(
            (column, [x, min(w[1] for w in cell), max(w[2] for w in cell), max(w[3] for w in cell)])
        )
    # Numeric results, centred headings and equations leave similar
    # whitespace. Look for recurring left margins in neighbouring columns.
    aligned = {col for col, xs in starts.items() if len(xs) > 1 and max(xs) - min(xs) < gap}
    # Narrow result tables need not have three numeric columns. In a
    # detected table, an uninterrupted gutter and repeated data-only
    # cells under every value header establish the same structure.
    if (
        not aligned
        and len(by_column.get(0, ())) >= 3
        and all(
            len(values) >= 4
            and all(
                classify_row(value, "table_cell").evidence in {"no_prose", "code"}
                for value in values[1:]
            )
            for column, values in by_column.items()
            if column
        )
    ):
        table.cls = layout_class(result, GRID_LAYOUT)
    elif len(aligned) > 1:
        for column, bounds in cells:
            if column in aligned:
                cell = copy(table)
                cell.cls = layout_class(result, "table_cell")
                cell.xyxy = bounds
                result.boxes.append(cell)


def split_caption_numbers(result, lines) -> None:
    """Keep model sizes and citation years on their own caption baselines.

    Where a superscript reaches into the preceding row, the paragraph
    parser can combine every number on the two rows in one math box.
    Only separate prose rows that contain several distinct numeric runs.
    """
    for box in list(result.boxes):
        if result.names[int(box.cls)] not in {"figure_caption", "table_caption"}:
            continue
        left, top, right, bottom = box.xyxy
        rows = []
        for line in lines:
            if not line:
                continue
            chars = [
                (c, s)
                for c, s in line
                if left <= c["origin"][0] <= right
                and top < c["origin"][1] < bottom
                and not c["c"].isspace()
            ]
            if not chars:
                continue
            text = "".join(c["c"] for c, _ in line if left <= c["origin"][0] <= right)
            text = text.strip()
            continuation = bool(re.match(r"^\d+(?:,\s*\d+)*\]", text))
            if not continuation and (
                len(re.findall(r"\d+", text)) < 2 or len(re.findall(r"[a-zA-Z]{3,}", text)) < 2
            ):
                continue
            size = median(s["size"] for _, s in chars)
            y = median(c["origin"][1] for c, _ in chars)
            raised = any(
                s["size"] < 0.85 * size and y - c["origin"][1] > 0.2 * size for c, s in chars
            )
            # A wrapped numeric reference spans the entire column in its
            # bounding box. Its left edge can swallow the caption number.
            wrapped = bool(CAPTION_PREFIX.match(text) and re.search(r"\[(?:\d+,\s*)+$", text))
            rows.append((y, size, raised, wrapped, continuation))
        for (upper, size, _, wrapped, _), (lower, _, raised, _, end) in pairwise(sorted(rows)):
            if not (raised or wrapped and end) or not size * 0.8 < lower - upper < size * 1.5:
                continue
            cut = upper + 0.25 * (lower - upper)
            if cut - top < 4 or bottom - cut < 4:
                continue
            following = copy(box)
            box.xyxy = [left, top, right, cut]
            following.xyxy = [left, cut, right, bottom]
            result.boxes.append(following)
            box, top = following, cut


def align_tables(result, words, blocks, stacked=()) -> None:
    # A single paragraph spanning several measurement columns would
    # typeset its labels through the rules separating the rows.
    graphic = next((i for i, name in result.names.items() if name == "figure"), None)
    for box in list(result.boxes):
        label = result.names.get(int(box.cls), "")
        if label in {"figure_caption", "table_caption", "table_footnote"}:
            box.xyxy = caption_bounds(box.xyxy, blocks)
        if label in {"table", "plain text"} and numeric_grid(
            box.xyxy, words, stacked if label == "plain text" else ()
        ):
            box.cls = layout_class(result, GRID_LAYOUT)
            continue
        if label != "table":
            continue
        edge = _assignment_column(box.xyxy, words)
        if edge is not None:
            if graphic is None:
                continue
            left, top, right, bottom = box.xyxy
            if edge < right:
                comments = copy(box)
                comments.xyxy = [edge, top, right, bottom]
                result.boxes.append(comments)
            box.xyxy = [left, top, edge, bottom]
            box.cls = graphic
        else:
            _align_cells(result, box, words)
    _unassigned_captions(result, blocks)


def _closed(parts, start, end):
    for top, bottom in sorted(parts):
        if top > start + 1:
            return False
        start = max(start, bottom)
        if start >= end - 1:
            return True
    return False


def ruled_cells(result, words, rules, drawings):
    """A closed grid, unlike PDF block order, supplies exact cell boundaries.

    A description can wrap in the next PDF block, while that block's
    next line belongs to a completely different row. Require the same
    vertical separators from top to bottom. Merged cells stay with the
    regular layout detector.
    """
    for table in list(result.boxes):
        if result.names[int(table.cls)] != "table":
            continue
        left, top, right, bottom = table.xyxy
        edges = sorted(
            {
                y
                for x, r, y in rules
                if abs(x - left) < 5 and abs(r - right) < 5 and top - 4 < y < bottom + 4
            }
        )
        if len(edges) < 3 or edges[0] > top + 4 or edges[-1] < bottom - 4:
            continue
        vertical: dict[float, list[tuple[float, float]]] = {}
        for op, (x, y, r, b) in drawings:
            if (
                op in {"fill-path", "stroke-path", "fill-imgmask"}
                and r - x <= 1
                and left - 4 < x < right + 4
                and top - 4 < y < b < bottom + 4
                and b - y >= 4
            ):
                vertical.setdefault(round((x + r) / 2, 1), []).append((y, b))
        cuts = sorted(vertical)
        if len(cuts) < 3 or cuts[0] > left + 4 or cuts[-1] < right - 4:
            continue
        if any(b - a < 5 for axis in (cuts, edges) for a, b in pairwise(axis)):
            continue
        if not all(_closed(parts, edges[0], edges[-1]) for parts in vertical.values()):
            continue
        cells = {}
        for x, y, r, b, value, *_ in words:
            u, v = (x + r) / 2, (y + b) / 2
            if not (cuts[0] < u < cuts[-1] and edges[0] < v < edges[-1]):
                continue
            col, row = bisect_left(cuts, u), bisect_left(edges, v)
            if x < cuts[col - 1] - 1 or r > cuts[col] + 1:
                break
            cells.setdefault((col, row), []).append((x, r, value))
        else:
            regions = []
            for (_, row), spans in cells.items():
                text = " ".join(w for _, _, w in spans)
                if classify_row(text, "table_cell").evidence in {"code", "no_prose"}:
                    continue
                a = min(x for x, _, _ in spans)
                c = max(r for _, r, _ in spans)
                regions.append(("table_cell", [a, edges[row - 1] + 1, c, edges[row] - 1]))
            if regions:
                yield [(GRID_LAYOUT, [left, top, right, bottom]), *regions]


def _tinted_words(page, words):
    ordered = sorted((w for w in words if len(w[4]) >= 2), key=lambda w: w[0])
    xs = [w[0] for w in ordered]
    for (_, color), path in background_rects(page.get_drawings()):
        rect = path["rect"]
        if max(color) - min(color) <= 0.04:
            continue
        for i in range(bisect_left(xs, rect.x0 - 1), bisect_left(xs, rect.x0 + 1)):
            left, top, right, end = ordered[i][:4]
            y = (top + end) / 2
            if (
                abs(rect.x1 - right) < 1
                and rect.y0 < y < rect.y1
                and 0.6 * (end - top) < rect.height < 1.6 * (end - top)
            ):
                yield color, left, y


def reserve_annotated_tables(result, page, words, blocks, rules):
    """Quoted examples with color-coded spans are data, including their precise wording.

    Require a nearby table caption and aligned top and bottom rules. Two
    distinct inks must each follow several individual word bounds. Paragraph
    shading, striped rows and colored headers alone are not enough.
    """
    if len(rules) < 2:
        return
    captions = [
        b
        for b in blocks
        if b[4].lstrip().lower().startswith("table ") and CAPTION_PREFIX.match(b[4].lstrip())
    ]
    if not captions:
        return
    highlighted = None
    for box in result.boxes:
        if result.names[int(box.cls)] not in {"plain text", "table"}:
            continue
        x, y, r, b = box.xyxy
        frame = [top for left, right, top in rules if abs(x - left) < 6 and abs(r - right) < 6]
        if not (any(abs(v - y) <= 6 for v in frame) and any(abs(v - b) <= 6 for v in frame)):
            continue
        # The detector can divide the example and its explanation into
        # different rows of the same ruled frame. Keep only the marked row.
        if not any(
            abs(c[0] - x) < 10
            and abs(c[2] - r) < 12
            and any(
                (c[1] >= b and v >= b - 6 and 0 <= c[1] - v <= 24)
                or (c[3] <= y and v <= y + 6 and 0 <= v - c[3] <= 24)
                for v in frame
            )
            for c in captions
        ):
            continue
        if highlighted is None:
            highlighted = list(_tinted_words(page, words))
        marked = {}
        for color, left, mid in highlighted:
            if x <= left <= r and y <= mid <= b:
                marked.setdefault(color, set()).add((left, mid))
        if sum(len(hits) >= 3 for hits in marked.values()) >= 2:
            box.cls = layout_class(result, GRID_LAYOUT)
