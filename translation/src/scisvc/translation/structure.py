"""Extract baseline, font and marker geometry, then assign detector boxes to line groups."""

from __future__ import annotations

import re
import unicodedata
from copy import copy
from itertools import groupby, pairwise
from math import floor
from statistics import median

import pymupdf

from scisvc.classification.annotations import _is_pseudocode_instruction_line, is_code_fragment
from scisvc.classification.decision import classify_row
from scisvc.classification.figures import is_sentence_shaped_row
from scisvc.text_shape import CAPTION_PREFIX, ENUMERATED_ROW, TEMPLATE_FIELD_PATTERN
from scisvc.translation.contents import contents_rows
from scisvc.translation.formula_boxes import accent_pairs, glyph_lines
from scisvc.translation.geometry import background_rects, layout_class, overlap_area, subtract_box
from scisvc.translation.grids import GRID_LAYOUT
from scisvc.translation.line_groups import structured_row_bands


def recover_display_prose(result, words):
    """Resolve two display detections that disagree about the introductory lines.

    Leave the shared display and the intervening expression in place. Only
    word runs with their own ink boundaries on a physical line can reflow.
    """
    displays = [b for b in result.boxes if result.names[int(b.cls)] == "isolate_formula"]
    if len(displays) < 2:
        return
    for outer in displays:
        x, y, r, b = outer.xyxy
        starts = [
            v
            for inner in displays
            for u, v, w, z in (inner.xyxy,)
            if y + 6 < v < y + (b - y) / 3 and abs(z - b) <= 3 and abs(u - x) + abs(w - r) <= 6
        ]
        if len(starts) != 1:
            continue
        boundary = starts[0]
        lead = [
            word
            for word in words
            if len(word) >= 7
            and x <= (word[0] + word[2]) / 2 <= r
            and y <= (word[1] + word[3]) / 2 < boundary
        ]
        if not any(unicodedata.category(c) == "Sm" for word in lead for c in word[4]):
            continue
        runs = []
        for _, row in groupby(lead, key=lambda w: w[5:7]):
            parts = list(row)
            for side in (parts, list(reversed(parts))):
                group = []
                for item in side:
                    if not re.fullmatch(r"(?:[A-Za-z]{2,}|[(]\d+(?:\.\d+)*[)])[.,:;]?", item[4]):
                        break
                    group.append(item)
                if len(group) == len(parts) or sum(item[4][0].isalpha() for item in group) < 3:
                    continue
                group.sort(key=lambda item: item[0])
                caption = " ".join(item[4] for item in group)
                if (
                    not caption[0].isupper()
                    or not classify_row(caption, "plain text").should_translate
                ):
                    continue
                box = pymupdf.Rect()
                for item in group:
                    box.include_rect(item[:4])
                if any(overlap_area(box, word[:4]) for word in lead if word not in group):
                    continue
                runs.append([box.x0 + 0.5, box.y0 + 0.5, box.x1 - 0.5, box.y1 - 0.5])
        if not runs:
            continue
        outer.cls = layout_class(result, GRID_LAYOUT)
        outer.xyxy = [x, y, r, boundary - 1]
        for run in runs:
            text = copy(outer)
            text.cls = layout_class(result, "plain text")
            text.xyxy = run
            result.boxes.append(text)


def formula_region(bounds, words, rules):
    """Keep a stacked assignment in place. Leave its inline comment editable."""
    left, top, right, bottom = bounds
    bars = [(a, b, y) for a, b, y in rules if left <= a < b <= right and top < y < bottom]
    if not bars:
        return None
    row = [
        (x0, (x0 + x1) / 2, (y0 + y1) / 2, text)
        for x0, y0, x1, y1, text, *_ in words
        if left <= (x0 + x1) / 2 <= right and top <= (y0 + y1) / 2 <= bottom
    ]
    if not any(ENUMERATED_ROW.fullmatch(w[3]) for w in row):
        return None
    end = min((x0 - 0.2 for x0, _, _, t in row if t.startswith("▷")), default=right)
    expression = " ".join(t for _, x, _, t in row if x < end)
    if "←" not in expression or re.search(r"\b(?:if|then|for|while|return)\b", expression, re.I):
        return None
    if any(
        token.lower() not in {"arg", "len", "log", "exp", "max", "min", "sum", "argmax", "argmin"}
        for token in re.findall(r"[A-Za-z]{3,}", expression)
    ):
        return None
    for a, b, y in bars:
        centres = [cy for _, x, cy, _ in row if a <= x <= b]
        if b <= end and centres and min(centres) < y - 0.5 and max(centres) > y + 0.5:
            return end
    return None


