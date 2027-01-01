"""Identify small colored labels used as literal model tokens and in quoted examples."""

import re
from bisect import bisect_left, bisect_right
from collections import Counter
from itertools import groupby

import pymupdf as pdf

from scisvc.translation.formula_boxes import glyph_lines
from scisvc.translation.geometry import horizontal_rules, overlap_area
from scisvc.translation.grids import GRID_LAYOUT
from scisvc.translation.structure import replace_region


def marked_examples(blocks, page):
    """Keep words linked to physical correction marks in quoted examples.

    Detect aligned, detached labels before asking MuPDF for editorial
    styles. Count strikes and underlines on words, never label frames.
    A list, an ordinary underline or a tracked edit alone isn't enough.
    """

    def label(block):
        name, sep, body = block[4].partition("\n")
        if sep and re.fullmatch(r"[A-Za-z]\d*[.:]?", name.strip()) and len(body.split()) >= 3:
            return name.strip()

    if sum(bool(label(b)) for b in blocks) < 3 or not hasattr(page, "get_textpage"):
        return
    styled = page.get_text("dict", flags=pdf.TEXTFLAGS_TEXT | pdf.TEXT_COLLECT_STYLES)["blocks"]
    for active, group in groupby(blocks, lambda b: bool(label(b))):
        if not active:
            continue
        examples = list(group)
        if len({label(b) for b in examples}) < 3:
            continue
        rect = pdf.Rect()
        for block in examples:
            rect.include_rect(block[:4])
        if any(other not in examples and overlap_area(other[:4], rect) for other in blocks):
            continue
        evidence = []
        for row in styled:
            lines = row.get("lines", [])
            if (
                len(lines) < 2
                or abs(lines[0]["bbox"][0] - rect.x0) > 2
                or not rect.contains(row["bbox"])
            ):
                continue
            _, y, right, bottom = lines[0]["bbox"]
            x, top, *_ = lines[1]["bbox"]
            if x - right < 0.5 * (bottom - y) or abs(top - y) > 0.35 * (bottom - y):
                continue
            # MuPDF char_flags bits 0 and 1 are strikeout and underline.
            flags = {
                s["char_flags"] & 3
                for line in lines[1:]
                for s in line["spans"]
                if any(c.isalpha() for c in s["text"])
            }
            evidence.append(flags)
        if (
            len(evidence) == len(examples)
            and any(1 in flags for flags in evidence)
            and sum(2 in flags for flags in evidence) >= 2
        ):
            yield list(rect), tuple(t for b in examples for t in b[4].splitlines() if t.strip())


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


def compact_fills(drawings):
    """Small filled paths can anchor text without any corresponding glyph."""
    return [
        (x, y, r, b)
        for op, (x, y, r, b) in drawings
        if op == "fill-path" and 1.5 < b - y < 16 and 0.7 * (b - y) < r - x < 3 * (b - y)
    ]


def reserve_legends(result, blocks, words, fills):
    """Keep a single row of repeated chart keys with its printed labels.

    Swatches must sit in actual gaps, directly before different text runs
    from one compact block. A box behind prose is not a chart key.
    """
    swatches = [mark for mark in fills if mark[3] - mark[1] > 3]
    if not result.boxes or len(swatches) < 3:
        return
    for x, y, r, b, text, index, *_ in blocks:
        height = b - y
        if not (4 < height < 20 and text.count("\n") >= 2):
            continue
        marks = [
            (a, c)
            for a, t, c, d in swatches
            if x - height * 2 <= a < c < r
            and y < (t + d) / 2 < b
            and 0.35 * height < d - t < height
        ]
        if len(marks) < 3:
            continue
        runs = [(u, w) for u, _, w, _, _, block, *_ in words if block == index]
        keys = {
            left
            for a, c in marks
            for left, _ in runs
            if c <= left < c + height and not any(u < c and w > a for u, w in runs)
        }
        if len(keys) >= 3:
            replace_region(result, [(GRID_LAYOUT, [x, y, r, b])], words)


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


