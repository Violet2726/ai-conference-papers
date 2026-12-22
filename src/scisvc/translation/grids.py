"""Keep numeric grids in source coordinates and translate captions as complete blocks."""

from __future__ import annotations

import re
from collections import Counter

_VALUE = re.compile(r"^[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?[*†‡]?$")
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


def align_tables(result, words, blocks) -> None:
    # In the layout engine a figure is a graphic region. A single paragraph
    # spanning several numeric columns would typeset the labels across rules.
    graphic = next((i for i, name in result.names.items() if name == "figure"), None)
    for box in result.boxes:
        label = result.names.get(int(box.cls), "")
        if label in {"figure_caption", "table_caption", "table_footnote"}:
            box.xyxy = caption_bounds(box.xyxy, blocks)
        if label == "table" and graphic is not None and numeric_grid(box.xyxy, words):
            box.cls = graphic