def _enumerations(blocks, words):
    """Find a sequence of right-aligned Roman labels on independent lines.

    An overlapping pair of detections can cut a single item at an
    inline formula. Use the printed block and marker end, not the
    variable-width left edge of its numeral.
    """
    endings = {
        w[5]: w[2] for w in words if len(w) == 8 and w[6] == w[7] == 0 and w[4].startswith("(")
    }
    if len(endings) < 3:
        return
    group = []
    previous = None
    for x, y, r, b, text, *meta in blocks:
        key = meta[0] if meta else None
        label = re.match(
            r"^\(((?=[ivx])x*(?:ix|iv|v?i{0,3}))\)\s+\w", text.strip(), re.I | re.ASCII
        )
        if key not in endings or not label or "\n" in text.strip():
            continue
        digits = [{"i": 1, "v": 5, "x": 10}[c] for c in label[1].lower()]
        number = sum(-a if a < b else a for a, b in pairwise([*digits, 0]))
        if previous:
            value, edge, end = previous
            if (
                number != value + 1
                or abs(endings[key] - edge) > 2
                or not 1 < y - end < 1.6 * (b - y)
            ):
                if len(group) >= 3:
                    yield from group
                group = []
        group.append([x - 0.5, y - 0.5, r + 0.5, b + 0.5])
        previous = number, endings[key], b
    if len(group) >= 3:
        yield from group


def split_structured_rows(result, source_page, source_blocks, words, rules, fills=()) -> None:
    # Enumerated steps and algorithms lose their row boundaries
    # when treated as prose. Reflow can overprint retained glyphs.
    # Formula wraps can also collapse into one placeholder.
    # Split such boxes into per-row bands; the block-text
    # prefilter keeps line geometry off pages without them.
    if source_page is not None and any(
        result.names.get(int(box.cls), "") == "plain text" for box in result.boxes
    ):
        marker_lines = sum(
            1
            for block in source_blocks
            for line in str(block[4]).splitlines()
            if ENUMERATED_ROW.match(line.strip()) or _is_pseudocode_instruction_line(line.strip())
        )
        # Candidate operator/operand wraps need both lines.
        math_lines = sum(
            1
            for block in source_blocks
            for line in str(block[4]).splitlines()
            if any(unicodedata.category(char) == "Sm" or "Ͱ" <= char <= "Ͽ" for char in line)
        )
        # A tall plain-text box may be a hanging-indent entry
        # region (bibliography) detected as one box; it needs
        # the same line geometry to split into entry bands.
        tall_plain_box = any(
            result.names.get(int(box.cls), "") == "plain text"
            and float(box.xyxy[3]) - float(box.xyxy[1]) >= 100.0
            for box in result.boxes
        )
        if (
            marker_lines >= 3
            or math_lines >= 2
            or tall_plain_box
            or len(fills) >= 2
            or any(word[4] == "•" for word in words)
        ):
            # Baseline = origin of the largest spans; line
            # bounding boxes overlap adjacent rows (formula
            # glyphs, ascenders), baselines do not.
            def line_baseline(line):
                largest = max(span["size"] for span in line["spans"])
                origins = [
                    float(span["origin"][1])
                    for span in line["spans"]
                    if span["size"] >= largest - 0.5
                ]
                return sorted(origins)[len(origins) // 2]

            label_edges = {
                (block_id, line_id): float(x1)
                for _, _, x1, _, text, *position in words
                if len(position) == 3
                for block_id, line_id, index in [position]
                if index == 0 and ENUMERATED_ROW.fullmatch(text)
            }
            source_lines = [
                (
                    float(line["bbox"][0]),
                    float(line["bbox"][1]),
                    float(line["bbox"][2]),
                    float(line["bbox"][3]),
                    "".join(span["text"] for span in line["spans"]),
                    line_baseline(line),
                    label_edges.get((block.get("number"), line_number)),
                )
                for block in source_page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]
                if block.get("type") == 0
                for line_number, line in enumerate(block["lines"])
                if line["spans"]
            ]
            split_boxes = []
            # Keep the complete assignment in the graphic layer with its rule.
            # Formula detection alone can absorb glyphs from neighbouring lines.
            graphic = next((k for k, v in result.names.items() if v == "figure"), None)
            for box in result.boxes:
                bands = None
                if result.names.get(int(box.cls), "") == "plain text":
                    bands = structured_row_bands(box.xyxy[:4], source_lines, fills)
                if not bands:
                    split_boxes.append(box)
                    continue
                for band in bands:
                    end = (
                        formula_region(band, words, rules)
                        if graphic is not None and marker_lines >= 3
                        else None
                    )
                    if end is not None:
                        fixed = copy(box)
                        fixed.cls = graphic
                        fixed.xyxy = [band[0], band[1], end, band[3]]
                        split_boxes.append(fixed)
                        if end == band[2]:
                            continue
                        band = end, band[1], band[2], band[3]
                    replacement = copy(box)
                    replacement.xyxy = list(band)
                    split_boxes.append(replacement)
            result.boxes = split_boxes
        for band in _enumerations(source_blocks, words):
            members = {
                result.names[int(box.cls)] for box in result.boxes if overlap_area(band, box.xyxy)
            }
            if members == {"plain text"}:
                replace_region(result, [("list_item", band)], words)


