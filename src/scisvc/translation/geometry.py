"""Resolve text boxes against word boundaries and neighbouring detections."""

from __future__ import annotations

import re
from itertools import islice
from math import ceil, floor

from scisvc.translation.continuations import _is_continuation_slice
from scisvc.translation.line_edges import margin_counters, same_line_detection

_WIDEN_POINTS = 24.0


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


def heading_number(bounds, words):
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


def snap_edges(bounds, words, neighbour_bounds, page_width):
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


def dedupe_plain_text_boxes(entries, words):
    """Resolve competing overlapping plain-text boxes.

    The detector sometimes emits both a whole-region box and the
    entry boxes inside it (a bibliography page: one box over all
    references plus one per entry, or a region box plus a few
    entry boxes). BabelDOC then assigns each glyph to exactly
    one competing box, so identifier dots and edge glyphs land
    in a different paragraph than the rest of their word and the
    retained text is deformed ("arXiv:1206.1106" -> "1206 1106").
    Overlapping boxes must not compete for glyph ownership: when
    the contained boxes between them cover the region's words,
    the container goes and each entry keeps its own paragraph;
    when they cover only part of the region, the contained boxes
    go -- they can only steal glyphs from the container's
    paragraph. Near-duplicate boxes (the same entry detected
    twice) keep the higher-confidence detection. A single
    contained box is left alone: one inset is not evidence of a
    duplicated region reading.

    entries: list of (bounds, confidence). Returns kept indices.
    """

    def area(bounds):
        return max(0.0, bounds[2] - bounds[0]) * max(0.0, bounds[3] - bounds[1])

    def centre_inside(word, bounds):
        centre_x = (float(word[0]) + float(word[2])) / 2
        centre_y = (float(word[1]) + float(word[3])) / 2
        return bounds[0] <= centre_x <= bounds[2] and bounds[1] <= centre_y <= bounds[3]

    def matches_one_line(left, right):
        # A narrow duplicate may miss the first word or two. Require
        # both predictions to be supported by the same PDF text line.
        if not same_line_detection(left, right):
            return False
        covered = [
            w for w in words if len(w) >= 8 and (centre_inside(w, left) or centre_inside(w, right))
        ]
        return len(covered) >= 5 and len({(w[5], w[6]) for w in covered}) == 1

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
            if union and (
                overlap / union >= 0.85
                or (overlap and matches_one_line(entries[index][0], entries[other][0]))
            ):
                drop = other if entries[index][1] >= entries[other][1] else index
                kept.remove(drop)
                if drop == index:
                    break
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


def merge_caption_boxes(boxes, names, source_blocks):
    """Join caption boxes sliced at a line boundary.

    A caption is one semantic block, but it reaches the
    paragraph builder in slices: the detector bounds the whole
    caption, then source-region shrinking replaces that box
    with one box per PyMuPDF block, and the bold lead-in line
    is its own block -- so every multi-line CLIP caption was
    batched as a first-line fragment in one request and its
    remainder in another, the first sentence cut in half
    ("Figure 2. CLIP is much more efficient at zero-shot
    transfer" / "than our image caption baseline...", Table 1
    cut mid-word at "classi-" / "fication"). No downstream
    merge can rejoin slices from different batches, and the
    continuation-pair merge only takes plain/fallback rows.

    Same-label caption boxes stacked contiguously over one
    column merge when the source text itself shows one open
    sentence across the boundary -- the same continuation
    shape the batch router reads. Text evidence is required
    because a detector caption box can also over-extend over
    the body paragraph below a one-line caption (CLIP Figure
    6): there the upper slice ends a sentence and the lower
    opens a new one, and shrinking had separated them
    correctly. Captions separated by figure or table content
    sit far apart vertically, and side-by-side captions fail
    the horizontal-overlap test.
    """

    def box_text(box):
        x0, y0, x1, y1 = (float(value) for value in box.xyxy[:4])
        parts = [
            str(block[4]).strip()
            for block in source_blocks
            if x0 <= (float(block[0]) + float(block[2])) / 2 <= x1
            and y0 <= (float(block[1]) + float(block[3])) / 2 <= y1
            and str(block[4]).strip()
        ]
        return " ".join(parts)

    caption_labels = {"figure_caption", "table_caption"}
    groups: dict[str, list[int]] = {}
    for position, box in enumerate(boxes):
        label = names.get(int(box.cls), "")
        if label in caption_labels:
            groups.setdefault(label, []).append(position)
    absorbed: set[int] = set()
    for label, positions in groups.items():
        if len(positions) < 2:
            continue
        ordered = sorted(positions, key=lambda p: float(boxes[p].xyxy[1]))
        anchor = ordered[0]
        anchor_text = box_text(boxes[anchor])
        for position in ordered[1:]:
            current = boxes[anchor]
            candidate = boxes[position]
            candidate_text = box_text(candidate)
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
