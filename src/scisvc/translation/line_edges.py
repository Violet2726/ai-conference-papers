"""Repair missing ends of ordinary prose lines using the original PDF's word geometry."""

from __future__ import annotations

from itertools import groupby


def prose_lines(words):
    """Yield contiguous runs. A column gutter or a table gap terminates the evidence."""
    keys = [w for w in words if len(w) >= 8 and w[4] and w[2] > w[0] and w[3] > w[1]]
    for _, group in groupby(keys, key=lambda w: w[5:7]):
        line = []
        for w in group:
            if line:
                previous = line[-1]
                height = max(w[3] - w[1], previous[3] - previous[1])
                if w[0] < previous[0] or w[0] - previous[2] > height:
                    if len(line) >= 5:
                        yield line
                    line = []
            line.append(w)
        if len(line) >= 5:
            yield line


def expand_prose(bounds, lines, obstacles):
    """Recover clipped words only along a line the detection already owns.

    Prefer direct evidence to a fixed expansion in points. Detection can omit a
    short introduction to a long line, including *all* of its first word. A
    majority of one continuous line must already belong to this box. Never
    cross another region, a numeric label, or an isolated formula to reach it.
    """
    x0, y0, x1, y1 = bounds
    left, right = x0, x1
    for line in lines:
        start, end = line[0][0], line[-1][2]
        width = end - start
        if width <= 0 or (start >= x0 and end <= x1):
            continue
        if min(end, x1) - max(start, x0) < width * 0.72:
            continue
        if not all(y0 <= (w[1] + w[3]) / 2 <= y1 for w in (line[0], line[-1])):
            continue
        for side in ("left", "right"):
            clipped = (
                [w for w in line if w[0] < x0] if side == "left" else [w for w in line if w[2] > x1]
            )
            if not clipped or len(clipped) > 4:
                continue
            if not all(w[4].strip('",.:;!?“”()').replace("-", "").isalpha() for w in clipped):
                continue
            if any(
                a <= (w[0] + w[2]) / 2 <= c and b <= (w[1] + w[3]) / 2 <= d
                for a, b, c, d in obstacles
                for w in clipped
            ):
                continue
            if side == "left":
                left = min(left, start - 0.5)
            else:
                right = max(right, end + 0.5)
    return left, right