def _frames(result, words, rules):
    """Find the heading and body of a numbered algorithm."""
    for word, number in pairwise(words):
        x, y, _, z, title, *_ = word
        if title.casefold() != "algorithm" or not re.fullmatch(r"\d+[.:]?", number[4]):
            continue
        size = z - y
        if size <= 0 or abs(number[1] - y) > size / 2 or number[0] < word[2] - 1:
            continue
        for left, right, top in rules:
            if abs(left - x) > size / 2 or not 0 < (y + z) / 2 - top < size:
                continue
            if right < number[2]:
                continue
            edges = sorted(
                {h for a, b, h in rules if abs(a - left) < 1 and abs(b - right) < 1 and h > z}
            )
            if len(edges) >= 2 and edges[0] - top < 3 * size:
                yield left, top, right, edges[0], edges[1]
                break
        else:
            # On scanned rules the caption and the numbered table below
            # it are the remaining evidence for the algorithm boundaries.
            for box in result.boxes:
                if result.names[int(box.cls)] != "table":
                    continue
                a, divider, b, bottom = box.xyxy
                if (
                    abs(a - x) <= size / 2
                    and b >= number[2]
                    and z - size / 3 <= divider < z + 2 * size
                    and _gutter(x, divider, bottom, size, words)
                ):
                    yield min(a, x), y, b, divider, bottom
                    break


def _gutter(left, top, bottom, size, words):
    numbers = [
        ((y + z) / 2, x, r, int(t.rstrip(":.")))
        for x, y, r, z, t, *_ in words
        if left - 2 * size < x < left + 1.5 * size
        and top < (y + z) / 2 < bottom
        and re.fullmatch(r"\d{1,3}[:.]?", t)
    ]
    if not numbers:
        return []
    # A new digit can extend either edge of the printed number column.
    best = []
    for side in (1, 2):
        edge = min(row[side] for row in numbers)
        labels = sorted(row for row in numbers if row[side] - edge < size / 4)
        if len(labels) > max(1, len(best)) and all(b[-1] == a[-1] + 1 for a, b in pairwise(labels)):
            best = labels
    return best


def _fixed_width(lines):
    """Some embedded typewriter subsets omit the fixed-pitch flag."""
    widths = {}
    for line in lines:
        for ch, span in line:
            if ch["c"].isalpha() and span["size"] > 0:
                a, _, b, _ = ch["bbox"]
                widths.setdefault(span["font"], {})[ch["c"]] = round((b - a) / span["size"], 2)
    return {
        font for font, table in widths.items() if len(table) >= 6 and len(set(table.values())) == 1
    }


def _instruction_runs(lines, size, fixed, comments):
    # Only prose baselines form editable rows. Math and assignment
    # lines remain in the grid. Preserve fixed-width identifiers within
    # instructions with the same mechanism used for inline formulae.
    prose = []
    code = []
    for line in lines:
        # A math font can split an identifier at the underscore. Recover
        # the complete name while the original word boundaries are visible.
        text = "".join(c["c"] for c, _ in line)
        for name in re.finditer(r"\b[A-Za-z]\w*_[A-Za-z0-9]\w*\b", text):
            a, y = line[name.start()][0]["origin"]
            code.append([a, y - size * 0.6, line[name.end() - 1][0]["bbox"][2], y])
        # Function names in an assignment can use the same roman face as
        # instruction prose. Keep them with their arguments in the formula.
        for op in re.finditer(r"(?<=[=+−×⋅,(])\s*([A-Za-z]{2,})(?=\()", text):
            a, y = line[op.start(1)][0]["origin"]
            code.append([a, y - size * 0.6, line[op.end(1) - 1][0]["bbox"][2], y])
        for (font, em), run in groupby(line, key=lambda item: (item[1]["font"], item[1]["size"])):
            if em < size * 0.8:
                continue
            run = list(run)
            glyphs = [c for c, _ in run if c["c"].strip()]
            if not glyphs:
                continue
            a, y = glyphs[0]["origin"]
            t = "".join(ch["c"] for ch, _ in run)
            if (
                font in fixed
                and not re.search(r"[a-z]\s+[A-Za-z]", t)
                and not any(u <= a + 1 and abs(b - y) < 0.6 * size for u, b in comments)
            ):
                code.append([a, y - size * 0.6, glyphs[-1]["bbox"][2], y])
            elif re.search("[A-Za-z][a-z]", t):
                prose.append((y, a))
    return prose, code


