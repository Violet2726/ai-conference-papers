"""Resolve text boxes against word boundaries and neighbouring detections."""

from __future__ import annotations

import re
from itertools import islice
from math import ceil, floor

import pymupdf

from scisvc.text_shape import CAPTION_PREFIX
from scisvc.translation.continuations import _is_continuation_slice
from scisvc.translation.line_edges import expand_prose, margin_counters, same_line_detection
from scisvc.vocabulary import ABSTRACT_HEADINGS

_WIDEN_POINTS = 24.0


def opening_abstract(block, height: float) -> bool:
    """Only a freestanding heading near the top can delimit a byline."""
    return block[1] < height / 2 and block[4].strip().casefold() in ABSTRACT_HEADINGS


def layout_class(result, label: str) -> int:
    """Use a layout class supported by the engine without changing the detector."""
    for class_id, name in result.names.items():
        if name == label:
            return class_id
    class_id = max(result.names, default=-1) + 1
    result.names = {**result.names, class_id: label}
    return class_id


def engine_bounds(box):
    """The engine pads one point then truncates in the bottom-left PDF frame."""
    left, top, right, bottom = box
    return floor(left) - 1, ceil(top) - 1, floor(right) + 1, ceil(bottom) + 1


def heading_number(bounds, words, *, prose_lines=None):
    """A separate number in the heading margin occupies its own PDF run.

    A word gap and separate runs on the same baseline distinguish a section marker from
    the article in 'A Study of...' or a title wrapped after its first word.
    """
    left, top, right, bottom = bounds
    first = list(
        islice(
            (
                w
                for w in words
                if left <= (w[0] + w[2]) / 2 <= right and top <= (w[1] + w[3]) / 2 <= bottom
            ),
            2,
        )
    )
    if len(first) != 2:
        return
    marker, body = first
    x, y, r, z, t, *_ = marker
    em = z - y
    if (
        re.fullmatch(r"(?:[A-Z]|\d{1,3})(?:\.\d+)*\.?", t)
        and em > 0
        and r - x > 2
        and marker[5:7] != body[5:7]
        and body[0] - r >= 0.6 * em
        and abs(y + z - body[1] - body[3]) < 0.5 * em
        and any(c.isalpha() for c in body[4])
    ):
        # Plain-text detections need independent heading evidence. A
        # bold detached marker and a bold first word share the baseline;
        # an isolated chart tick or list number is not enough.
        if prose_lines is not None:
            bold = [
                char["origin"][0]
                for line in prose_lines
                for char, font in line
                if font["flags"] & pymupdf.TEXT_FONT_BOLD
                and char["c"].isalnum()
                and y <= char["origin"][1] <= z
            ]
            if not all(any(word[0] <= pos <= word[2] for pos in bold) for word in first):
                return
        return [x + 1, y + 1, r - 1, z - 1]


def fit_headings(bounds, prose, lines):
    """Keep high-priority labels clear of words on adjacent prose lines.

    A single clipped period can split one paragraph into two independent
    columns that are both typeset at the same position.
    """
    left, top, right, bottom = bounds
    x0, y0, x1, y1 = engine_bounds(bounds)
    above, below = top, bottom
    for line in lines:
        for char, font in line:
            a, b, c, d = char["bbox"]
            # Without glyph metrics the engine reserves one em above the
            # baseline. Include that area even if the PDF ink is shorter.
            ink_top = min(b, char["origin"][1] - font["size"])
            if c <= x0 or a >= x1 or ink_top >= y1 or d <= y0 or char["c"].isspace():
                continue
            x, y = (a + c) / 2, (b + d) / 2
            if top <= y <= bottom or not any(u <= x <= r and v <= y <= s for u, v, r, s in prose):
                continue
            if y < top:
                above = max(above, ceil(d) + 1)
            else:
                below = min(below, floor(ink_top) - 1)
    if below - above >= (bottom - top) * 0.5:
        return [left, above, right, below]
    return bounds


def background_rects(paths):
    for path in paths:
        rect = path["rect"]
        fill = path["fill"]
        if (
            rect.x0 >= 0
            and path["type"] == "f"
            and path.get("fill_opacity") == 1
            and fill
            and min(fill) < 0.98
            and max(fill) > 0.02
            and len(path["items"]) == 1
            and path["items"][0][0] == "re"
            and 0 < rect.height < rect.width * 3
        ):
            yield (tuple(round(v, 1) for v in rect), fill), path


def horizontal_rules(page):
    """Thin strokes can be painted as paths or single-bit masks."""
    for op, (x0, y0, x1, y1) in page.get_bboxlog():
        if op in {"fill-imgmask", "stroke-path", "fill-path"} and y1 - y0 <= 1 and x1 - x0 >= 4:
            yield x0, x1, (y0 + y1) / 2


