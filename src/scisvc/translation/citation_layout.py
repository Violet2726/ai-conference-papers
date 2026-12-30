"""Source-confirmed glyph movements for author citations in translated text."""

import re
from itertools import pairwise

import pymupdf

from scisvc.translation.formula_boxes import glyph_lines

# Some TeX fonts print accents as a separate glyph over an adjacent letter.
# Treat a mark as part of a name only if the source proves that placement.
_MARKS = "¨¸´ˇ˘¯˜˚"
_NAME = re.compile(
    r"([A-Z][A-Za-z]*) ?([" + _MARKS + r"]) ?([a-z]+)(?=\s+et al\b|[,，]\s*[12]\d{3})"
)


def _name_accents(original):
    placements = {}
    for row in original:
        text = "".join(c["c"] for c, _ in row)
        if len(row) != len(text):
            continue
        for match in _NAME.finditer(text):
            i = match.start(2)
            mark, style = row[i]
            size = style["size"]
            if not size or len(match[1] + match[3]) < 4:
                continue
            for j in (match.end(1) - 1, match.start(3)):
                letter = row[j][0]
                x, y = (
                    (a - b) / size for a, b in zip(mark["origin"], letter["origin"], strict=True)
                )
                if abs(x) < 0.24 and abs(y) < 0.25:
                    placements[match.groups()] = (style["font"], j < i, x, y)
    return placements


def _move_point(mark, x, y):
    a, b = mark["origin"]
    return pymupdf.Rect(a - 0.01, b - 0.01, a + 0.01, b + 0.01), x - a, y - b


def _reattach_name(line, text, bounds, placements):
    match = _NAME.search(text)
    if not match or len(line) != len(text) or match.groups() not in placements:
        return []
    font, prior, dx, dy = placements[match.groups()]
    i = match.start(2)
    mark, style = line[i]
    left, right = line[match.end(1) - 1][0], line[match.start(3)][0]
    size = style["size"]
    if style["font"] != font or any(
        abs(c["origin"][1] - right["origin"][1]) > 0.25 or abs(s["size"] - size) > 0.5
        for c, s in line
        if c is not mark
    ):
        return []
    # Close only the space inserted around this accent. All other advances
    # on the same line, including the punctuation after the name, stay intact.
    gap = right["origin"][0] - left["bbox"][2]
    if not 0.15 * size < gap < 1.5 * size:
        return []
    a, b = left["origin"] if prior else (right["origin"][0] - gap, right["origin"][1])
    # Include any actual space between the accent and the next letter.
    # Leaving it behind can split text extraction into two overlapping lines.
    following = line[i + 1][0]
    tail = pymupdf.Rect(following["origin"][0] - 0.01, bounds.y0, bounds.x1, bounds.y1)
    return [_move_point(mark, a + dx * size, b + dy * size), (tail, -gap, 0)]


def joined_citations(source, page, dx, paths):
    """Reunite a wrapped surname only when it fits the original column.

    The compositor may break before a wide final letter even after a line
    has room for it. Stay on two proven prose baselines and preserve every
    original glyph. A formula, another ink object or a different font size
    in the moving line makes the candidate ineligible.
    """
    # Try the inexpensive text test before extracting per-character boxes.
    text = page.get_text("text", flags=pymupdf.TEXTFLAGS_TEXT)
    accented = any(mark in text for mark in _MARKS)
    if not accented and not re.search(r"[A-Za-z]\n[a-z]+(?:\s+et al|,\s*[12]\d{3})", text):
        return []
    evidence = " ".join(source.get_text("text", flags=pymupdf.TEXTFLAGS_TEXT).split())
    lines = []
    for row in glyph_lines(page):
        if row and row[0][0]["origin"][0] >= dx:
            bounds = pymupdf.Rect()
            for c, _ in row:
                bounds.include_rect(c["bbox"])
            lines.append((row, "".join(c["c"] for c, _ in row), bounds))
    blocked = [d["rect"] for d in paths] + [
        link["from"] for link in page.get_links() if link.get("from")
    ]
    blocked.extend(pymupdf.Rect(item["bbox"]) for item in page.get_image_info())
    placements = _name_accents(glyph_lines(source)) if accented else {}
    shifts = []
    touched = set()
    for row, value, bounds in lines:
        if (
            placements
            and (adjust := _reattach_name(row, value, bounds, placements))
            and not any(r.intersects(bounds) for r in blocked)
            and not any(r is not bounds and r.intersects(bounds) for _, _, r in lines)
        ):
            shifts.extend(adjust)
            touched.add(id(row))
    moved = None
    for (upper, a, box), (lower, b, below) in pairwise(lines):
        if upper is moved or id(upper) in touched or id(lower) in touched or len(upper) != len(a):
            continue
        part = re.match(r"([a-z]+)(,?)\s*(?=et al\b|[12]\d{3})", b)
        if not part or not (
            start := re.search(r"(?<![A-Za-z])([A-Z][A-Za-z]*[" + _MARKS + r"]?) ?$", a)
        ):
            continue
        word = start[1] + part[1]
        if not re.search(r"(?<!\w)" + re.escape(word) + r"(?=\s+et al\b|,\s*[12]\d{3})", evidence):
            continue
        last, font = upper[-1]
        first, other = lower[0]
        size = font["size"]
        dy = last["origin"][1] - first["origin"][1]
        if (
            abs(box.x0 - below.x0) > 1
            or box.width < size * 8
            or below.width < size * 6
            or font["font"] != other["font"]
            or not size < -dy < 1.9 * size
            or len(b) != len(lower)
            or any(
                abs(c["origin"][1] - first["origin"][1]) > 0.25 or abs(s["size"] - size) > 0.5
                for c, s in lower
            )
        ):
            continue
        # Only use width demonstrated by nearby lines in the same column.
        x0 = first["origin"][0]
        cut = lower[part.end()][0]["origin"][0]
        offset = last["bbox"][2] - x0
        right = max(
            r.x1
            for _, _, r in lines
            if abs(r.x0 - below.x0) < 1 and abs(r.y0 - below.y0) < size * 5
        )
        if start[1][-1] in _MARKS:
            if (
                not (marked := _NAME.match(a + b, start.start()))
                or marked.groups() not in placements
            ):
                continue
            family, prior, mark_x, mark_y = placements[marked.groups()]
            mark, mark_font = upper[marked.start(2)]
            base = upper[marked.end(1) - 1][0]
            if not prior or mark_font["font"] != family or abs(mark_font["size"] - size) > 0.5:
                continue
            offset = base["bbox"][2] - x0
        ink_end = lower[part.end(2) - 1][0]["bbox"][2] + offset
        if ink_end > right or cut <= x0:
            continue
        extra = pymupdf.Rect(last["bbox"][2], box.y0, cut + offset, box.y1)
        if any(r.intersects(extra) or r.intersects(below) for r in blocked):
            continue
        if any(
            r is not below and r is not box and (r.intersects(extra) or r.intersects(below))
            for _, _, r in lines
        ):
            continue
        if start[1][-1] in _MARKS:
            bx, by = base["origin"]
            shifts.append(_move_point(mark, bx + mark_x * size, by + mark_y * size))
        segment = below + (-0.01, 0, 0, 0)
        segment.x1 = cut - 0.01
        rest = below + (-0.01, 0, 0, 0)
        rest.x0 = cut - 0.01
        shifts.extend(((segment, offset, dy), (rest, x0 - cut, 0)))
        moved = lower
    return shifts