def _instruction_starts(prose, body, comments, left, right, size):
    """Join justified wraps at the same indent until a new instruction starts."""
    previous = None
    baseline = None
    for y, first_word in sorted(prose):
        h = y - 0.3 * size
        if baseline is not None and h - baseline < 0.4 * size:
            continue
        baseline = h
        line = sorted((x, r, t) for x, b, r, t in body if abs(b - h) < size / 2)
        if not line:
            continue
        indent = line[0][0]
        text = " ".join(t for _, _, t in line)
        wrapped = (
            previous is not None
            and h - previous[0] < 1.6 * size
            and abs(indent - previous[1]) < size / 2
            and not _is_pseudocode_instruction_line(text)
            and (not text[0].isupper() or indent + 1 < first_word)
        )
        if not wrapped:
            yield h, left
        # Only a justified, open line can carry over to the next row.
        previous = None
        if (
            abs(right - line[-1][1]) < size / 2
            and not text.endswith((".", "!", "?", ";"))
            and not any(abs(b - h) < size / 2 for _, b in comments)
        ):
            previous = (h, indent)


def _fixed_step_text(lines, size, start, end):
    """Separate instruction text from an assignment whose ink spans several rows."""
    from babeldoc.format.pdf.document_il.utils.formular_helper import is_formulas_font

    for line in lines:
        if not line or not any(start <= g["origin"][1] < end for g, s in line):
            continue
        text = "".join(
            c["c"]
            if span["size"] >= 0.8 * size and not is_formulas_font(span["font"], None)
            else "\0"
            for c, span in line
        )
        if len(text) != len(line):
            continue
        for run in re.finditer(r"(?<![\w-])[^\W\d_]{2,}(?:\s+[^\W\d_]{2,})*:?(?![\w(\[-])", text):
            # A lone lower-case word within a display may be a named operator.
            if len(run[0].split()) == 1 and not run[0].istitle():
                continue
            glyphs = line[run.start() : run.end()]
            x, baseline = glyphs[0][0]["origin"]
            right = glyphs[-1][0]["bbox"][2]
            if (
                start <= baseline < end
                and right - x > 0.6 * size
                and all(
                    abs(g["origin"][1] - baseline) < 0.15 * size
                    for g, _ in glyphs
                    if not g["c"].isspace()
                )
            ):
                yield "list_item", [x + 1, baseline - 0.58 * size, right - 1, baseline]