def overlap_area(left, right) -> float:
    x0 = max(float(left[0]), float(right[0]))
    y0 = max(float(left[1]), float(right[1]))
    x1 = min(float(left[2]), float(right[2]))
    y1 = min(float(left[3]), float(right[3]))
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def subtract_box(box, cut) -> list[tuple[float, float, float, float]]:
    """Return non-overlapping rectangles covering box minus cut."""
    x0, y0, x1, y1 = (float(value) for value in box)
    cut_x0, cut_y0, cut_x1, cut_y1 = (float(value) for value in cut)
    ix0, iy0 = max(x0, cut_x0), max(y0, cut_y0)
    ix1, iy1 = min(x1, cut_x1), min(y1, cut_y1)
    if ix1 <= ix0 or iy1 <= iy0:
        return [(x0, y0, x1, y1)]
    return [
        fragment
        for fragment in (
            (x0, y0, x1, iy0),
            (x0, iy1, x1, y1),
            (x0, iy0, ix0, iy1),
            (ix1, iy0, x1, iy1),
        )
        if fragment[2] > fragment[0] and fragment[3] > fragment[1]
    ]


def merge_source_regions(detector_bounds, regions):
    """Merge overlapping source-block regions into single text regions.

    PyMuPDF blocks are extraction artifacts, not layout regions: in
    formula-dense prose one typeset paragraph arrives as several
    mutually overlapping blocks (each inline formula restarts a
    block mid-line). Emitting one detector box per block makes
    BabelDOC assign each glyph to exactly one competing box, so a
    line splits at block edges -- descender and ligature glyphs
    crossing a tight block edge land in a different paragraph than
    the rest of their word, and the fragments are translated and
    reassembled as unreadable mid-word pieces. Overlapping regions
    are slices of one typeset region and merge into their union;
    disjoint regions (separate passages inside one broad
    detection) stay separate. A region never grows past the
    detector box that vouched for it, so a block extending into a
    neighbouring heading cannot claim it.
    """
    merged: list[tuple[float, float, float, float]] = []
    for bounds in sorted(regions):
        current = tuple(float(value) for value in bounds)
        overlapping = [region for region in merged if overlap_area(region, current) > 0]
        for region in overlapping:
            merged.remove(region)
            current = (
                min(current[0], region[0]),
                min(current[1], region[1]),
                max(current[2], region[2]),
                max(current[3], region[3]),
            )
        merged.append(current)
    # Regions carry a half-point pad around their source block so
    # edge glyphs stay inside; allow that pad past the detector
    # edge, but no more.
    detector = (
        float(detector_bounds[0]) - 0.5,
        float(detector_bounds[1]) - 0.5,
        float(detector_bounds[2]) + 0.5,
        float(detector_bounds[3]) + 0.5,
    )
    clipped = []
    for region in merged:
        bounds = (
            max(region[0], detector[0]),
            max(region[1], detector[1]),
            min(region[2], detector[2]),
            min(region[3], detector[3]),
        )
        if bounds[2] > bounds[0] and bounds[3] > bounds[1]:
            clipped.append(bounds)
    return sorted(clipped)


def snap_edges(bounds, words, neighbour_bounds, page_width, *, lines=(), obstacles=()):
    """Expand box left/right edges that cut through a source word.

    A word qualifies when the edge passes through it, at least a
    third of the word already lies inside the box (a neighbouring
    column's word merely tipping across the edge is not captured),
    the word's row overlaps the box vertically, and the expansion
    stays within _WIDEN_POINTS. The snapped edge stops at the
    midpoint toward a horizontally disjoint, vertically
    overlapping neighbour box, so snapping never claims the
    gutter between columns. Returns (left, right).
    """
    x0, y0, x1, y1 = (float(value) for value in bounds)
    left, right = x0, x1
    for word in words:
        if len(word) < 5 or not isinstance(word[4], str) or not word[4].strip():
            continue
        wx0, wy0, wx1, wy1 = (float(value) for value in word[:4])
        word_width = wx1 - wx0
        word_height = wy1 - wy0
        if word_width <= 0 or word_height <= 0:
            continue
        if min(y1, wy1) - max(y0, wy0) < 0.5 * word_height:
            continue
        if wx0 < x0 < wx1 and wx1 - x0 >= word_width / 3 and x0 - wx0 <= _WIDEN_POINTS:
            left = min(left, wx0 - 0.5)
        if wx0 < x1 < wx1 and x1 - wx0 >= word_width / 3 and wx1 - x1 <= _WIDEN_POINTS:
            right = max(right, wx1 + 0.5)
    # First resolve the partially cut word. Only then measure how much
    # of that same uninterrupted line the detector owns. Apply column
    # boundaries last to constrain both kinds of expansion.
    if lines:
        left, right = expand_prose((left, y0, right, y1), lines, obstacles)
    for neighbour in neighbour_bounds:
        nx0, ny0, nx1, ny1 = (float(value) for value in neighbour)
        if min(y1, ny1) - max(y0, ny0) <= 0:
            continue
        if nx1 <= x0:
            left = max(left, (nx1 + x0) / 2)
        if nx0 >= x1:
            right = min(right, (nx0 + x1) / 2)
    if page_width > 0:
        left = min(page_width, max(0.0, left))
        right = min(page_width, max(0.0, right))
    return left, right


