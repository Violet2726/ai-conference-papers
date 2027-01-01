"""Repair missing ends of ordinary prose lines using the original PDF's word geometry."""

from __future__ import annotations

import math
import re
from itertools import groupby, pairwise

import pymupdf

from scisvc.text_shape import LIST_GLYPHS
from scisvc.vocabulary import REFERENCE_LABEL_WORDS, REFERENCE_NAMES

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
        number = (
            span["text"] if "text" in span else "".join(c["c"] for c in span["chars"])
        ).strip()
        if number.isdecimal() or number in NOTE_SYMBOLS:
            return number


def margin_bullet(text, left, edge):
    return text[:1] in LIST_GLYPHS and left <= edge + 3


def printed_prefixes(blocks):
    """Identify a raised note or repeated list margin with the text it introduces."""
    # List items can be separate blocks, even in the same column. Require
    # the same printed glyph at a block margin twice on this page.
    bullets: dict[str, list[str]] = {}
    for block in blocks:
        for line in block.get("lines", ()):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if spans and spans[0]["text"].lstrip()[:1] in LIST_GLYPHS:
                text = "".join(span["text"] for span in line["spans"]).strip()
                if margin_bullet(text, line["bbox"][0], block["bbox"][0]) and text[1:2].isspace():
                    bullets.setdefault(text[0], []).append(text[1:].strip())
                continue
            if len(spans) < 2 or len(spans[0]["text"].strip()) > 3:
                continue
            marker, body = spans[:2]
            if (number := raised_label(marker, body, leading=True)) and 0 <= body["origin"][
                0
            ] - marker["origin"][0] < 3 * body["size"]:
                yield number, "".join(span["text"] for span in spans[1:])
    for marker, bodies in bullets.items():
        if len(bodies) >= 2:
            yield from ((marker, body) for body in bodies)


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
        name = line[0][4].casefold().rstrip(".")
        locator = (
            (name in REFERENCE_LABEL_WORDS or name in REFERENCE_NAMES)
            and re.fullmatch(r"(?:[A-Z]\.\d+|\d+)(?:\.\d+)*", line[1][4])
            and (
                line[2][4][:1].islower()
                # A numbered statement can open with an author citation.
                # Require the body in this detection and a closed citation.
                or (
                    line[2][0] < x0 < line[2][2]
                    and re.match(r"\(+[A-Z]", line[2][4])
                    and re.search(r"\b(?:19|20)\d{2}[a-z]?\)", " ".join(w[4] for w in line[2:8]))
                )
            )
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


def _side_bearings(page, line, span):
    """Measure available whitespace at punctuation, excluding ink above or below it."""
    em = span["size"]
    if not 5 <= em <= 24:
        return
    rect = pymupdf.Rect(line["bbox"])
    baseline = span["origin"][1]
    rect.y0, rect.y1 = baseline - 0.91 * em, baseline + 0.18 * em
    if rect.width > 1400 or not page.rect.contains(rect):
        return
    scale = 4
    pix = page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale), clip=rect, colorspace=pymupdf.csGRAY, annots=False
    )
    data = pix.samples
    for prev, char in pairwise(span["chars"]):
        x = char["origin"][0]
        # A change from prose to an original math font can add a second
        # gap after an explicit space. Preserve the space's entire advance.
        if prev["c"] == " " and x - prev["bbox"][2] > 0.1 * em:
            limit = min(0.45 * em, x - prev["bbox"][2])
        elif prev["c"] in "，。！？：；、）】》」』" or char["c"] in "（【《「『":
            limit = 0.45 * em
        else:
            continue
        low = high = round(scale * x) - pix.x
        if not 0 < low < pix.width:
            continue
        while low > 0 and min(data[low - 1 :: pix.width]) > 246:
            low -= 1
        while high < pix.width and min(data[high :: pix.width]) > 246:
            high += 1
        # Keep a visible gap. A small typeface or the next glyph's
        # left bearing alone must not release a whole em.
        free = (high - low) / scale - 0.1 * em
        if free > 0:
            yield x, min(limit, free)


def _tighten(gaps, amount, end, baseline):
    if amount <= 0 or not gaps:
        return
    ratio = min(1.0, amount / sum(g for _, g in gaps))
    offset = 0.0
    for (start, available), (stop, _) in pairwise([*gaps, (end, 0.0)]):
        offset += available * ratio
        yield (
            pymupdf.Rect(start - 0.01, baseline - 0.05, stop - 0.02, baseline + 0.05),
            -offset,
            0.0,
        )


def _same_type(span, other):
    return all(span[key] == other[key] for key in ("size", "font", "color"))