def _step_regions(frame, lines, words, fixed, rules, stacked=(), drawings=()):
    left, top, right, divider, bottom = frame
    rows = [
        [
            (ch, s)
            for ch, s in line
            if left - 1 < ch["origin"][0] < right and divider < ch["origin"][1] < bottom
        ]
        for line in lines
    ]
    # PDF word heights include font ascenders and descenders. Obtain
    # the body em from its letters, independent of the heading font.
    sizes = [
        s["size"]
        for row in rows
        for ch, s in row
        if ch["c"].isascii() and ch["c"].isalpha() and s["size"] > 0
    ]
    if not sizes:
        return
    size = median(sizes)
    labels = _gutter(left, divider, bottom, size, words)
    body = [
        (x, (y + z) / 2, r, t)
        for x, y, r, z, t, *_ in words
        if left <= (x + r) / 2 <= right and divider < (y + z) / 2 < bottom
    ]
    # Control flow often spans several fonts and words (condition,
    # variable, operator, terminator). Test the printed line as a unit.
    if not labels and not any(
        _is_pseudocode_instruction_line("".join(ch["c"] for ch, _ in row)) for row in rows if row
    ):
        return
    gutter = min([left] + [a for _, a, _, _ in labels])
    comments = [(x, y) for x, y, _, t in body if t.startswith(("⊲", "▷", "//"))]
    prose, code = _instruction_runs(rows, size, fixed, comments)
    if not prose:
        return
    yield GRID_LAYOUT, [gutter, top, right, bottom]
    yield "list_item", [left, top, right, divider - 1]

    # A numbered marker delimits a whole step, including wrapped inputs.
    edge = max((r for _, _, r, _ in labels), default=left)
    if labels:
        # A full-width instruction may sit outside the numbering.
        # Use its label typography so a wrapped argument stays attached.
        leads = [
            ch["origin"]
            for row in rows
            for ch, font in row
            if ch["origin"][0] < edge
            and ch["c"].isalpha()
            and font["flags"] & pymupdf.TEXT_FONT_BOLD
        ]
        marks = [
            (h, left)
            for x, h, _, t in body
            if abs(x - left) < size / 2
            and (
                _is_pseudocode_instruction_line(t)
                or any(abs(x - u) < 1 and abs(h - y) < size / 2 for u, y in leads)
            )
        ]
        marks.extend((h, max(left, edge + size * 0.22)) for h, _, _, _ in labels)
        marks.sort()
    else:
        marks = list(_instruction_starts(prose, body, comments, left, right, size))

    # An inner vertical separator divides mathematical panels. A text
    # line on one side must never consume an equation on the other.
    panels = [
        (y, b)
        for op, (x, y, r, b) in drawings
        if op == "stroke-path"
        and r - x <= 1
        and b - y > 4 * size
        and divider <= y < b <= bottom
        and left + 0.2 * (right - left) < x < right - 0.2 * (right - left)
        and any(y < f.y0 < f.y1 < b and left < f.x0 < f.x1 < right for f in stacked)
    ]
    # A TeX accent can have an em box descending into the next step.
    # Its base's printed baseline, not that box, identifies the owner.
    accents = [(mark, base) for line in rows for (mark, _), (base, _) in accent_pairs(line)]
    for i, (h, x) in enumerate(marks):
        limit = marks[i + 1][0] if i + 1 < len(marks) else bottom + size
        hits = [(y, u) for y, u in prose if h - 0.15 * size < y < limit - 0.15 * size]
        if (
            not labels
            and not comments
            and (
                any(y <= h <= b for y, b in panels)
                or any(
                    left < f.x0 < f.x1 < right and f.y0 < h < f.y1 and f.height > size
                    for f in stacked
                )
            )
        ):
            yield from _fixed_step_text(rows, size, h - 0.15 * size, limit - 0.15 * size)
            continue
        # The engine expands detector boxes and accepts any intersecting
        # glyph. Use a strip across the baseline, with room for deep
        # scripts where the source itself leaves vertical space.
        first = min((y for y, _ in hits), default=h + 0.35 * size)
        y0 = first - 0.72 * size
        y1 = max((y for y, _ in hits), default=h + 0.35 * size) + 0.05 * size
        if labels or i + 1 == len(marks):
            y1 = max(y1, limit - 0.90 * size if i + 1 < len(marks) else bottom - 1)
        stop = min((u for u, b in comments if y0 < b < y1), default=right)
        if stop < right:
            start = (
                min((u for u, b, _, t in body if u > stop and y0 < b < y1), default=stop)
                if any(u == stop and t == "//" for u, b, _, t in body)
                else stop - 0.2
            )
            yield "list_item", [start, y0, right, y1]
        # An English identifier inside an assignment is not an instruction.
        start = min((u for u, b, _, _ in body if x - 1 <= u < stop and y0 < b < y1), default=stop)
        instruction = any(u < stop and u <= start + 1 for _, u in hits)
        if not instruction and hits and labels:
            # An assignment can define its right hand side in prose.
            instruction = is_sentence_shaped_row(
                " ".join(t for u, y, _, t in body if x - 1 <= u < stop and y0 < y < y1)
            )
        if start >= stop or not instruction and not labels:
            continue
        # Include numerator scripts when a fraction crosses the instruction.
        # On an ordinary line this extra height would steal subscripts from
        # an assignment immediately above.
        if not labels and any(
            start <= a < b <= stop and first - size / 2 <= rule < first for a, b, rule in rules
        ):
            y0 = first - size
        # Keep an overprint inside the same band as its base letter.
        for mark, base in accents:
            a, baseline = base["origin"]
            if start <= a < stop and y0 < baseline <= y1:
                y0 = min(y0, mark["bbox"][1], base["bbox"][1], baseline - size)
        rect = [x if labels else start, y0, stop - 1, y1]
        yield "list_item", rect
        if not instruction:
            # Give a tall assignment a line of its own so superscripts
            # cannot join the preceding sentence. Keep it as one formula.
            yield "formula", rect
        else:
            for token in code:
                if x <= token[0] < stop and y0 < token[3] - 0.3 * size < y1:
                    yield "formula", token


_FIELD = re.compile(r"\[[a-z][\w -]*\]|\{[a-z][\w -]*\}", re.IGNORECASE)


def _template(rows):
    """A substitution field must recur on different fixed-width lines."""
    seen = set()
    for line in rows:
        fields = set(_FIELD.findall(line.casefold()))
        if seen.intersection(fields):
            return True
        seen.update(fields)
    return False


# A fixed-pitch listing can use typed declarations, indexed assignments
# and qualified calls. These are evidence inside a listing only, not a
# language grammar for deciding which prose a model can skip.
_STATEMENT = re.compile(r"^\s*[A-Za-z_$](?=[^;\n]*;)[^;\n]*(?:=|::|\()")


_CALL = re.compile(r"[A-Za-z_$][\w$.:]*(?:\.|::|_)[A-Za-z]\w*\([^()\n]*\);?")
_IDENTIFIER = re.compile(r"(?<![\w./@])_*[A-Za-z][a-zA-Z0-9]*(?:(?:_+|::)[A-Za-z0-9]+)+(?![\w/@])")