def dedupe_text_boxes(entries, words, *, paragraphs=True):
    """Give each printed line a single owner within one detector class.

    Keep separate child entries when they cover the container. Prefer
    the fuller prediction of the same printed line or wrapped block.
    """

    def area(bounds):
        return max(0.0, bounds[2] - bounds[0]) * max(0.0, bounds[3] - bounds[1])

    def centre_inside(word, bounds):
        centre_x = (float(word[0]) + float(word[2])) / 2
        centre_y = (float(word[1]) + float(word[3])) / 2
        return bounds[0] <= centre_x <= bounds[2] and bounds[1] <= centre_y <= bounds[3]

    def matches_printed_block(left, right):
        # A narrow duplicate may miss the first word or two. Require
        # both predictions to be supported by the same PDF text line.
        similar = same_line_detection(left, right)
        if not similar and overlap_area(left, right) < min(area(left), area(right)):
            return False
        covered = [
            w for w in words if len(w) >= 8 and (centre_inside(w, left) or centre_inside(w, right))
        ]
        if len(covered) < 5 or len({w[5] for w in covered}) != 1:
            return False
        if len({w[6] for w in covered}) == 1:
            return True
        # A detector trimmed at a hanging indent can lose the whole
        # continuation of a footnote. Require the same vertical extent
        # and a strict superset of words in a single PDF text block.
        if not similar:
            return False
        fuller, inset = sorted((left, right), key=area, reverse=True)
        return (
            all(centre_inside(w, fuller) for w in covered)
            and all(inset[1] <= (w[1] + w[3]) / 2 <= inset[3] for w in covered)
            and any(not centre_inside(w, inset) for w in covered)
        )

    kept = list(range(len(entries)))
    # Near-duplicates first: mutual containment would otherwise
    # read as a container/child pair.
    for index in list(kept):
        if index not in kept:
            continue
        for other in list(kept):
            if other <= index:
                continue
            overlap = overlap_area(entries[index][0], entries[other][0])
            union = area(entries[index][0]) + area(entries[other][0]) - overlap
            if not overlap or not union:
                continue
            if matches_printed_block(entries[index][0], entries[other][0]):
                drop = min((index, other), key=lambda i: (area(entries[i][0]), entries[i][1]))
            elif overlap / union >= 0.85:
                drop = other if entries[index][1] >= entries[other][1] else index
            else:
                continue
            kept.remove(drop)
            if drop == index:
                break
    if not paragraphs:
        return kept
    while True:
        containers = []
        for index in kept:
            bounds = entries[index][0]
            children = [
                other
                for other in kept
                if other != index
                and area(entries[other][0])
                and overlap_area(bounds, entries[other][0]) >= 0.9 * area(entries[other][0])
                and area(bounds) > area(entries[other][0])
            ]
            if len(children) >= 2:
                containers.append((area(bounds), index, children))
        if not containers:
            return kept
        _size, index, children = max(containers)
        bounds = entries[index][0]
        region_words = [
            word
            for word in words
            if len(word) >= 5
            and isinstance(word[4], str)
            and word[4].strip()
            and centre_inside(word, bounds)
        ]
        ignored = margin_counters(region_words, [entries[c][0] for c in children])
        if ignored:
            region_words = [w for i, w in enumerate(region_words) if i not in ignored]
        if region_words:
            covered = sum(
                any(centre_inside(word, entries[child][0]) for child in children)
                for word in region_words
            )
            coverage = covered / len(region_words)
        else:
            coverage = min(
                1.0,
                sum(area(entries[child][0]) for child in children) / max(area(bounds), 1.0),
            )
        if coverage >= 0.9:
            kept.remove(index)
        else:
            for child in children:
                kept.remove(child)


