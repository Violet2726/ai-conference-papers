"""Reconcile overlapping prose and formula regions using source word geometry."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from contextlib import contextmanager
from copy import copy
from itertools import groupby, pairwise, takewhile

import pymupdf

from scisvc.classification.decision import classify_row
from scisvc.classification.figures import is_sentence_shaped_row
from scisvc.text_shape import (
    AUTHOR_YEAR_CITATION,
    BRACKET_PIECES,
    NUMERIC_CITATION,
    SIMPLE_TUPLE,
    TEMPLATE_FIELD_PATTERN,
)
from scisvc.translation.continuations import _is_continuation_slice
from scisvc.translation.geometry import (
    engine_bounds,
    layout_class,
    merge_source_regions,
    overlap_area,
    subtract_box,
)
from scisvc.translation.line_edges import raised_label


def _covers(region, part):
    left, top, right, bottom = part
    area = (right - left) * (bottom - top)
    return area > 0 and overlap_area(region, part) >= 0.8 * area


def _contains(rect, x, y):
    return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def recover_numbered_displays(result, words):
    """Require a printed right-margin number, an equation and a free column gap.

    The layout detector can find the number alone. Without a display
    region the engine may reflow a roman operator name into a limit.
    Leave already assigned text, captions and equations untouched.
    """
    text = [b.xyxy for b in result.boxes if result.names[int(b.cls)] == "plain text"]
    for label in list(result.boxes):
        if result.names[int(label.cls)] != "formula_caption":
            continue
        x, top, right, bottom = label.xyxy
        if not any(
            _contains(label.xyxy, (a + c) / 2, (b + d) / 2)
            and re.fullmatch(r"\(\d+[a-z]?\)", token)
            for a, b, c, d, token, *_ in words
        ):
            continue
        em = bottom - top
        column = [r for r in text if abs(r[2] - right) < em and r[0] < x - 4 * em]
        above = max((r for r in column if r[3] < top), key=lambda r: r[3], default=None)
        below = min((r for r in column if r[1] > bottom), key=lambda r: r[1], default=None)
        if (
            above is None
            or below is None
            or abs(above[0] - below[0]) > em
            or below[1] - above[3] > 6 * em
        ):
            continue
        left = min(above[0], below[0])
        gap = (left, above[3], x, below[1])
        if any(b is not label and overlap_area(b.xyxy, gap) for b in result.boxes):
            continue
        members = [w for w in words if _contains(gap, (w[0] + w[2]) / 2, (w[1] + w[3]) / 2)]
        if not any(
            w[4] in {"=", "≤", "≥", "≔", "≈"} and w[1] < bottom and w[3] > top for w in members
        ):
            continue
        rect = pymupdf.Rect()
        for word in members:
            rect.include_rect(word[:4])
        if (
            rect.x0 < left + em
            or rect.x1 > x - em
            or rect.y0 < above[3] + 1
            or rect.y1 > below[1] - 1
            or rect.height < 1.3 * em
        ):
            continue
        formula = copy(label)
        formula.xyxy = list(rect)
        formula.cls = layout_class(result, "isolate_formula")
        result.boxes.append(formula)


def separate_formulas(result, source_blocks, source_words, text_label_ids) -> None:
    """Assign every source block once, using its words to resolve conflicts.

    Reserve words from touching a neighbouring display after padding.
    For overlapping detections, require the same word and translatable
    source block in both regions before removing the overlap.
    """
    if "isolate_formula" not in result.names.values() or not source_words:
        return
    words = {}
    for x0, y0, x1, y1, text, number, *_ in source_words:
        if isinstance(text, str) and text.strip():
            words.setdefault(int(number), []).append((x0, y0, x1, y1))
    formulas = {
        i: tuple(map(float, b.xyxy[:4]))
        for i, b in enumerate(result.boxes)
        if result.names[int(b.cls)] == "isolate_formula"
    }
    # The engine gives displays priority for even a sliver of glyph ink.
    # Its extra margin must not capture a bracket or ascender in the
    # neighbouring text line. Respect both the detector and the word.
    padding = {i: engine_bounds(f) for i, f in formulas.items()}
    cuts: dict[int, set[tuple[float, ...]]] = {}
    decisions = {}
    clipped = {}
    for i, box in enumerate(result.boxes):
        if int(box.cls) not in text_label_ids:
            continue
        label = result.names[int(box.cls)]
        bounds = tuple(map(float, box.xyxy[:4]))
        neighbours = {j: f for j, f in formulas.items() if overlap_area(bounds, padding[j])}
        regions = set()
        for block in source_blocks:
            if len(block) < 6 or not overlap_area(bounds, block[:4]):
                continue
            n = int(block[5])
            runs = words.get(n, ())
            inside = _covers(bounds, block[:4])
            if not inside and not neighbours:
                continue
            shared = [p for p in runs if _covers(bounds, p)]
            if not shared:
                continue
            for j, (left, top, right, bottom) in neighbours.items():
                for word in shared:
                    if (bottom <= word[1] or word[3] <= top) and overlap_area(padding[j], word):
                        cuts.setdefault(j, set()).add((left, word[1], right, word[3]))
            # A math font's taller line box can extend past a prose detector.
            # Resolve overlap for that line without shrinking the prose box.
            if not inside and not (
                len(shared) > len(runs) / 2
                and all(_contains(bounds, (a + c) / 2, (b + d) / 2) for a, b, c, d in runs)
                and is_sentence_shaped_row(block[4])
            ):
                continue
            key = (n, label)
            if key not in decisions:
                decisions[key] = classify_row(block[4], label).should_translate
            if not decisions[key]:
                continue
            left, top, right, bottom = map(float, block[:4])
            region = (left - 0.5, top - 0.5, right + 0.5, bottom + 0.5)
            if inside:
                regions.add(region)
            for j, f in neighbours.items():
                if inside:
                    if any(_covers(f, p) for p in shared):
                        cuts.setdefault(j, set()).add(region)
                elif _covers(region, f) and all(_covers(f, p) for p in shared):
                    # Duplicate detections of the same sentence. A residual
                    # strip here would claim the ascenders after padding.
                    cuts.setdefault(j, set()).add(f)
        if regions:
            clipped[i] = merge_source_regions(bounds, regions)

    # A partly covered source block can leave a line or word outside
    # all the clipped boxes. Keep that detector's coverage intact.
    owned = list(formulas.values()) + [r for group in clipped.values() for r in group]
    unclaimed = [
        (x, y)
        for runs in words.values()
        for x, y in (((a + c) / 2, (b + d) / 2) for a, b, c, d in runs)
        if not any(_contains(r, x, y) for r in owned)
    ]
    layers = []
    for i, box in enumerate(result.boxes):
        if i in cuts:
            parts = [formulas[i]]
            for block in sorted(cuts[i]):
                # The engine expands every retained strip before assigning
                # glyphs. Reserve the same margin around the prose first.
                protected = engine_bounds(pymupdf.Rect(block).irect)
                parts = [fragment for r in parts for fragment in subtract_box(r, protected)]
        elif clipped.get(i) and not any(_contains(box.xyxy, x, y) for x, y in unclaimed):
            parts = clipped[i]
            if len(parts) > 1:
                parts = coherent_slices(parts, result.names[int(box.cls)], source_blocks)
        else:
            layers.append(box)
            continue
        for part in parts:
            region = copy(box)
            region.xyxy = list(part)
            layers.append(region)
    result.boxes = layers


def coherent_slices(parts, label, source_blocks):
    """Keep a wrapped title or unfinished sentence in its original text region.

    The caller already selected text regions. A hanging caption or note can
    break at the same PDF block boundaries as the main text.
    """

    def text(rect):
        return " ".join(
            str(t).strip()
            for a, b, c, d, t, *_ in source_blocks
            if _contains(rect, (a + c) / 2, (b + d) / 2)
        )

    def continues(first, following):
        # These slices share one detector box. A separate link run can
        # start a PDF text block at a parenthesised surname. Require the
        # words *after* a complete citation to continue mid-sentence.
        second = " ".join(following.split())
        citation = AUTHOR_YEAR_CITATION.match(second) or NUMERIC_CITATION.match(second)
        if citation:
            second = second[citation.end() :].lstrip()
            if not second or not second[0].islower() and second[0] not in ",;":
                return False
            if first.rstrip().endswith((".", "!", "?")):
                return False
        return _is_continuation_slice(first, label, second)

    ordered = sorted(parts, key=lambda rect: rect[1])
    merged = [ordered[0]]
    for rect in ordered[1:]:
        left, top, right, bottom = merged[-1]
        a, b, c, d = rect
        gap = b - bottom
        if (
            0 <= gap <= 0.4 * min(bottom - top, d - b)
            and min(right, c) - max(left, a) >= 0.7 * min(right - left, c - a)
            and (
                label == "title"
                or (
                    is_sentence_shaped_row(first := text(merged[-1]))
                    or re.search(r"[a-z][-\u00ad]$", first)
                )
                and continues(first, text(rect))
            )
        ):
            merged[-1] = (min(left, a), top, max(right, c), d)
        else:
            merged.append(rect)
    return merged


def painted_span(span):
    # MuPDF marks filled glyphs with bit 3 and stroked glyphs with bit 4.
    return span["alpha"] and span["char_flags"] & ((1 << 3) | (1 << 4))


# Without a Unicode map a TeX hat can share a code with a Latin letter.
def glyph_lines(page, *, ink=False):
    flags = (
        pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_IGNORE_ACTUALTEXT
    ) & ~pymupdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE
    if ink:
        flags |= pymupdf.TEXT_ACCURATE_BBOXES
    for block in page.get_textpage(flags=flags).extractRAWDICT()["blocks"]:
        for line in block["lines"]:
            if line["dir"] == (1.0, 0.0):
                yield [
                    (char, span)
                    for span in line["spans"]
                    if painted_span(span)
                    for char in span["chars"]
                ]


def accent_pairs(chars, left=0.0):
    for i, ((mark, style), (base, font)) in enumerate(pairwise(chars)):
        c = mark["c"]
        if len(c) != 1 or (c != "\ufffd" and unicodedata.category(c) not in {"Lm", "Sk", "Mn"}):
            continue
        if mark["origin"][0] < left or not base["c"].isalpha():
            continue
        # A following letter in the same run indicates an accented
        # word or name. Don't turn part of that word into math.
        if i + 2 < len(chars) and chars[i + 2][1] is font and chars[i + 2][0]["c"].isalpha():
            continue
        size = font["size"]
        if size <= 0 or not 0.75 * size <= style["size"] <= 1.25 * size:
            continue
        rise = base["origin"][1] - mark["origin"][1]
        if not 0 <= rise <= 0.7 * size or (style["font"] == font["font"] and rise <= 0.1 * size):
            continue
        a, b = pymupdf.Rect(mark["bbox"]), pymupdf.Rect(base["bbox"])
        # Superscripts, primes and adjacent punctuation sit to one side.
        if (a & b).width > min(a.width, b.width) / 2:
            yield (mark, style), (base, font)
            # A second overprint can sit directly above an existing
            # accent. Both levels are printed evidence, not prose.
            if i:
                top, cap = chars[i - 1]
                if (
                    len(top["c"]) == 1
                    and unicodedata.category(top["c"]) in {"Lm", "Sk", "Mn"}
                    and abs(cap["size"] - style["size"]) < 0.01
                    and abs(top["origin"][0] - mark["origin"][0]) < 0.1 * size
                    and 0.1 * size < mark["origin"][1] - top["origin"][1] < 0.7 * size
                ):
                    yield (top, cap), (mark, style)


def accent_groups(chars, left=0.0):
    for (mark, _), (base, _) in accent_pairs(chars, left):
        yield (mark["c"], base["c"]), pymupdf.Rect(mark["bbox"]) | pymupdf.Rect(base["bbox"])


def variable_accents(page, *, left=0.0):
    """Yield attached overprints in the selected portion of the page."""
    for line in glyph_lines(page):
        yield from accent_groups(line, left)


@contextmanager
def precise_ink():
    # Accurate ink extents need quad corrections off only during extraction.
    # This runs inside the isolated document worker.
    previous = pymupdf.TOOLS.unset_quad_corrections()
    try:
        pymupdf.TOOLS.unset_quad_corrections(True)
        yield
    finally:
        pymupdf.TOOLS.unset_quad_corrections(bool(previous))


def measured_lines(page):
    with precise_ink():
        return list(glyph_lines(page, ink=True))


def _separate_baselines(ink, left, right, baseline, next_y, size):
    """Confirm a white band between the rows, including scripts and accents.

    The paragraph builder scans horizontal ink in quarter-point bins.
    With a clear gap, it assigns the two operands separate line IDs
    inside the same paragraph, so the translator can move them together.
    """
    low, high = baseline - size * 0.1, next_y - size * 0.55
    spans = sorted(
        (y, b)
        for line in ink
        for c, _ in line
        for x, y, r, b in [c["bbox"]]
        if not c["c"].isspace() and left < (x + r) / 2 < right and low < b and y < high
    )
    for y, b in spans:
        if y - low >= 0.75:
            return True
        low = max(low, b)
    return high - low >= 0.75


def _split_math_wraps(result, lines, scripts=(), page=None):
    """End a layout run where math crosses the right edge of the column.

    A formula continuing at the left margin would otherwise be assigned
    a single rectangle covering the text between those two positions.
    """
    from babeldoc.format.pdf.document_il.utils.formular_helper import is_formulas_font

    explicit = [b.xyxy for b in result.boxes if result.names[int(b.cls)] == "formula"]
    # A bold Roman base with a subscript is mathematical even when its
    # font is also used for ordinary text. Use the same geometry as the
    # inline layout pass before a wrapped relation can span both lines.
    explicit.extend(scripts)

    def in_formula(char, style):
        x, y = char["origin"]
        return (
            is_formulas_font(style["font"], None)
            or unicodedata.category(char["c"]) == "Sm"
            or any(_contains(rect, x, y - 0.3 * style["size"]) for rect in explicit)
        )

    ink = None
    for upper, lower in pairwise(lines):
        before = next((pair for pair in reversed(upper) if not pair[0]["c"].isspace()), None)
        after = next((pair for pair in lower if not pair[0]["c"].isspace()), None)
        if before is None or after is None:
            continue
        (a, fa), (b, fb) = before, after
        x, y = a["origin"]
        u, v = b["origin"]
        size = max(fa["size"], fb["size"])
        if u >= x or not 0.6 * size < v - y < 2 * size:
            continue
        # The engine also treats decimal digits adjacent to maths as formula
        # glyphs. Purely numeric runs can still reflow as ordinary prose.
        math_a, math_b = in_formula(a, fa), in_formula(b, fb)
        # The accent may be in a text font even though its base is a variable.
        if math_a and not math_b and unicodedata.category(b["c"]) in {"Lm", "Sk", "Mn"}:
            math_b = any(mark is b for (mark, _), _ in accent_pairs(lower))
        if not (math_a and (math_b or b["c"].isdecimal()) or math_b and a["c"].isdecimal()):
            continue
        # A single terminal operand before a closing fence is broken
        # out by the paragraph parser already. Splitting this row again
        # resets placeholder IDs inside the argument list and can turn
        # the operand into a detached mark or displaced prose.
        if a["c"] in "=<>≤≥" and b["c"].isalpha():
            lhs = "".join(c["c"] for c, _ in upper)
            rhs = "".join(c["c"] for c, _ in lower).lstrip()
            if re.search(r"\([^()]*$", lhs) and re.match(r"^\w\)\s", rhs):
                continue
        for i, box in enumerate(result.boxes):
            if result.names[int(box.cls)] != "plain text":
                continue
            left, top, right, bottom = box.xyxy
            if (
                not _contains(box.xyxy, x, y)
                or not _contains(box.xyxy, u, v)
                or x - u < 0.75 * (right - left)
            ):
                continue
            # Preserve a relation with its right-hand operand in the
            # translation unit unless ink actually bridges the two lines.
            if page is not None and a["c"] in "=∈∉<>≤≥≠≈≡⊂⊆⊇⊃→∝" and math_b:
                if ink is None:
                    ink = measured_lines(page)
                if _separate_baselines(ink, left, right, y, v, size):
                    break
            cut = (a["bbox"][3] + b["bbox"][1]) / 2
            part = copy(box)
            box.xyxy = [left, top, right, cut]
            part.xyxy = [left, cut, right, bottom]
            result.boxes.insert(i + 1, part)
            break


def script_groups(chars, stacked=()):
    """Group a base with both scripts, even if they occupy separate PDF lines."""
    for i, ((base, font), (_, style)) in enumerate(pairwise(chars)):
        if font is style or not base["c"].isalpha() or font["size"] <= 0:
            continue
        size = font["size"]
        start = i
        if i and chars[i - 1][1] is font and chars[i - 1][0]["c"].isalnum():
            # A named quantity can be typeset in the same Roman face as
            # the sentence. Require a tightly attached, lower index. A
            # raised note or a smaller neighbouring word is not a script.
            index = chars[i + 1][0]
            if not (
                index["c"].isalnum()
                and 0.10 <= (index["origin"][1] - base["origin"][1]) / size <= 0.45
                and -0.16 <= (index["bbox"][0] - base["bbox"][2]) / size <= 0.14
                and not any(box.contains(pymupdf.Rect(index["bbox"])) for box in stacked)
            ):
                continue
            while start and chars[start - 1][1] is font and chars[start - 1][0]["c"].isalpha():
                start -= 1
            if start == i or (
                start and chars[start - 1][1] is font and chars[start - 1][0]["c"].isalnum()
            ):
                continue
        rect = pymupdf.Rect(base["bbox"])
        variable = bool(font["flags"] & pymupdf.TEXT_FONT_ITALIC) or unicodedata.name(
            base["c"], ""
        ).startswith(("MATHEMATICAL", "GREEK"))
        edge = {True: rect.x1, False: rect.x1}
        end = i + 1
        for j in range(i + 1, len(chars)):
            char, span = chars[j]
            value = char["c"]
            # A font switch inside a raised index may add a synthetic
            # gap. The next glyph must still pass both geometry tests.
            if char.get("synthetic") and value.isspace() and span["size"] < size * 0.9:
                continue
            if not (
                value.isalnum() or value in "′″‴,.()[]{}" or unicodedata.category(value) == "Sm"
            ):
                break
            rise = (base["origin"][1] - char["origin"][1]) / size
            if not (0.48 * size <= span["size"] <= 0.9 * size and 0.10 <= abs(rise) <= 0.7):
                break
            if not -0.28 * size <= char["bbox"][0] - edge[rise > 0] <= 0.37 * size:
                break
            # A measured fraction beyond a prose space owns its own
            # numerator and denominator. They are not scripts of the
            # preceding upright letter, even on a short fraction bar.
            if (
                end == i + 1
                and not variable
                and stacked
                and char["bbox"][0] - rect.x1 > 0.16 * size
                and any(f.contains(pymupdf.Rect(char["bbox"])) for f in stacked)
            ):
                break
            variable |= rise < 0 or value in "′″‴"
            end = j + 1
            edge[rise > 0] = char["bbox"][2]
            rect |= pymupdf.Rect(char["bbox"])
        if end > i + 1 and variable:
            if start != i:
                rect |= pymupdf.Rect(chars[start][0]["bbox"])
            name = "".join(char["c"] for char, _ in chars[start:end] if not char["c"].isspace())
            yield rect, name, start


def _operator_runs(line):
    """A named operator may be set in the same upright face as normal text.

    Require a preceding mathematical sign and a directly attached
    subscript or argument fence. Do not rely on the operator's spelling.
    """
    for i, ((end, font), (argument, style)) in enumerate(pairwise(line)):
        if not end["c"].isalpha() or not 0 < font["size"]:
            continue
        size = font["size"]
        drop = (argument["origin"][1] - end["origin"][1]) / size
        if not (
            0.1 <= drop <= 0.7
            and 0.48 * size <= style["size"] <= 0.9 * size
            or argument["c"] in "([{"
            and abs(drop) <= 0.1
        ):
            continue
        if not -0.25 * size <= argument["bbox"][0] - end["bbox"][2] <= 0.35 * size:
            continue
        start = i
        while start and line[start - 1][1] is font and line[start - 1][0]["c"].isalpha():
            start -= 1
        if start == i:
            continue
        prev = start - 1
        while prev >= 0 and line[prev][0]["c"].isspace():
            prev -= 1
        if prev < 0 or unicodedata.category(line[prev][0]["c"]) != "Sm":
            continue
        yield pymupdf.Rect(line[start][0]["bbox"]) | pymupdf.Rect(end["bbox"])


def _field_boxes(line):
    """Protect a literal field as one glyph group even across font switches."""
    text = "".join(g["c"] for g, _ in line)
    if "{" not in text or len(line) != len(text):
        return
    for item in TEMPLATE_FIELD_PATTERN.finditer(text):
        if not item[0].startswith("{") or len(item[0]) < 4:
            continue
        chars = line[item.start() : item.end()]
        x, y = chars[0][0]["origin"]
        em = chars[0][1]["size"]
        last = chars[-1][0]["bbox"][2]
        if (
            last > x + 1
            and em > 0
            and all(
                abs(c["origin"][1] - y) < 0.3 * em and x <= c["origin"][0] < last for c, _ in chars
            )
        ):
            yield pymupdf.Rect(x + 0.5, y - 0.65 * em, last - 0.5, y + 0.05 * em)


def _cited_names(line):
    """A numeric suffix immediately before a citation can leave the word behind."""
    text = "".join(ch["c"] for ch, _ in line)
    if "[" not in text or len(text) != len(line):
        return
    for match in re.finditer(r"(?<![\w-])[A-Za-z][A-Za-z0-9-]*[A-Za-z]-?\d+(?=\s*\[\d)", text):
        if not any(c.isupper() for c in match[0]) or match[0].count("-") > 1:
            continue
        first, last = line[match.start()], line[match.end() - 1]
        # Footnotes and compound captions keep their own geometry.
        if abs(first[0]["origin"][1] - last[0]["origin"][1]) > first[1]["size"] * 0.12:
            continue
        box = pymupdf.Rect(first[0]["bbox"]) | pymupdf.Rect(last[0]["bbox"])
        if box.width > 2 and box.height > 2:
            yield box + (0.5, 0.5, -0.5, -0.5)


def _annotated_identifiers(line):
    """Keep a name and its numeric superscript together at their printed heights."""
    for i, ((prev, font), (char, span)) in enumerate(pairwise(line), 1):
        if not (char["c"].isdecimal() and prev["c"].isalnum() and raised_label(span, font)):
            continue
        start = i - 1
        while (
            start
            and line[start - 1][1] is font
            and (line[start - 1][0]["c"].isalnum() or line[start - 1][0]["c"] in "-_")
        ):
            start -= 1
        word = "".join(ch["c"] for ch, _ in line[start:i])
        if len(word) < 2 or not any(c.isalpha() for c in word) or word.islower() and word.isalpha():
            continue
        rect = pymupdf.Rect(span["bbox"])
        rect |= pymupdf.Rect(line[start][0]["bbox"])
        if rect.width > 2 and rect.height > 2:
            yield pymupdf.Rect(rect.x0 + 1, rect.y0 + 1, rect.x1 - 1, rect.y1 - 1)


def _word_bounds(line):
    """A piece of a word above an overline is not a numerator."""
    i = 0
    while i < len(line):
        char, style = line[i]
        i += 1
        if not char["c"].strip() or style["size"] <= 0:
            continue
        rect = pymupdf.Rect(char["bbox"])
        if char["c"].isalpha():
            while i < len(line) and line[i][1] is style and line[i][0]["c"].isalpha():
                rect |= pymupdf.Rect(line[i][0]["bbox"])
                i += 1
        # Subscripts can belong to an entire delimited expression,
        # such as a matrix norm. Its closing fence is the script base.
        c = char["c"]
        if c.isalnum() or unicodedata.category(c) == "Pe" or c in "|‖∥":
            top, bottom = rect.y0, rect.y1
            start = i
            while i < len(line):
                script, font = line[i]
                # Inferred spacing inside an attached script may be a TeX
                # operator gap. A gap before the first glyph starts a new word.
                if i > start and script.get("synthetic") and script["c"].isspace():
                    i += 1
                    continue
                side = pymupdf.Rect(script["bbox"])
                if not (
                    font["size"] < style["size"]
                    and abs(script["origin"][1] - char["origin"][1]) > 0.1 * style["size"]
                    and not script["c"].isspace()
                    and top < side.y1
                    and side.y0 < bottom
                    and rect.x0 <= side.x0 <= rect.x1 + font["size"] / 2
                ):
                    break
                rect |= side
                i += 1
        yield char["c"], style["size"], rect


def stacked_formulas(lines, rules):
    """Use ink positions, including root signs with no Unicode mapping.

    A radical meets the left endpoint of its overbar. A fraction has
    centred glyphs above and below its bar. Index just the thin rules
    by height so dense pages do not compare every glyph to every path.
    """
    if not rules:
        return
    rules = sorted(rules, key=lambda rule: rule[2])
    levels = [rule[2] for rule in rules]
    numerator = [pymupdf.Rect() for _ in rules]
    denominator = [pymupdf.Rect() for _ in rules]
    roots = {}
    for line in lines:
        for value, size, rect in _word_bounds(line):
            x0, y0, x1, y1 = rect
            for i in range(bisect_left(levels, y0 - size / 2), bisect_right(levels, y1 + size / 2)):
                a, b, y = rules[i]
                if (
                    value in {"√", "\ufffd"}
                    and abs(x1 - a) < 0.15 * size
                    and abs(y0 - y) < 0.15 * size
                ):
                    roots[i] = pymupdf.Rect(x0, min(y0, y), b, y1)
                    continue
                if x0 < a - 0.5 or x1 > b + 0.5:
                    continue
                if -0.25 * size < y - y1 < 0.47 * size and y0 < y:
                    numerator[i] |= rect
                elif -0.25 * size < y0 - y < 0.47 * size and y1 > y:
                    denominator[i] |= rect
    for i, (left, right, y) in enumerate(rules):
        if i in roots:
            yield roots[i]
            continue
        top, bottom = numerator[i], denominator[i]
        if top.is_empty or bottom.is_empty:
            continue
        union = top | bottom
        # Both rows share a centre and the wider one spans the rule.
        tolerance = union.height / 4
        if all(
            abs(x - y) <= tolerance
            for x, y in (
                (union.x0, left),
                (union.x1, right),
                ((top.x0 + top.x1) / 2, (bottom.x0 + bottom.x1) / 2),
            )
        ):
            yield union


def _fraction_arguments(lines, stacked):
    """Keep numeric tuples and products with stacked fractions inside their fences.

    Extraction often splits a fraction across text lines and inserts a space
    between digits. A bare numeric placeholder can then be reflowed as text.
    Include both printed fences, never an adjacent word or a neighbouring row.
    """
    if not stacked:
        return
    start = None
    for line in lines:
        for char, style in line:
            value = char["c"]
            if value in {"(", "["}:
                start = char
                size = style["size"]
                box = pymupdf.Rect(char["bbox"])
                continue
            if start is None or value.isspace():
                continue
            glyph = pymupdf.Rect(char["bbox"])
            if (
                abs(char["origin"][1] - start["origin"][1]) > 0.75 * size
                or glyph.x0 < start["bbox"][0]
                or glyph.x0 > box.x1 + size
            ):
                start = None
                continue
            box |= glyph
            if value in {")", "]"}:
                if any(box.contains(f) for f in stacked):
                    yield box
            elif value.isdigit() or value in {",", ".", "-", "−", "+", "×", "÷", "·"}:
                continue
            start = None


def reserve_matrices(result, lines, scripts):
    """Keep tall, extensible brackets and their entries out of prose reflow."""
    stacks = {}
    for line in lines:
        for char, _ in line:
            piece = char["c"].translate(BRACKET_PIECES)
            if piece in "⎡⎢⎣⎤⎥⎦":
                rect = pymupdf.Rect(char["bbox"])
                stacks.setdefault(round(rect.x0, 1), []).append((piece, rect))
    if len(stacks) < 2:
        return
    brackets = []
    for x in sorted(stacks):
        stack = sorted(stacks[x], key=lambda p: p[1].y0)
        text = "".join(c for c, _ in stack)
        for hit in re.finditer("⎡⎢{2,}⎣|⎤⎥{2,}⎦", text):
            run = stack[hit.start() : hit.end()]
            if any(b.y0 - a.y1 > max(a.height, b.height) for (_, a), (_, b) in pairwise(run)):
                continue
            brackets.append((hit[0][0], run[0][1] | run[-1][1], run[-1][1].height))
    for (start, a, size), (end, b, _) in pairwise(brackets):
        if (
            start != "⎡"
            or end != "⎤"
            or a.x1 >= b.x0
            or max(abs(a.y0 - b.y0), abs(a.y1 - b.y1)) > 1
        ):
            continue
        box = a | b
        if box.height < 4 * size:
            continue
        template = next(
            (
                r
                for r in result.boxes
                if result.names[int(r.cls)] == "plain text" and overlap_area(r.xyxy, box) > 0
            ),
            None,
        )
        if template is None:
            continue
        # The bottom piece of a TeX fence can have a shorter extracted
        # box than its painted extent. Include the last row of entries.
        for line in lines:
            for c, _ in line:
                x, y = c["origin"]
                if a.x1 <= x < b.x0 and a.y0 <= y <= a.y1 + size:
                    box |= pymupdf.Rect(c["bbox"])
        regions = [box]
        # Keep an adjacent scripted variable and equality sign on the
        # centre line. Do not extend the tall region through other rows.
        for line in lines:
            if not line or line[-1][0]["c"] != "=":
                continue
            sign = pymupdf.Rect(line[-1][0]["bbox"])
            if (
                not 0 <= box.x0 - sign.x1 < size
                or abs(sign.y0 + sign.y1 - box.y0 - box.y1) > 2 * size
            ):
                continue
            left = [
                r
                for r in scripts
                if 0 <= sign.x0 - r.x1 < size and r.y0 < sign.y1 and r.y1 > sign.y0
            ]
            if left:
                regions.append(min(left, key=lambda r: r.x0) | sign)
        for region in regions:
            fixed = copy(template)
            fixed.cls = layout_class(result, "isolate_formula")
            fixed.xyxy = list(region)
            result.boxes.append(fixed)


def argument_groups(lines):
    """Keep fenced arguments together even when scripts split the extraction line.

    A math-font separator between a closing fence and a variable can otherwise
    disappear before the translation callback. Only own a single physical line
    with a math variable in an argument list or an attached function call.
    """
    from babeldoc.format.pdf.document_il.utils.formular_helper import is_formulas_font

    pairs = {"(": ")", "[": "]", "{": "}"}

    def variable(style, char):
        return char.isalpha() and (
            is_formulas_font(style["font"], None)
            or unicodedata.name(char, "").startswith(("MATHEMATICAL", "GREEK"))
        )

    stack = []
    run = []
    for line in lines:
        # Roman identifiers can be operators too. Only a directly
        # attached argument list licenses a word inside the expression.
        text = "".join(c["c"] for c, _ in line)
        operators = (
            {i for match in re.finditer(r"[A-Za-z]{2,}(?=\()", text) for i in range(*match.span())}
            if "(" in text
            else set()
        )
        for i, (char, style) in enumerate(line):
            c = char["c"]
            if c.isspace():
                continue
            if run:
                prev = run[-1][0]
                size = max(run[0][1]["size"], style["size"])
                x, y = char["origin"]
                if (
                    abs(y - run[0][0]["origin"][1]) > size * 0.68
                    or x < prev["origin"][0] - size * 0.65
                    or x > prev["bbox"][2] + size
                ):
                    stack.clear()
                    run.clear()
            if c in pairs:
                # A variable immediately before the opening fence is
                # additional evidence even for a single-argument call.
                call = False
                if i and c == "(":
                    before, face = line[i - 1]
                    call = (
                        variable(face, before["c"])
                        and abs(char["origin"][0] - before["bbox"][2]) < style["size"] * 0.32
                    )
                stack.append((len(run), call, call))
            if not stack:
                continue
            run.append((char, style))
            start, mathematical, separated = stack[-1]
            if c in ")]}":
                stack.pop()
                if pairs[run[start][0]["c"]] != c:
                    stack.clear()
                else:
                    if separated and (
                        mathematical
                        or SIMPLE_TUPLE.fullmatch("".join(g["c"] for g, _ in run[start:]))
                    ):
                        rect = pymupdf.Rect()
                        for glyph, _ in run[start:]:
                            rect.include_rect(glyph["bbox"])
                        yield pymupdf.Rect(rect.x0 + 1, rect.y0 + 1, rect.x1 - 1, rect.y1 - 1)
                    if mathematical and stack:
                        parent, _, boundary = stack[-1]
                        stack[-1] = parent, True, boundary
            elif c in ",;|":
                # Both facts belong to the whole list. A middle ellipsis,
                # integer or nested expression must not clear either one.
                stack[-1] = start, mathematical or is_formulas_font(style["font"], None), True
            elif c.isalpha():
                if variable(style, c):
                    stack[-1] = start, True, separated
                elif i in operators:
                    continue
                elif len(run) > 1 and run[-2][0]["c"].isalpha() and run[-2][1] is style:
                    stack.clear()
            if not stack:
                run.clear()


def _wide_formulas(lines):
    """Keep operators and arguments with a wide TeX accent, even across extraction lines."""

    def tex(pair):
        return bool(re.fullmatch(r"(?:CM(?:EX|MI|R|SY)|MSBM)\d+", pair[1]["font"]))

    stream = (pair for line in lines for pair in line if not pair[0]["c"].isspace())
    for formula, group in groupby(stream, tex):
        if not formula:
            continue
        run = list(group)
        if not any(
            s["font"].startswith("MSBM")
            and c["c"] == "\ufffd"
            and c["bbox"][2] - c["bbox"][0] > 1.4 * s["size"]
            for c, s in run
        ):
            continue
        if re.search(r"[a-zA-Z]{5}", "".join(c["c"] for c, s in run)):
            continue
        rect = pymupdf.Rect()
        size = max(s["size"] for c, s in run)
        for c, _ in run:
            rect.include_rect(c["bbox"])
        if rect.height < 3 * size and rect.width >= 2 * size:
            yield rect


def split_display_leads(result, words, stacked):
    """Give an equation defining a finite sum its own baseline below a fraction.

    A paragraph can begin with a definition that includes a set of labels in
    the operator's subscript. Reflowing its limits as prose both changes the
    labels and can push the paragraph into the preceding denominator. Require
    an actual fraction, an inline equality with a braced domain, and a clear
    line break before assigning separate text regions.
    """
    if not stacked or not any("∈" in w[4] for w in words):
        return
    for box in list(result.boxes):
        if result.names[int(box.cls)] != "plain text":
            continue
        x, top, right, bottom = box.xyxy
        row = [
            w for w in words if x < (w[0] + w[2]) / 2 < right and top < (w[1] + w[3]) / 2 < bottom
        ]
        if len(row) < 6 or row[0][4].lower() != "where" or row[2][4] != "=":
            continue
        height = row[0][3] - row[0][1]
        if not any(0 <= top - f.y1 < height / 3 and x < f.x0 < f.x1 < right for f in stacked):
            continue
        first = list(takewhile(lambda w, edge=top + height: (w[1] + w[3]) / 2 < edge, row))
        end = next((i for i, w in enumerate(first) if w[4].endswith(".")), None)
        if (
            end is None
            or end < 4
            or end + 1 >= len(first)
            or first[end + 1][0] - first[end][2] < 2
            or not first[end][4].endswith(").")
            or first[1][0] - first[0][2] < 2
            or not any(
                "∈" in w[4] and 0 < w[3] - w[1] < height * 0.85 and w[3] > first[0][3]
                for w in first[:end]
            )
            or not re.search(r"∈\{[^{}]*,[^{}]*\}", "".join(w[4] for w in first[: end + 1]))
        ):
            continue
        line_end = max(w[3] for w in first)
        if (
            len(row) == len(first)
            or bottom - line_end < height * 0.7
            or min(w[1] for w in row[len(first) :]) < line_end
        ):
            continue
        following = copy(box)
        following.xyxy = [x, line_end + 1, right, bottom]
        label = copy(box)
        label.xyxy = [row[0][0], top + 1, row[0][2] - 1, line_end - 2]
        formula = copy(box)
        formula.cls = layout_class(result, "isolate_formula")
        formula.xyxy = [first[1][0] + 1, top + 1, first[end][2] - 1, line_end - 1]
        box.xyxy = [first[end + 1][0], top + 1, right, line_end - 1]
        result.boxes.extend([label, formula, following])


def protect_variable_groups(result, lines, stacked, urls=(), tokens=(), *, page=None) -> None:
    """Keep relative glyph positions intact as prose moves around the formula."""
    if not result.boxes:
        return
    scripts = [rect for rect, _, _ in script_groups([g for line in lines for g in line], stacked)]
    reserve_matrices(result, lines, scripts)
    _split_math_wraps(result, lines, scripts, page)
    boxes = list(stacked)
    boxes.extend(_fraction_arguments(lines, stacked))
    boxes.extend(urls)
    boxes.extend(tokens)
    boxes.extend(_wide_formulas(lines))
    boxes.extend(argument_groups(lines))
    boxes.extend(scripts)
    overprints = set()
    for chars in lines:
        for (mark, _), (base, style) in accent_pairs(chars):
            rect = pymupdf.Rect(mark["bbox"]) | pymupdf.Rect(base["bbox"])
            # An extension font may put the nominal descender far below
            # a mark painted above the base. Reserve only the base line.
            baseline, em = base["origin"][1], style["size"]
            if rect.y1 > baseline + 0.5 * em:
                rect.y0 = min(rect.y0, baseline - em)
                rect.y1 = baseline + 0.05 * em
            # The top layer is small enough to pass an area-based
            # containment test while *all* its ink is still uncovered.
            if not base["c"].isalpha():
                overprints.add(tuple(rect))
            boxes.append(rect)
        boxes.extend(_operator_runs(chars))
        boxes.extend(_field_boxes(chars))
        boxes.extend(_annotated_identifiers(chars))
        boxes.extend(_cited_names(chars))
    if not boxes:
        return
    label = layout_class(result, "formula")

    # Outside prose the engine promotes formula regions to isolated
    # displays. Their expanded edges can remove ink from the row above.
    text = [
        engine_bounds(b.xyxy)
        for b in result.boxes
        if result.names[int(b.cls)]
        in {
            "title",
            "plain text",
            "list_item",
            "figure_caption",
            "table_caption",
            "table_cell",
            "abandon",
        }
    ]
    owned = []
    for rect in sorted(boxes, key=lambda r: -r.get_area()):
        region = engine_bounds(rect)
        if not any(
            overlap_area(b, region) * 2 >= (region[2] - region[0]) * (region[3] - region[1])
            for b in text
        ):
            continue
        if any(
            _covers(group, rect) and (tuple(rect) not in overprints or group.y0 <= rect.y0)
            for group in owned
        ):
            continue
        owned.append(rect)
    for rect in sorted(owned, key=lambda box: (box.y0, box.x0)):
        region = copy(result.boxes[0])
        region.xyxy = list(rect)
        region.cls = label
        result.boxes.append(region)