def _listing_box(rows):
    ink = pymupdf.Rect()
    for row in rows:
        for ch, span in row:
            if ch["c"].strip():
                bounds = pymupdf.Rect(ch["bbox"])
                # TeX can paint the underscore in a separate em square
                # descending an entire line. The baseline owns that ink.
                bounds.y1 = min(bounds.y1, ch["origin"][1] + 0.35 * span["size"])
                ink |= bounds
                # Layout ownership uses the full em above a baseline.
                # A box around only the ink leaves tall glyphs in the
                # preceding paragraph after the engine pads it.
                ink.y0 = min(ink.y0, floor(ch["origin"][1] - span["size"]))
    return list(ink)


def _listings(lines, fixed):
    """A run of fixed-pitch source lines with executable statements or template fields.

    A layout detector may break a listing into several ordinary paragraphs.
    Use the printed run including indentation and comments as a single unit.
    """

    def typewriter(line):
        return all(
            s["flags"] & pymupdf.TEXT_FONT_MONOSPACED or s["font"] in fixed
            for c, s in line
            if c["c"].strip()
        )

    def standalone(row, text):
        # An identifier on its own baseline can have no descenders
        # except the underscores. A scanline gap can put them on a
        # separate line in the engine, even inside one formula box.
        # Leave the printed unit in place, including prose-font quotes.
        name = text.strip(" \t‘’“”'\"(),.;:")
        if "_" not in name or not _IDENTIFIER.fullmatch(name):
            return False
        start = text.index(name)
        if not typewriter(row[start : start + len(name)]):
            return False
        # PDF extraction can also split a *single* printed line at
        # font changes. Do not cut adjacent prose into two paragraphs.
        x, _, r, _ = _listing_box([row])
        baseline = row[start][0]["origin"][1]
        size = row[start][1]["size"]
        return not any(
            other is not row
            and other
            and abs(other[0][0]["origin"][1] - baseline) < 0.35 * size
            and other[0][0]["bbox"][0] < r + 2 * size
            and other[-1][0]["bbox"][2] > x - 2 * size
            for other in lines
        )

    for mono, group in groupby(lines, typewriter):
        rows = list(group)
        text = ["".join(c["c"] for c, _ in row) for row in rows]
        # A standalone method signature may be the only fixed-pitch cell
        # on a row. Preserve the call but never the adjacent description.
        if not mono or (
            not _template(text)
            and sum(bool(_STATEMENT.match(t)) or is_code_fragment(t) for t in text) < 2
        ):
            for row, t in zip(rows, text, strict=True):
                if (mono and _CALL.fullmatch(t.strip())) or standalone(row, t):
                    yield _listing_box([row]), (t,)
            continue
        ink = pymupdf.Rect(_listing_box(rows))
        # A page can emit the columns out of order. Never absorb
        # intervening paragraphs into the listing's bounding box.
        if not ink.is_empty and not any(
            not typewriter(line) and any(ch["origin"] in ink for ch, _ in line if ch["c"].strip())
            for line in lines
        ):
            yield list(ink), tuple(text)


def _field_panels(blocks, page):
    """An inset specimen can declare its own labelled substitution slots.

    Require multiple distinct labelled fields, each on a line of its own
    within one text block. A shared tint or one inline variable cannot
    reserve the surrounding paragraph.
    """
    frames = None
    for block in blocks:
        x, y, r, b, text, *_ = block
        if ":" not in text or text.count("<") + text.count("{") < 2:
            continue
        rows = tuple(line for line in text.splitlines() if line.strip())
        pairs = set()
        for row in rows:
            label, sep, field = row.strip().partition(":")
            if (
                sep
                and 0 < len(label.split()) <= 5
                and label[0].isalpha()
                and TEMPLATE_FIELD_PATTERN.fullmatch(field.strip())
                and len(field.strip()) > 3
                and not field.strip().startswith("</")
            ):
                pairs.add((label.casefold(), field.strip()))
        if len({key for key, _ in pairs}) < 2 or len({value for _, value in pairs}) < 2:
            continue
        if frames is None:
            frames = [rect for (rect, _), _ in background_rects(page.get_drawings())]
        for frame in frames:
            left, top, right, bottom = frame
            if not (
                left < x < r < right
                and top < y < b < bottom
                and (r - x) * (b - y) > 0.6 * (right - left) * (bottom - top)
            ):
                continue
            if not any(other is not block and overlap_area(frame, other[:4]) for other in blocks):
                yield list(frame), rows
                break