def _caption_end(box, label, runs, source_blocks, boxes, rules):
    """Recover a final line too short to receive a detection of its own.

    A full-width box would also own the top of the following table. Leave
    the renderer's one-point margin on the inside of the last line and
    require that no other printed content would be picked up.
    """
    block = runs[0]
    x, _, r, bottom = box.xyxy
    left, top, right, end, text, *_ = block
    line = (end - top) / max(1, len(text.strip().splitlines()))
    if (
        line <= 0
        or abs(bottom - end) > line / 2
        or right - left < 0.9 * (r - x)
        or not CAPTION_PREFIX.match(text.strip())
    ):
        return
    for candidate in source_blocks:
        a, b, c, d, tail, *_ = candidate
        if not (
            x - 1 <= a < c < right
            and abs(a - left) < line / 2
            and 0 <= b - end <= 0.4 * line
            and 0.8 * line <= d - b <= 1.2 * line
            and tail.strip().endswith((".", "!", "?"))
            and _is_continuation_slice(text, label, tail)
        ):
            continue
        edge = floor(d) - 1
        if edge <= (b + d) / 2 or any(
            max(u, x) < min(v, r) and end <= y <= (b + d) / 2 for u, v, y in rules
        ):
            return
        if any(other is not box and overlap_area(other.xyxy, candidate[:4]) for other in boxes):
            return
        band = (floor(x) - 1, bottom, floor(r) + 1, edge + 1)
        if any(
            other is not candidate and other is not block and overlap_area(band, other[:4])
            for other in source_blocks
        ):
            return
        box.xyxy = [x, box.xyxy[1], r, edge]
        runs.append(candidate)
        return


def merge_text_fragments(boxes, names, source_blocks, words, rules=()):
    """Rejoin contiguous detections before a batch can divide a sentence.

    Prose fragments must share a source text block. A caption often has
    a separate bold lead-in, so match its printed blocks by caption type.
    Both require an open sentence and overlapping columns.
    """
    groups = {}
    texts = {}
    for position, box in enumerate(boxes):
        label = names.get(int(box.cls), "")
        if label not in {"plain text", "figure_caption", "table_caption"}:
            continue
        x, y, r, z = map(float, box.xyxy[:4])
        runs = [
            w
            for w in (words if label == "plain text" else source_blocks)
            if x <= (w[0] + w[2]) / 2 <= r and y <= (w[1] + w[3]) / 2 <= z and w[4].strip()
        ]
        if not runs:
            continue
        block = None
        if label == "plain text":
            if any(len(w) < 8 or w[5] != runs[0][5] for w in runs):
                continue
            block = runs[0][5]
        elif len(runs) == 1:
            _caption_end(box, label, runs, source_blocks, boxes, rules)
        texts[position] = " ".join(w[4].strip() for w in runs)
        groups.setdefault((label, block), []).append(position)
    absorbed: set[int] = set()
    for (label, _), positions in groups.items():
        if len(positions) < 2:
            continue
        ordered = sorted(positions, key=lambda p: float(boxes[p].xyxy[1]))
        anchor = ordered[0]
        anchor_text = texts[anchor]
        for position in ordered[1:]:
            current = boxes[anchor]
            candidate = boxes[position]
            candidate_text = texts[position]
            gap = float(candidate.xyxy[1]) - float(current.xyxy[3])
            line_height = min(
                float(current.xyxy[3]) - float(current.xyxy[1]),
                float(candidate.xyxy[3]) - float(candidate.xyxy[1]),
            )
            overlap = min(float(current.xyxy[2]), float(candidate.xyxy[2])) - max(
                float(current.xyxy[0]), float(candidate.xyxy[0])
            )
            narrower = min(
                float(current.xyxy[2]) - float(current.xyxy[0]),
                float(candidate.xyxy[2]) - float(candidate.xyxy[0]),
            )
            if (
                line_height > 0
                and -0.5 * line_height <= gap <= max(3.0, 0.35 * line_height)
                and narrower > 0
                and overlap >= 0.5 * narrower
                and _is_continuation_slice(anchor_text, label, candidate_text)
            ):
                current.xyxy = [
                    min(float(current.xyxy[0]), float(candidate.xyxy[0])),
                    min(float(current.xyxy[1]), float(candidate.xyxy[1])),
                    max(float(current.xyxy[2]), float(candidate.xyxy[2])),
                    max(float(current.xyxy[3]), float(candidate.xyxy[3])),
                ]
                anchor_text = f"{anchor_text} {candidate_text}".strip()
                absorbed.add(position)
            else:
                anchor = position
                anchor_text = candidate_text
    if not absorbed:
        return boxes
    return [box for position, box in enumerate(boxes) if position not in absorbed]
