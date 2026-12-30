"""Recover explanatory text and panel captions without moving chart labels."""

from __future__ import annotations

import re
from copy import copy
from itertools import groupby

from scisvc.classification.figures import (
    PANEL_DESIGNATOR,
    is_panel_caption_row,
    is_sentence_shaped_row,
)


def _groups(lines):
    group = []
    lines = list(lines)
    for i, (rect, text) in enumerate(lines):
        if group:
            last = group[-1][0]
            height = max(last[3] - last[1], rect[3] - rect[1])
            distance = rect[1] - last[1]
            # Justified captions can arrive as several short runs on one
            # baseline. Join within the source block before testing the
            # enumeration and indentation of the next physical line.
            new_panel = PANEL_DESIGNATOR.match(text)
            # A separately printed panel letter may live in another
            # block. The next line can prove that two justified runs
            # belong together: it returns to the same left edge, spans
            # both runs, and continues a sentence at normal line pitch.
            following = lines[i + 1] if i + 1 < len(lines) else None
            spanning = following and (
                following[1][:1].islower()
                and abs(following[0][0] - last[0]) < 0.5 * height
                and following[0][2] > (rect[0] + rect[2]) / 2
                and 0.6 * height < following[0][1] - last[1] < 1.65 * height
            )
            if (
                not new_panel
                and (PANEL_DESIGNATOR.match(group[0][1]) or spanning)
                and abs(distance) <= height / 4
                and 0 <= rect[0] - last[2] <= (2.5 if spanning else 1.5) * height
            ):
                group[-1] = (
                    (last[0], min(last[1], rect[1]), rect[2], max(last[3], rect[3])),
                    group[-1][1] + " " + text,
                )
                continue
            if (
                new_panel
                or not 0.5 * height <= distance <= 1.9 * height
                or abs(rect[0] - last[0]) > max(height * 1.25, 4.0)
            ):
                yield group
                group = []
        group.append((rect, text))
    if group:
        yield group


def prose_panels(lines, headings=()):
    """Give each numbered heading and each explanation its own text region."""
    for group in _groups(lines):
        if is_panel_caption_row(group[0][1]):
            label = "figure_caption"
        else:
            if len(group) < 2:
                continue
            joined = " ".join(text for _, text in group)
            if not is_sentence_shaped_row(joined) or not re.search(r"[.!?](?:\s|$)", joined):
                continue
            if not re.search(r"[A-Za-z]{3,}\s+[a-z]{2,}\b", joined) or "•" in joined:
                continue
            label = "plain text"
        rects = [rect for rect, _ in group]
        left = min(r[0] for r in rects) - 0.4
        right = max(r[2] for r in rects) + 0.4
        # A diagram can contain several bold prompts and their explanations
        # within one text block. Keep each run of emphasis on its source rows.
        for bold, run in groupby(rects, key=lambda r: tuple(r) in headings):
            block = list(run)
            yield (
                "title" if bold and len(block) < len(group) else label,
                [left, min(r[1] for r in block) - 0.4, right, max(r[3] for r in block) + 0.4],
            )


def add_panel(result, bounds, parent, text_bounds, kind):
    label = next((i for i, value in result.names.items() if value == kind), None)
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