def documented_templates(blocks, rules, page=None):
    """A specimen must declare fields internally or share them with its caption.

    An experimental prompt can be in the paper's ordinary proportional
    font. Translating its input/output examples can erase the very errors
    being measured. Keep the whole specimen and translate the caption.
    """

    if hasattr(page, "get_drawings"):
        yield from _field_panels(blocks, page)

    def fields(text):
        return {s for s in TEMPLATE_FIELD_PATTERN.findall(text) if s.startswith("{") and len(s) > 3}

    for x, y, r, b, caption, *_ in blocks:
        if not CAPTION_PREFIX.match(caption.strip()) or "{" not in caption:
            continue
        declared = fields(caption)
        if len(declared) < 2 or not any("_" in s for s in declared):
            continue
        height = (b - y) / max(1, len(caption.strip().splitlines()))
        if height <= 0:
            continue
        edges = [
            (a, z, h)
            for a, z, h in rules
            if 0 < y - h < 2 * height and min(z, r) - max(x, a) > 0.6 * (r - x)
        ]
        if not edges:
            continue
        left, right, bottom = max(edges, key=lambda q: q[2])
        tops = sorted(
            (h for a, z, h in rules if abs(a - left) < 1 and abs(z - right) < 1 and h < bottom),
            reverse=True,
        )
        if not tops:
            continue
        top = tops[0]
        if len(tops) > 1 and top - tops[1] < 2 * height:
            top = tops[1]
        items = [
            text
            for a, t, z, h, text, *_ in blocks
            if left <= (a + z) / 2 <= right and top < (t + h) / 2 < bottom
        ]
        if fields("\n".join(items)) == declared:
            yield (
                [left, top, right, bottom],
                tuple(line for t in items for line in t.splitlines() if line.strip()),
            )


def listing_rows(page, text):
    """Keep source programs and templates intact, including repeated fields."""
    if not _template(text.splitlines()) and not any(c in text for c in ";=(){}:_"):
        return []
    lines = list(glyph_lines(page, ink=True))
    return [rows for _, rows in _listings(lines, _fixed_width(lines))]


def _underscore(char, strokes):
    if char["c"] != " " or not char.get("synthetic"):
        return None
    for x, r, y in strokes:
        if (
            abs(char["origin"][1] - y) < 0.5
            and abs(char["bbox"][0] - x) < 1
            and abs(char["bbox"][2] - r) < 1
        ):
            return (x, r, y)
    return None


def printed_parameters(page):
    """Read an isolated italic identifier whose underscores are drawn paths.

    The written-out spelling is useful both for copy and for search.
    Keep the original stroke positions for the final painting check.
    """
    candidates = [
        (x, r, (y + b) / 2)
        for op, (x, y, r, b) in page.get_bboxlog()
        if op == "stroke-path" and b - y <= 1 and 1.5 < r - x < 8
    ]
    if not candidates:
        return
    for line in glyph_lines(page, ink=True):
        for (_, flags), run in groupby(line, key=lambda t: (t[1]["font"], t[1]["flags"])):
            if not flags & pymupdf.TEXT_FONT_ITALIC:
                continue
            chars = []
            marks = []
            for c, _ in run:
                if stroke := _underscore(c, candidates):
                    marks.append(stroke)
                    chars.append("_")
                else:
                    chars.append(c["c"])
            name = "".join(chars).strip()
            if marks and name.count("_") == len(marks) and _IDENTIFIER.fullmatch(name):
                yield name, marks


def _commands(lines, fixed, short_rules=()):
    """Preserve the tokens of an inline command, even across a printed line break."""
    for line in lines:
        # Outside a separately styled parameter keep the original
        # glyphs and the intervening stroke as one unit.
        text = "".join(
            "_"
            if not f["flags"] & (pymupdf.TEXT_FONT_ITALIC | pymupdf.TEXT_FONT_MONOSPACED)
            and f["font"] not in fixed
            and _underscore(ch, short_rules)
            else ch["c"]
            for ch, f in line
        )
        # One identifier can span several fonts. A detached underscore
        # must not become a separate variable in an otherwise ordinary sentence.
        if "://" not in text and ("_" in text or "::" in text):
            for match in _IDENTIFIER.finditer(text):
                glyphs = line[match.start() : match.end()]
                first, face = glyphs[0]
                x, y = first["origin"]
                if all(abs(c["origin"][1] - y) < 0.2 * face["size"] for c, _ in glyphs):
                    yield [x, y - face["size"] * 0.6, glyphs[-1][0]["bbox"][2], y]
        for font, group in groupby(line, key=lambda pair: pair[1]["font"]):
            run = list(group)
            if font not in fixed and not run[0][1]["flags"] & pymupdf.TEXT_FONT_MONOSPACED:
                continue
            s = "".join(ch["c"] for ch, _ in run)
            # TeX can draw an underscore between two fragments of a fixed-width
            # identifier. The extractor supplies a synthetic space in its place.
            # Require the actual stroke at this baseline before treating it as code.
            underscored = any(_underscore(c, short_rules) for c, _ in run)
            if not (
                " " in s.strip()
                and "://" not in s
                and (
                    underscored
                    or is_code_fragment(s)
                    or re.search(r"\w\.\w|(?<!\S)[-–]{1,2}[a-zA-Z]", s)
                )
            ):
                continue
            first, span = run[len(s) - len(s.lstrip())]
            end = run[-1][0]
            a, y = first["origin"]
            yield [a, y - span["size"] * 0.6, end["bbox"][2], y]


