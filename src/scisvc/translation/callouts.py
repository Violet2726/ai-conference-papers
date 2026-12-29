"""Identify small colored labels used as literal model tokens and in quoted examples."""

import re
from bisect import bisect_left, bisect_right
from collections import Counter

import pymupdf as pdf

from scisvc.translation.formula_boxes import glyph_lines
from scisvc.translation.grids import GRID_LAYOUT
from scisvc.translation.structure import replace_region


def frames(paths, dx=0):
    for path in paths:
        rect = path["rect"]
        ink = path.get("color")
        if (
            path["type"] == "s"
            and len(path["items"]) == 1
            and path["items"][0][0] == "re"
            and path.get("stroke_opacity") == 1
            and 0 < path["width"] <= 1
            and rect.x0 >= dx
            and 3 < rect.height < 18
            and 1.4 * rect.height < rect.width < 9 * rect.height
            and ink
            and max(ink) - min(ink) > 0.08
        ):
            yield rect, tuple(round(v * 255) for v in ink)


def framed_labels(paths, lines):
    """Require tight, matching text ink. Avoid inferring tokens from a chart legend."""
    boxes = list(frames(paths))
    if len(boxes) < 2:
        return []
    letters = sorted(
        ((c, span["color"]) for line in lines for c, span in line if not c["c"].isspace()),
        key=lambda pair: pair[0]["origin"][1],
    )
    ys = [c["origin"][1] for c, _ in letters]
    labels = []
    for rect, color in boxes:
        first, last = bisect_left(ys, rect.y0), bisect_right(ys, rect.y1)
        run = [
            (c, ink)
            for c, ink in letters[first:last]
            if rect.x0 < (c["bbox"][0] + c["bbox"][2]) / 2 < rect.x1
        ]
        if not run or any(
            max(abs(x - y) for x, y in zip(color, pdf.sRGB_to_rgb(ink), strict=True)) > 1
            for _, ink in run
        ):
            continue
        ink = pdf.Rect()
        run.sort(key=lambda pair: pair[0]["origin"][0])
        for c, _ in run:
            ink.include_rect(c["bbox"])
        token = "".join(c["c"] for c, _ in run)
        if (
            token.isascii()
            and token.isalpha()
            and len(token) >= 3
            and rect.contains(ink)
            and ink.height >= 0.55 * rect.height
            and rect.width - ink.width < rect.height
        ):
            labels.append((rect, color, token, ink))
    counts = Counter((color, text) for _, color, text, _ in labels)
    return labels if any(n >= 2 for n in counts.values()) else []