def _continuation(reference, block, first, span, carried):
    """Identify the prefix to join and the right edge of its own column."""
    right = "".join(c["c"] for c in span["chars"])
    tail = re.match(r"([%％‰℃°）])[：；，。！？、]?\s*(?=[\u3400-\u9fff])", right)
    prev = first["spans"][-1]
    x, _ = span["origin"]
    em, baseline = span["size"], prev["origin"][1]
    line = [c for s in first["spans"] for c in s["chars"]]
    left = "".join(c["c"] for c in line)
    if not re.search(r"[\u3400-\u9fff]", left):
        return None
    if tail:
        # The last number or variable can be in a separate formula font.
        # Require one baseline and use the entire line for spacing.
        if (
            not _same_type(first["spans"][0], span)
            or any(abs(c["origin"][1] - baseline) > 0.01 for c in line)
            or any(abs(s["size"] - em) > 0.01 for s in first["spans"])
        ):
            return None
        if tail[1] == "）":
            head = re.search(r"（\s*([a-zA-Z])$", left)
            if not head:
                return None
            term = rf"\(\s*{head[1]}\s*\)"
        else:
            head = re.search(r"(?<![.\d])\d+(?:\.\d+)?(?:[-–]\d+(?:\.\d+)?)?$", left)
            if not head:
                return None
            term = rf"(?<![.\d]){re.escape(head[0])}\s*{re.escape(tail[1])}"
        prev = {**prev, "chars": line}
        block = None
    else:
        if carried or not _same_type(prev, span):
            return None
        head = re.search(r"(?<![\w-])([A-Za-z0-9][\w-]{0,15})$", left, re.ASCII)
        tail = re.match(
            r"([A-Za-z0-9][\w-]{0,15})(?![\w-])[）：；，。！？、】]*(?:\s+|(?=[\u3400-\u9fff]))",
            right,
            re.ASCII,
        )
        if not head or not tail:
            return None
        a, b = re.escape(head[1]), re.escape(tail[1])
        term = rf"(?a)(?<![\w-]){a}{b}(?![\w-])"
        separated = re.compile(rf"(?a)(?<![\w-]){a}\s+{b}(?![\w-])")
        if any(separated.search(row[4]) for row in reference):
            return None

    # One paragraph can cross PDF text blocks. Require the original
    # spelling in this column. A shared translated block independently
    # proves its width even where the original ends in a short line.
    edges = [
        r
        for u, v, r, b, text, *_ in reference
        if abs(u - x) < em and v <= baseline <= b and re.search(term, text)
    ]
    if len(edges) != 1:
        return None
    edge = max(edges[0], block["bbox"][2]) if block else edges[0]
    # Allow a partial hanging bearing, with a separate clearance check.
    hang = 0.4 * em if tail[0].rstrip()[-1] in "）：；，。！？、" else 0
    return tail.end(), edge + hang, prev


def _join_word(reference, page, block, first, second, links, carried):
    """Move a source-attested continuation back to its preceding baseline."""
    if first["dir"] != (1.0, 0.0) or second["dir"] != first["dir"]:
        return
    span = second["spans"][0]
    x, y = span["origin"]
    em = span["size"]
    baseline = first["spans"][-1]["origin"][1]
    if (
        x < 0
        or not 5 <= em <= 20
        or not em < y - baseline < 2 * em
        or abs(first["bbox"][0] - x) > 0.1 * em
    ):
        return
    # The final letter of an italic name and its following punctuation
    # can be different runs. Never cross an internal gap or a size change.
    spans = second["spans"]
    if len(spans) > 1:
        if any(
            abs(s["size"] - em) > 0.01 or abs(s["origin"][0] - p["bbox"][2]) > 0.1
            for p, s in pairwise(spans)
        ):
            return
        span = {**span, "chars": [c for s in spans for c in s["chars"]]}
    join = _continuation(reference, block, first, span, carried)
    if not join:
        return
    count, edge, prev = join
    chars = span["chars"]
    if (
        count >= len(chars)
        or any(r.intersects(second["bbox"]) or r.intersects(first["bbox"]) for r in links)
        or any(abs(c["origin"][1] - y) > 0.01 for c in chars)
    ):
        return
    # Only use clear space inside this paragraph. Leave the column
    # gap, links, different fonts and neighbouring line starts alone.
    end = prev["bbox"][2] + carried
    rest = chars[count]["origin"][0]
    next_end = end + chars[count - 1]["bbox"][2] - x
    width = page.rect.width
    if x < width * 0.5 and edge <= width * 0.63:
        edge = min(edge, width * 0.49)
    trim = max(0.0, next_end - edge)
    gaps = list(_side_bearings(page, first, prev)) if trim and not carried else []
    available = sum(g for _, g in gaps)
    if trim > available or edge <= end:
        return
    # If existing bearings suffice, keep the entire ending inside the
    # old line. Italic ink can extend a little beyond a glyph's advance.
    if trim and next_end - end <= available:
        trim = next_end - end
    if next_end - trim > prev["bbox"][2]:
        blank = pymupdf.Rect(
            prev["bbox"][2], baseline - em * 0.93, next_end - trim, baseline + em * 0.16
        )
        if not page.rect.contains(blank) or any(r.intersects(blank) for r in links):
            return
        # MuPDF rounds the left clip edge down. The fractional edge pixel
        # can belong to the last printed letter, outside the proposed gap.
        blank.x0 = math.ceil(blank.x0 * 4) / 4
        mask = page.get_pixmap(
            matrix=pymupdf.Matrix(4, 4), clip=blank, colorspace=pymupdf.csGRAY, annots=False
        )
        if not mask.width or not mask.height or min(mask.samples) < 247:
            return
    yield from _tighten(gaps, trim, end, baseline)
    yield pymupdf.Rect(x - 0.01, y - 0.05, rest - 0.02, y + 0.05), end - trim - x, baseline - y
    yield pymupdf.Rect(rest - 0.01, y - 0.05, second["bbox"][2], y + 0.05), x - rest, 0