def assign_steps(result, words, rules, lines, short_rules=(), *, stacked=(), drawings=()):
    """Recover programs and pseudocode even across detector boundaries."""
    if not result.boxes:
        return
    fixed = _fixed_width(lines)
    frames = list(_frames(result, words, rules))
    for rect, _ in _listings(lines, fixed):
        if any(
            overlap_area(rect, (left, top, right, bottom)) for left, top, right, _, bottom in frames
        ):
            continue
        if any(
            result.names[int(region.cls)] == GRID_LAYOUT
            and pymupdf.Rect(rect) in pymupdf.Rect(list(region.xyxy))
            for region in result.boxes
        ):
            continue
        replace_region(result, [(GRID_LAYOUT, rect)], words)
    for frame in frames:
        layers = list(_step_regions(frame, lines, words, fixed, rules, stacked, drawings))
        if layers:
            replace_region(result, layers, words)
    prose = [
        b.xyxy for b in result.boxes if result.names[int(b.cls)] in {"plain text", "table_cell"}
    ]
    for rect in _commands(lines, fixed, short_rules):
        if any(overlap_area(rect, b) for b in prose):
            token = copy(result.boxes[0])
            token.cls = layout_class(result, "formula")
            token.xyxy = rect
            result.boxes.append(token)


def split_contents(result, words):
    """Translate each title independently, keeping labels, leaders and numbers in place."""
    if not result.boxes:
        return
    rows = list(contents_rows(words))
    if not rows:
        return
    left = min(label[0] for label, _, _ in rows)
    right = max(page[2] for _, _, page in rows)
    bounds = [left, rows[0][2][1], right, rows[-1][2][3]]
    # Do not mask intervening prose if some source lines failed to parse.
    known = {label[5] for label, _, _ in rows}
    if any(
        left < (w[0] + w[2]) / 2 < right
        and bounds[1] < (w[1] + w[3]) / 2 < bounds[3]
        and w[5] not in known
        for w in words
    ):
        return
    layers = [(GRID_LAYOUT, bounds)]
    for _, title, page in rows:
        layers.append(("title", [title[0][0], page[1], title[-1][2], page[3]]))
    replace_region(result, layers, words)


def reserve_inline_images(result, words, images):
    """Keep reflow out of a raster expression embedded between words."""
    for image in images:
        a, y, r, b = image
        if r - a < b - y or b <= y:
            continue
        for region in result.boxes:
            if result.names[int(region.cls)] != "plain text":
                continue
            left, top, right, bottom = region.xyxy
            if not (left < a < r < right and top < y < b < bottom):
                continue
            line = [
                w for w in words if left < (w[0] + w[2]) / 2 < right and y < (w[1] + w[3]) / 2 < b
            ]
            if not line or not any(w[2] <= a for w in line) or not any(w[0] >= r for w in line):
                continue
            height = median(w[3] - w[1] for w in line)
            if not 0.5 * height <= b - y <= 1.5 * height:
                continue
            if any(a < (w[0] + w[2]) / 2 < r and any(c.isalnum() for c in w[4]) for w in line):
                continue
            replace_region(result, [("figure", image)], words)
            break


def replace_region(result, layers, words):
    template = result.boxes[0]
    x, y, r, b = layers[0][1]
    # Preserve material outside this source region. A residual strip
    # without any words can still steal the tops of its neighbours.
    pieces = []
    for region in result.boxes:
        if not overlap_area(region.xyxy, layers[0][1]) or (
            result.names[int(region.cls)] == "isolate_formula"
            and pymupdf.Rect(list(region.xyxy)) in pymupdf.Rect(layers[0][1])
        ):
            pieces.append(region)
            continue
        for rect in subtract_box(region.xyxy, [x - 1, y - 1, r + 1, b + 1]):
            if min(rect[2] - rect[0], rect[3] - rect[1]) > 1 and any(
                rect[0] < (x0 + x1) / 2 < rect[2] and rect[1] < (y0 + y1) / 2 < rect[3]
                for x0, y0, x1, y1, *_ in words
            ):
                part = copy(region)
                part.xyxy = list(rect)
                pieces.append(part)
    for label, rect in layers:
        part = copy(template)
        part.cls = layout_class(result, label)
        part.xyxy = rect
        pieces.append(part)
    result.boxes = pieces
