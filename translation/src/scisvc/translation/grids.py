"""Preserve numeric grids and translate the cells of aligned prose columns together."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from copy import copy
from itertools import groupby, pairwise
from math import ceil, floor
from statistics import median

from scisvc.classification.decision import classify_row
from scisvc.protection import MEASUREMENT
from scisvc.text_shape import AUTHOR_YEAR_CELL, CAPTION_PREFIX
from scisvc.translation.contents import BINARY_VALUES
from scisvc.translation.geometry import background_rects, horizontal_rules, layout_class

# In the engine a figure still accepts fallback lines. A form/table region
# outranks those lines but yields to detected captions, footnotes and prose.
GRID_LAYOUT = "form_or_table_hybrid"

_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_VALUE = re.compile(rf"[+−-]?{_NUMBER}(?:[+−±-]{_NUMBER})?[%‰KMGTBx×]?[*†‡]?")


def numeric_grid(bounds, words, stacked=(), *, table=False) -> bool:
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
        if (
            text in {"✓", "✔", "✗", "✘"}
            or _VALUE.fullmatch(text)
            or MEASUREMENT.fullmatch(text)
            or table
            and text == "±"
        ):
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


def captioned_grids(page, blocks):
    """Identify table blocks even when a float precedes its appendix heading.

    Evidence is confined to printed blocks. A numbered caption must be
    adjacent to a block crossed by multiple rules of its own width.
    Nearby citations never inherit the exemption.
    """
    rules = None
    for left, top, right, bottom, text, index, *_ in blocks:
        if not CAPTION_PREFIX.match(text.strip()):
            continue
        if rules is None:
            rules = list(horizontal_rules(page))
        height = (bottom - top) / max(1, len(text.strip().splitlines()))
        for x, y, r, b, _, number, *_ in blocks:
            if not (
                0 <= max(y - bottom, top - b) <= 2 * height
                and min(right, r) - max(left, x) >= 0.65 * max(r - x, right - left) > 0
            ):
                continue
            cuts = {
                round(v, 1)
                for u, z, v in rules
                if y + 1 < v < b - 1 and abs(u - x) <= height and abs(z - r) <= height
            }
            if len(cuts) >= 2 and max(cuts) - min(cuts) >= height:
                yield number
                yield index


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


def _ruled_prose(body, cuts, edges, gap):
    """Resolve a short row label beside wrapped prose, independent of PDF block order.

    Without vertical rules, use only uninterrupted gutters. A header and
    multiple data rows between the same two rules are *not* a single cell.
    Require one label per band and a shared baseline with its long text.
    """
    if len(cuts) != 1 or len(edges) < 3 or any(b - a <= gap for a, b in pairwise(edges)):
        return {}
    rows = [([], []) for _ in edges[1:]]
    for w in body:
        y = (w[1] + w[3]) / 2
        band = bisect_left(edges, y)
        if 0 < band < len(edges):
            if w[1] < edges[band - 1] - gap or w[3] > edges[band] + gap:
                return {}
            rows[band - 1][int(w[0] > cuts[0])].append(w)
    for col in (0, 1):
        cells = {}
        wrapped = 0
        for row, pair in enumerate(rows):
            text, stub = pair[col], pair[1 - col]
            if not text or len({w[5:7] for w in stub}) != 1:
                break
            if abs(min(w[1] for w in text) - min(w[1] for w in stub)) > gap:
                break
            if len({w[5:7] for w in text}) > 1 and sum(w[4].isalpha() for w in text) >= 6:
                wrapped += 1
            cells[row, col] = text
        else:
            if wrapped >= 2:
                return cells
    return {}


def _column_gutters(words, gap):
    runs = []
    for _, line in groupby(words, key=lambda w: w[5:7]):
        spans = list(line)
        runs.append((min(w[0] for w in spans), max(w[2] for w in spans)))
    end = min(runs)[0]
    cuts = []
    for x, r in sorted(runs):
        if x - end > gap:
            cuts.append((x + end) / 2)
        end = max(end, r)
    return cuts


def _named_entries(lines, top, bottom):
    """A stand-alone name repeated in a contrasting face in running prose."""
    labels, mentions = set(), set()
    for row in lines:
        if not row:
            continue
        inside = top < row[0][0]["origin"][1] < bottom
        if not inside and len({s["font"] for c, s in row if c["c"].strip()}) < 2:
            continue
        for face, group in groupby(row, key=lambda pair: pair[1]["font"]):
            text = "".join(ch["c"] for ch, _ in group).strip()
            if re.fullmatch(r"[A-Za-z][\w.-]+", text):
                (labels if inside else mentions).add((face, text))
    return {name for _, name in labels & mentions}


def _comparison_cells(body, edges, gap, lines):
    """Recover comparison rows across PDF blocks in an open, three-rule table.

    The header can close a body gutter when two labels share one PDF line.
    Require an unbroken gutter through all data, a separate label above each
    column, and a common first baseline for every cell in a row.
    """
    header, data = [], []
    for word in body:
        (header if (word[1] + word[3]) / 2 < edges[1] else data).append(word)
    if not data or not header or max(w[1] for w in header) - min(w[1] for w in header) > gap:
        return None
    cuts = _column_gutters(data, gap)
    if not cuts or any(bisect_left(cuts, w[0]) != bisect_left(cuts, w[2]) for w in header):
        return None
    stubs = [w for w in data if w[0] < cuts[0]]
    if max(w[0] for w in stubs) - min(w[0] for w in stubs) > gap:
        return None
    starts = sorted(w[1] for w in stubs)
    columns = len(cuts) + 1
    if len(starts) < 2 or (len(starts) + 1) * columns > len(body):
        return None
    if any(b - a < 2 * gap for a, b in pairwise(starts)):
        return None
    cells = {}
    for word in body:
        row = 0
        if (word[1] + word[3]) / 2 >= edges[1]:
            row = bisect_right(starts, word[1] + gap)
            if not row:
                return None
        column = bisect_left(cuts, word[0])
        cells.setdefault((row, column), []).append(word)
    if len(cells) != (len(starts) + 1) * columns:
        return None
    for (row, _), values in cells.items():
        # The year can use a shorter font than the surname on its line.
        tops = {k: min(w[1] for w in run) for k, run in groupby(values, key=lambda w: w[5:7])}
        values.sort(key=lambda w: (tops[w[5:7]], w[0]))
        if row and abs(values[0][1] - starts[row - 1]) > gap:
            return None

    # Keep an entire author/year column intact. A lone date or a
    # capitalized phrase in a description cannot establish attribution.
    fixed = set()
    for col in range(columns):
        texts = [" ".join(w[4] for w in cells[i, col]) for i in range(1, len(starts) + 1)]
        if all(AUTHOR_YEAR_CELL.fullmatch(t) for t in texts) and any(
            re.search(r",|&|\band\b|\bet al\.", t) for t in texts
        ):
            fixed.add(col)
    if not fixed:
        return None
    names = _named_entries(lines, edges[0], edges[-1])
    if all(w[4] in names for w in stubs) and any(
        re.search(r"[a-z][A-Z]|[0-9_]", w[4]) for w in stubs
    ):
        fixed.add(0)
    regions = []
    for (row, col), cell in cells.items():
        if row and col in fixed:
            continue
        # The original bullet owns its ink. Reflow all continuation
        # lines in the same cell without generating another bullet.
        parts = [[]]
        for i, w in enumerate(cell):
            if w[4] in {"•", "▪", "◦"}:
                if (
                    (i and abs(cell[i - 1][1] - w[1]) <= gap)
                    or i + 1 == len(cell)
                    or abs(cell[i + 1][1] - w[1]) > gap
                ):
                    return None
                if parts[-1]:
                    parts.append([])
            else:
                parts[-1].append(w)
        for part in parts:
            if part:
                regions.append(
                    [
                        min(w[0] for w in part),
                        min(w[1] for w in part),
                        max(w[2] for w in part),
                        max(w[3] for w in part),
                    ]
                )
    return regions


def _align_cells(result, table, words, rules, glyphs) -> None:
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
    # A detector can overlap the bottom of the caption. Anchor its
    # table extent on the printed rules before searching for gutters.
    edges = sorted(
        {
            y
            for x, r, y in rules
            if abs(x - left) < 5 and abs(r - right) < 5 and top - 5 < y < bottom + 5
        }
    )
    framed = len(edges) >= 3 and edges[0] - top < 12 and bottom - edges[-1] < 12
    if framed:
        body = [w for w in body if edges[0] < (w[1] + w[3]) / 2 < edges[-1]]
        if not body:
            return
    # An unruled header can sit a full baseline above the first rule.
    # It still participates in the clear-gutter test. Only rows bounded
    # by two printed rules can supply a multi-line cell below it.
    gap = median(w[3] - w[1] for w in body) / 3
    if framed and len(edges) == 3:
        if regions := _comparison_cells(body, edges, gap, glyphs):
            table.cls = layout_class(result, GRID_LAYOUT)
            for bounds in regions:
                cell = copy(table)
                cell.cls = layout_class(result, "table_cell")
                cell.xyxy = bounds
                result.boxes.append(cell)
            return
    cuts = _column_gutters(body, gap)
    if not cuts:
        return
    cells = []
    starts: dict[int, list[float]] = {}
    by_column: dict[int, list[str]] = {}
    bounded = _ruled_prose(body, cuts, edges, gap)
    groups = (
        bounded.items() if bounded else groupby(body, key=lambda w: (w[5], bisect_left(cuts, w[0])))
    )
    for (index, column), run in groups:
        cell = list(run)
        by_column.setdefault(column, []).append(" ".join(w[4] for w in cell))
        if len(cell) < 2 or not any(w[4].isalpha() for w in cell):
            continue
        x = min(w[0] for w in cell)
        if sum(len(w[4]) > 1 and w[4].isalpha() for w in cell) >= 3:
            starts.setdefault(column, []).append(x)
        y, b = min(w[1] for w in cell), max(w[3] for w in cell)
        if bounded:
            # Font boxes can overlap across two closely ruled rows.
            # Keep the renderer's padding inside each physical band.
            y, b = max(y, edges[index] + 1), min(b, edges[index + 1] - 1)
        cells.append((column, [x, y, max(w[2] for w in cell), b]))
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
    elif len(aligned) > 1 or bounded and aligned:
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


def _binary_cells(table, words):
    """Require both values below a header in the same uninterrupted column."""
    left, top, right, bottom = table
    body = [w for w in words if left <= w[0] < w[2] <= right and top < (w[1] + w[3]) / 2 < bottom]
    if not BINARY_VALUES.keys() <= {w[4] for w in body}:
        return
    gap = median(w[3] - w[1] for w in body) / 3
    cuts = _column_gutters(body, gap)
    if not cuts:
        return
    columns = {}
    for word in body:
        columns.setdefault(bisect_left(cuts, word[0]), []).append(word)
    for column in columns.values():
        header, *data = sorted(column, key=lambda w: w[1])
        if (
            header[4] not in BINARY_VALUES
            and {w[4] for w in data} == BINARY_VALUES.keys()
            and all(b[1] - a[1] > 2 * gap for a, b in pairwise([header, *data]))
        ):
            yield from (tuple(w[5:7]) for w in data)


def label_candidates(result, words):
    """Only short, freestanding labels in detected tables, never prose fragments."""
    tables = [b.xyxy for b in result.boxes if result.names[int(b.cls)] in {"table", "table_cell"}]
    if not tables:
        return
    binary = set()
    if BINARY_VALUES.keys() <= {w[4] for w in words}:
        for box in result.boxes:
            if result.names[int(box.cls)] == "table":
                binary.update(_binary_cells(box.xyxy, words))
    for _, line in groupby(words, key=lambda w: w[5:7]):
        spans = list(line)
        text = " ".join(w[4] for w in spans)
        if len(text) > 48 or not re.fullmatch(r"[A-Z][A-Za-z-]*(?: [A-Za-z-]+){0,3}", text):
            continue
        left, y, r, b = spans[0][0], spans[0][1], spans[-1][2], spans[0][3]
        if any(
            x <= left < r <= right and top < (y + b) / 2 < bottom
            for x, top, right, bottom in tables
        ):
            yield text, tuple(spans[0][5:7]) in binary


def align_tables(result, words, blocks, stacked=(), rules=(), glyphs=()) -> None:
    # A single paragraph spanning several measurement columns would
    # typeset its labels through the rules separating the rows.
    graphic = next((i for i, name in result.names.items() if name == "figure"), None)
    for box in list(result.boxes):
        label = result.names.get(int(box.cls), "")
        if label in {"figure_caption", "table_caption", "table_footnote"}:
            box.xyxy = caption_bounds(box.xyxy, blocks)
        if label in {"table", "plain text"} and numeric_grid(
            box.xyxy, words, stacked if label == "plain text" else (), table=label == "table"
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
            _align_cells(result, box, words, rules, glyphs)
    _unassigned_captions(result, blocks)


def clear_table_edges(result, words):
    """Keep the renderer’s one-point padding out of a neighbouring cell.

    Text regions outrank tables, even for a sliver of one capital letter.
    Only move an edge when a whole-point boundary exists between all the
    printed words. A caption detected again as prose needs the same cut.
    """
    tables = [b.xyxy for b in result.boxes if result.names[int(b.cls)] in {"table", GRID_LAYOUT}]
    if not tables:
        return
    for box in result.boxes:
        if result.names[int(box.cls)] not in {"plain text", "table_caption", "table_footnote"}:
            continue
        x, y, r, b = map(float, box.xyxy)
        for left, top, right, bottom in tables:
            if max(x, left) >= min(r, right) or min(abs(b - top), abs(bottom - y)) > 2:
                continue
            above = abs(b - top) < abs(bottom - y)
            boundary = (b + top) / 2 if above else (bottom + y) / 2
            # Distinguish the first and last printed lines by their
            # centers. Empty margins cannot supply either side of the cut.
            lines = [
                (a, z)
                for u, a, v, z, *_ in words
                if x < (u + v) / 2 < r and abs((a + z) / 2 - boundary) < max(z - a, 1) * 1.6
            ]
            end = max((z for a, z in lines if (a + z) / 2 < boundary), default=None)
            start = min((a for a, z in lines if (a + z) / 2 >= boundary), default=None)
            if end is None or start is None or ceil(end) > floor(start):
                continue
            if above and ceil(b) + 1 > start:
                b = min(b, floor(start) - 1.0)
            elif not above and ceil(y) - 1 < end:
                y = max(y, ceil(end) + 1.0)
        if b - y >= 4 and (y != box.xyxy[1] or b != box.xyxy[3]):
            box.xyxy = [x, y, r, b]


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
    covered = set()
    pictures = [rect for op, rect in drawings if op == "fill-image"]
    for table in list(result.boxes):
        kind = result.names[int(table.cls)]
        if kind not in {"table", "figure", GRID_LAYOUT} or tuple(table.xyxy) in covered:
            continue
        left, top, right, bottom = map(float, table.xyxy)
        # A figure prediction can include a whole description column.
        # Aligned illustrations provide independent evidence for the
        # grid, even if the prediction includes the surrounding margin.
        images = [
            (x, y, r, b)
            for x, y, r, b in pictures
            if left < x < r < right and top - 4 < y < b < bottom + 4 and r - x > (right - left) / 5
        ]
        illustrated = len(images) > 1
        if kind != "table" and not illustrated:
            continue
        slack = max(4, (bottom - top) * 0.025) if illustrated else 4
        edges = sorted(
            {
                y
                for x, r, y in rules
                if abs(x - left) < 5 and abs(r - right) < 5 and top - slack < y < bottom + slack
            }
        )
        if len(edges) < 3 or edges[0] > top + slack or edges[-1] < bottom - slack:
            continue
        vertical: dict[float, list[tuple[float, float]]] = {}
        for op, (x, y, r, b) in drawings:
            if (
                op in {"fill-path", "stroke-path", "fill-imgmask"}
                and r - x <= 1
                and left - 4 < x < right + 4
                and top - slack < y < b < bottom + slack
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
        occupied = set()
        if illustrated:
            for x, y, r, b in images:
                col = bisect_left(cuts, (x + r) / 2)
                row = bisect_left(edges, (y + b) / 2)
                if (
                    not 0 < col < len(cuts)
                    or not 0 < row < len(edges)
                    or x < cuts[col - 1]
                    or r > cuts[col]
                    or y < edges[row - 1] - 1
                    or b > edges[row] + 1
                ):
                    break
                occupied.add((col, row))
            if len(occupied) != len(images) or len({row for _, row in occupied}) < 2:
                continue
        cells = {}
        for x, y, r, b, value, *_ in words:
            u, v = (x + r) / 2, (y + b) / 2
            if not (cuts[0] < u < cuts[-1] and edges[0] < v < edges[-1]):
                continue
            col, row = bisect_left(cuts, u), bisect_left(edges, v)
            if x < cuts[col - 1] - 1 or r > cuts[col] + 1:
                break
            if (col, row) not in occupied:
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
                covered.add(tuple(table.xyxy))
                panel = (
                    [cuts[0], edges[0], cuts[-1], edges[-1]]
                    if illustrated
                    else [left, top, right, bottom]
                )
                yield [(GRID_LAYOUT, panel), *regions]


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