def prose_spacing(source, page, occupied=()):
    """Keep short words and hanging marks clear of the next column.

    Use side bearings only when the white space is visible. The PDF
    writer independently checks glyph identity, order and coordinates.
    """
    pair = re.compile(r"[）】》」』][，。！？：；、]")
    text = page.get_text()
    if not re.search(r"[\u3400-\u9fff]", text):
        return
    split = re.search(r"[A-Za-z0-9]\n[A-Za-z0-9）%％‰℃°]", text)
    if not split and not pair.search(text):
        return
    w = source.rect.width
    blocks = page.get_text("rawdict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]
    links = [link["from"] for link in page.get_links()]
    for rect, dx, dy in occupied:
        links.extend((rect, rect + (dx, dy, dx, dy)))
    used = set()
    if split:
        reference = source.get_text("blocks", flags=pymupdf.TEXTFLAGS_TEXT)
        rows = [(block, line) for block in blocks for line in block["lines"]]
        carried = 0.0
        for (block, first), (other, second) in pairwise(rows):
            offset, carried = carried, 0.0
            if block["bbox"][0] < 0 or block["bbox"][2] - block["bbox"][0] < 0.19 * w:
                continue
            shared = block if other is block else None
            changes = list(_join_word(reference, page, shared, first, second, links, offset))
            if changes:
                used.update([id(first), id(second)])
                # The next line may itself end in a divided quantity.
                carried = changes[-1][1]
                yield from changes
    if not pair.search(text):
        return
    columns = [
        (x, r)
        for x, _, r, *_ in source.get_text("blocks", flags=pymupdf.TEXTFLAGS_TEXT)
        if 0.18 * w < r - x < 0.48 * w
    ]
    right = [x for x, _ in columns if 0.5 * w < x < 0.58 * w]
    if not right:
        return
    lines = [
        line
        for block in blocks
        for line in block["lines"]
        if line["dir"] == (1.0, 0.0) and id(line) not in used
    ]
    opposite = [
        line["bbox"]
        for line in lines
        if 0.5 * w < line["bbox"][0] < 0.58 * w and line["bbox"][2] - line["bbox"][0] > 0.17 * w
    ]
    for line in lines:
        x, y, r, b = line["bbox"]
        if not (0.04 * w < x < 0.26 * w and 0.49 * w < r < 0.56 * w and len(line["spans"]) == 1):
            continue
        span = line["spans"][0]
        chars = span["chars"]
        if not pair.fullmatch("".join(c["c"] for c in chars[-2:])):
            continue
        em = span["size"]
        neighbor = min(
            (u for u, v, _, z in opposite if min(b, z) - max(y, v) > 0.55 * em), default=None
        )
        if (
            not neighbor
            or r + 0.54 * em <= neighbor
            or chars[-1]["origin"][0] >= neighbor - 0.02
            or not any(abs(u - neighbor) < em * 0.35 for u in right)
            or not any(abs(x - lx) < em and end < w / 2 for lx, end in columns)
            or any(rect.intersects(line["bbox"]) for rect in links)
        ):
            continue
        baseline = span["origin"][1]
        if any(abs(c["origin"][1] - baseline) > 0.01 for c in chars):
            continue
        gaps = list(_side_bearings(page, line, span))
        yield from _tighten(gaps, r - neighbor + 0.54 * em, neighbor, baseline)