def reserve_quoted_fields(result, labels, lines, rules, words, blocks):
    """Keep annotated output fields literal, with questions and notes still translatable.

    In a ruled examples table, a field starts with a repeated bold lead-in.
    A colored box by itself does not make a prose paragraph a quotation.
    """
    if len(labels) < 6 or not result.boxes:
        return
    for x, y, right, bottom, caption, *_ in blocks:
        if not re.match(r"(?i)^\s*Table\s+(?:[A-Z]?\d+|[IVX]+)\s*[:.]", caption):
            continue
        for left, end, base in rules:
            if not (
                0 < y - base <= 22
                and left <= x
                and end >= right
                and abs(left + end - x - right) < 16
            ):
                continue
            bars = [h for a, b, h in rules if h < base and max(abs(left - a), abs(b - end)) < 1]
            if len(bars) < 2:
                continue
            starts = []
            for line in lines:
                if not line:
                    continue
                first, style = line[0]
                u, h = first["origin"]
                if not (
                    left <= u <= left + 6
                    and min(bars) < h < base
                    and style["flags"] & pdf.TEXT_FONT_BOLD
                    and not style["color"]
                    and first["c"].isalpha()
                ):
                    continue
                word = "".join(c["c"] for c, _ in line).split()[0]
                # A repeated all-caps field key can be the very acronym
                # whose expansion is the value. Keep the key outside the
                # translation when an actual gutter separates the value.
                start = left + 1
                if re.fullmatch(r"[A-Z](?:&?[A-Z])+", word):
                    following = sorted(
                        (a, b) for a, t, b, v, *_ in words if left < a < end and t < h < v
                    )
                    if len(following) > 1 and following[1][0] - following[0][1] >= 2:
                        start = following[1][0]
                starts.append((h - 0.9 * style["size"], word, start))
            if len(starts) < 4:
                continue
            starts.sort()
            counts = Counter(word for _, word, _ in starts)
            if sum(n >= 2 for n in counts.values()) < 2 or not any(
                0 < starts[0][0] - h <= 15 for h in bars
            ):
                continue
            quoted, prose = [], []
            colors = Counter()
            for i, (top, word, start) in enumerate(starts):
                last = starts[i + 1][0] if i + 1 < len(starts) else base
                last = min((h for h in bars if top < h < last), default=last)
                hits = [
                    color
                    for rect, color, _, _ in labels
                    if left < rect.x0 < end and top < (rect.y0 + rect.y1) / 2 < last
                ]
                if counts[word] >= 2 and len(hits) >= 2:
                    colors.update(hits)
                    quoted.append((top, last))
                else:
                    prose.append(
                        (
                            "plain text",
                            [start if counts[word] >= 2 else left + 1, top + 1, end - 1, last - 1],
                        )
                    )
            if len(quoted) < 2 or sum(n >= 2 for n in colors.values()) < 2:
                continue
            if any(layer[3] - layer[1] < 4 for _, layer in prose):
                continue
            # A missing lead-in after a divider is not evidence of a quotation.
            regions = [*quoted, *((b[1] - 1, b[3] + 1) for _, b in prose)]
            if any(
                left < (w[0] + w[2]) / 2 < end
                and starts[0][0] < (mid := (w[1] + w[3]) / 2) < base
                and not any(t <= mid <= b for t, b in regions)
                for w in words
            ):
                continue
            # Keep even two uncolored fields separate. Broken horizontal
            # rules between them can be too short for layout detection.
            replace_region(result, [(GRID_LAYOUT, [left, starts[0][0], end, base]), *prose], words)
            replace_region(result, [("table_caption", [x, y, right, bottom])], words)
            break


def detached_frames(source, page, dx, paths):
    """Only remove an original outline whose colored label moved with surrounding text."""
    targets = list(frames(paths, dx))
    if not targets:
        return
    original = framed_labels(source.get_drawings(), glyph_lines(source, ink=True))
    if not original:
        return
    # Decode once even for pages with dozens of markers in the examples.
    letters = [
        (c, pdf.sRGB_to_rgb(s["color"]))
        for line in glyph_lines(page, ink=True)
        for c, s in line
        if c["origin"][0] >= dx and not c["c"].isspace()
    ]
    colored = {
        color: [
            c for c, ink in letters if max(abs(x - y) for x, y in zip(ink, color, strict=True)) <= 1
        ]
        for color in {color for _, color, _, _ in original}
    }
    outlines = {tuple(b) for b, _ in targets}
    for rect, color in targets:
        old = rect + (-dx, 0, -dx, 0)
        token = next(
            (
                label
                for box, ink, label, _ in original
                if color == ink and max(abs(a - b) for a, b in zip(old, box, strict=True)) < 0.1
            ),
            None,
        )
        if not token:
            continue
        run = colored[color]
        if token not in "".join(c["c"] for c in run):
            continue
        if token in "".join(c["c"] for c in run if rect.contains(c["origin"])):
            continue
        # A moved box can cross the abandoned one. An opaque white
        # figure background can also extend far beyond its clip.
        # Keep other, potentially connected artwork untouched.
        if any(
            rect.intersects(p["rect"])
            and not (p["type"] == "s" and tuple(p["rect"]) in outlines)
            and not (
                p["type"] == "f"
                and p.get("fill_opacity") == 1
                and p["fill"]
                and min(p["fill"]) > 0.99
                and p["rect"].contains(rect)
            )
            for p in paths
        ):
            continue
        yield rect
