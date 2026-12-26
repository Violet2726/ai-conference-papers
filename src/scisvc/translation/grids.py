"""Keep numeric grids in source coordinates and translate captions as complete blocks."""

from __future__ import annotations

import re
from collections import Counter
from copy import copy

_VALUE = re.compile(r"^[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:%|[KMGTB])?[*†‡]?$")
_CAPTION = re.compile(r"^(?:table|figure|fig\.)\s+(?:[A-Z]?\d+[A-Za-z]?|[IVX]+)\s*[:.]", re.I)


def numeric_grid(bounds, words) -> bool:
    """Use aligned numeric rows as evidence. Prose and key-value tables remain translatable."""
    left, top, right, bottom = bounds
    locations = []
    labels = 0
    for x0, y0, x1, y1, text, *_ in words:
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        if not (left < x < right and top < y < bottom):
            continue
        if _VALUE.fullmatch(text):
            locations.append((x, y))
        elif any(c.isalpha() for c in text):
            labels += 1
    if len(locations) < 8 or len(locations) * 2 < labels:
        return False
    # A small offset can place the cells of one row in adjacent bins.
    for shift in (0, 2):
        rows = Counter(int((y + shift) // 4) for _, y in locations)
        if sum(n >= 3 for n in rows.values()) >= 2:
            return True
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
        if not _CAPTION.match(text.strip()):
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
        if not _CAPTION.match(text.strip()):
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
            if gap <= 1.5 * line_height and result.names.get(int(box.cls)) in {"figure", "table"}:
                parent = box
        if parent is not None:
            caption = copy(parent)
            caption.cls = labels[kind]
            caption.xyxy = [left, top, right, bottom]
            result.boxes.append(caption)


def align_tables(result, words, blocks) -> None:
    # In the layout engine a figure is a graphic region. A single paragraph
    # spanning several numeric columns would typeset the labels across rules.
    graphic = next((i for i, name in result.names.items() if name == "figure"), None)
    for box in list(result.boxes):
        label = result.names.get(int(box.cls), "")
        if label in {"figure_caption", "table_caption", "table_footnote"}:
            box.xyxy = caption_bounds(box.xyxy, blocks)
        if label != "table" or graphic is None:
            continue
        if numeric_grid(box.xyxy, words):
            box.cls = graphic
            continue
        edge = _assignment_column(box.xyxy, words)
        if edge is not None:
            left, top, right, bottom = box.xyxy
            if edge < right:
                comments = copy(box)
                comments.xyxy = [edge, top, right, bottom]
                result.boxes.append(comments)
            box.xyxy = [left, top, edge, bottom]
            box.cls = graphic
    _unassigned_captions(result, blocks)
