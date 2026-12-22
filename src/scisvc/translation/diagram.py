"""Distinguish wrapped explanations inside diagrams from headings, axes and legends."""

from __future__ import annotations

import re
from copy import copy

from scisvc.classification.figures import is_sentence_shaped_row


def _groups(lines):
    group = []
    for rect, text in lines:
        if group:
            last = group[-1][0]
            height = max(last[3] - last[1], rect[3] - rect[1])
            distance = rect[1] - last[1]
            if not 0.5 * height <= distance <= 1.9 * height or abs(rect[0] - last[0]) > max(
                height * 1.25, 4.0
            ):
                yield group
                group = []
        group.append((rect, text))
    if group:
        yield group


def prose_panels(lines):
    """Use both physical flow and a complete sentence as evidence of prose."""
    for group in _groups(lines):
        if len(group) < 2:
            continue
        joined = " ".join(text for _, text in group)
        if not is_sentence_shaped_row(joined) or not re.search(r"[.!?](?:\s|$)", joined):
            continue
        if not re.search(r"[A-Za-z]{3,}\s+[a-z]{2,}\b", joined) or "•" in joined:
            continue
        rects = [rect for rect, _ in group]
        yield [
            min(r[0] for r in rects) - 0.4,
            min(r[1] for r in rects) - 0.4,
            max(r[2] for r in rects) + 0.4,
            max(r[3] for r in rects) + 0.4,
        ]


def add_panel(result, bounds, parent, text_bounds):
    label = next((i for i, value in result.names.items() if value == "plain text"), None)
    if label is None:
        return
    x0, y0, x1, y1 = bounds
    for a, b, c, d in text_bounds:
        if min(x1, c) - max(x0, a) > 1 and min(y1, d) - max(y0, b) > 1:
            return
    box = copy(parent)
    box.cls = label
    box.xyxy = bounds
    result.boxes.append(box)
    text_bounds.append(bounds)