def _quoted_fields(labels, lines, rules, words, blocks):
    """Keep annotated output fields literal, with questions and notes still translatable.

    In a ruled examples table, a field starts with a repeated bold lead-in.
    A colored box by itself does not make a prose paragraph a quotation.
    """
    if len(labels) < 6:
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
            anchors = {}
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
                top = h - 0.9 * style["size"]
                starts.append((top, word, start))
                anchors[top] = first, style
            if len(starts) < 4:
                continue
            starts.sort()
            counts = Counter(word for _, word, _ in starts)
            if sum(n >= 2 for n in counts.values()) < 2 or not any(
                0 < starts[0][0] - h <= 15 for h in bars
            ):
                continue
            quoted, prose = {}, []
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
                    quoted[top, last] = anchors[top]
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
            yield [left, starts[0][0], end, base], [x, y, right, bottom], prose, quoted
            break


def reserve_quoted_fields(result, labels, lines, rules, words, blocks):
    if not result.boxes:
        return
    for table, caption, prose, _ in _quoted_fields(labels, lines, rules, words, blocks):
        replace_region(result, [(GRID_LAYOUT, table), *prose], words)
        replace_region(result, [("table_caption", caption)], words)


def _rows(lines, left, right, start, stop):
    rows = {}
    for line in lines:
        for ch, _ in line:
            x, y = ch["origin"]
            if not (left <= x < right and start < y < stop) or ch["c"].isspace():
                continue
            row = rows.setdefault(round(y, 1), pdf.Rect())
            row.include_rect(ch["bbox"])
    return sorted(rows.items())


def _line_moves(ref, rendered, region, anchor, size):
    """Only tighten a collision between fields with matching line counts.

    Keep the first baseline fixed. Check actual glyph bounds, so a different
    baseline count, scripts, or too little room for the font prevent the move.
    """
    if len(ref) < 2 or len(ref) != len(rendered) or abs(ref[0][0] - rendered[0][0]) > 0.3:
        return []
    if not ref[-1][1].y1 < anchor < rendered[-1][1].y1:
        return []
    floor = region.y0
    changes = []
    for (at, _), (origin, ink) in zip(ref, rendered, strict=True):
        delta = at - origin
        if delta > 0.3 or -delta >= size or ink.y0 + delta < floor:
            return []
        floor = ink.y1 + delta
        if abs(delta) > 0.15:
            changes.append((pdf.Rect(region.x0, origin - 0.15, region.x1, origin + 0.15), 0, delta))
    return changes if floor <= region.y1 else []


def callout_repairs(source, page, dx, paths):
    """Check reflow against the same source fields used during layout."""
    targets = list(frames(paths, dx))
    if not targets:
        return [], []
    lines = list(glyph_lines(source, ink=True))
    labels = framed_labels(source.get_drawings(), lines)
    if not labels:
        return [], []
    target = list(glyph_lines(page, ink=True))
    detached = list(_detached(labels, target, dx, paths, targets))
    if len(labels) < 6:
        return detached, []
    tables = _quoted_fields(
        labels,
        lines,
        list(horizontal_rules(source)),
        source.get_text("words"),
        source.get_text("blocks"),
    )
    moves = []
    for _, _, prose, quoted in tables:
        for _, (x, y, r, b) in prose:
            # A protected label on a fixed baseline sets the end of this field.
            next_label = next(
                (tag for (top, _), tag in quoted.items() if abs(top - b - 1) < 0.1), None
            )
            if not next_label:
                continue
            anchor, style = next_label
            start, bottom = anchor["origin"]
            if not any(
                c["c"] == anchor["c"]
                and s["font"] == style["font"]
                and abs(c["origin"][0] - dx - start) < 0.1
                and abs(c["origin"][1] - bottom) < 0.1
                for line in target
                for c, s in line
            ):
                continue
            region = pdf.Rect(x + dx, y - 1, r + dx, b + 1)
            ref = _rows(lines, x, r, y - 1, bottom - 0.2)
            rows = _rows(target, x + dx, r + dx, y - 1, bottom - 0.2)
            changes = _line_moves(ref, rows, region, anchor["bbox"][1], style["size"])
            if not changes or any(region.intersects(d["rect"]) for d in paths):
                continue
            if any(region.intersects(link["from"]) for link in page.get_links()) or any(
                region.intersects(i["bbox"]) for i in page.get_image_info()
            ):
                continue
            moves.extend(changes)
    return detached, moves


def _detached(original, target, dx, paths, targets):
    """Only remove an original outline whose colored label moved with surrounding text."""
    letters = [
        (c, pdf.sRGB_to_rgb(s["color"]))
        for line in target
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
