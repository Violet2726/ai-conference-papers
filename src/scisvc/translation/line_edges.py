"""Repair missing ends of ordinary prose lines using the original PDF's word geometry."""

from __future__ import annotations

import re
from itertools import groupby

import pymupdf

from scisvc.vocabulary import REFERENCE_LABEL_WORDS

_HYPHENS = str.maketrans("", "", "-‐‑–")


NOTE_SYMBOLS = frozenset("*∗†‡")


def raised_label(span, previous, *, leading=False):
    """MuPDF may flag a whole line of small type. Require a local rise in the baseline."""
    if (
        previous
        and (leading or span["flags"] & pymupdf.TEXT_FONT_SUPERSCRIPT)
        and span["size"] < previous["size"]
        and previous["origin"][1] - span["origin"][1] > previous["size"] * 0.2
    ):
        number = "".join(c["c"] for c in span["chars"]).strip()
        if number.isdecimal() or number in NOTE_SYMBOLS:
            return number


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
                    if len(line) >= 3:
                        yield line
                    line = []
            line.append(w)
        if len(line) >= 3:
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
        # A numbered reference followed by lower-case body text is
        # part of the sentence, even if the label itself was clipped.
        locator = (
            line[0][4].casefold().rstrip(".") in REFERENCE_LABEL_WORDS
            and re.fullmatch(r"(?:[A-Z]\.\d+|\d+)(?:\.\d+)*", line[1][4])
            and line[2][4][:1].islower()
        )
        covered = min(end, x1) - max(start, x0)
        if covered < width * 0.72 and not (locator and x0 <= line[2][2] and covered >= width / 2):
            continue
        if not all(y0 <= (w[1] + w[3]) / 2 <= y1 for w in (line[0], line[-1])):
            continue
        for side in ("left", "right"):
            clipped = (
                [w for w in line if w[0] < x0] if side == "left" else [w for w in line if w[2] > x1]
            )
            if not clipped or len(clipped) > 4:
                continue
            if not all(
                (locator and w is line[1])
                or w[4].strip('",.:;!?“”()').translate(_HYPHENS).isalpha()
                for w in clipped
            ):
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


def margin_counters(words, children):
    """Identify line numbers when comparing a container with the paragraphs inside it.

    A run of consecutive standalone integers outside *every* child is common in
    review manuscripts. Counting them as orphan prose makes the broad, low
    confidence detection win and merges an entire page into one paragraph.
    They remain on the page when the individual paragraph detections win.
    """
    if not children:
        return set()
    left = min(box[0] for box in children)
    right = max(box[2] for box in children)
    candidates = []
    for i, w in enumerate(words):
        token = w[4].strip()
        if not token.isascii() or not token.isdigit() or len(token) > 4:
            continue
        if w[2] + 8 <= left:
            edge = w[2]
        elif w[0] >= right + 8:
            edge = w[0]
        else:
            continue
        candidates.append((w[1], edge, int(token), i))
    ignored = set()
    run = []
    for row in sorted(candidates):
        top, edge, num, _ = row
        if run and (num != run[-1][2] + 1 or abs(edge - run[0][1]) > 2.5 or top <= run[-1][0]):
            if len(run) >= 5:
                ignored.update(item[3] for item in run)
            run.clear()
        run.append(row)
    if len(run) >= 5:
        ignored.update(item[3] for item in run)
    return ignored


def same_line_detection(a, b):
    """Competing predictions of almost the same text cannot veto each other's correction."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    return (
        width > 0
        and height > 0
        and width >= 0.72 * max(a[2] - a[0], b[2] - b[0])
        and height >= 0.8 * max(a[3] - a[1], b[3] - b[1])
    )
