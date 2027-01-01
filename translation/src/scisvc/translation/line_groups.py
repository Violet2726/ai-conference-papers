"""Preserve the line structure of algorithms, lists and mathematical statements."""

from __future__ import annotations

import re
import unicodedata
from itertools import pairwise

from scisvc.classification.annotations import (
    _is_pseudocode_block,
    _is_pseudocode_instruction_line,
)
from scisvc.text_shape import ENUMERATED_ROW
from scisvc.translation.line_edges import margin_bullet


def _math_letter(c: str) -> bool:
    return c.isalpha() and unicodedata.name(c, "").startswith(("MATHEMATICAL ", "GREEK "))


def _drawn_bullets(rows, fills, left, top, bottom):
    """A repeated mark in the gutter stays put when its paragraph reflows."""
    if len(fills) < 2:
        return []
    gutter = [
        (x, y, r, b)
        for x, y, r, b in fills
        if left - 24 <= x < r <= left + 2 and top < (y + b) / 2 < bottom
    ]
    # A dense plot at the margin cannot identify a single mark per line.
    if not 2 <= len(gutter) <= len(rows):
        return []
    starts = []
    shape = None
    for i, row in enumerate(rows):
        height = row["bottom"] - row["top"]
        if abs(row["left"] - left) > 3 or not re.search(r"[A-Za-z]{3}", row["text"]):
            continue
        for x, y, r, b in gutter:
            center = (y + b) / 2
            if not (
                row["top"] + 0.25 * height <= center <= row["top"] + 0.75 * height
                and 0.16 * height <= b - y <= 0.7 * height
                and 0.15 * height <= row["left"] - r <= 1.5 * height
            ):
                continue
            mark = x, r, b - y, row["left"]
            if shape is None:
                shape = mark
            elif starts[-1] == i or any(abs(a - b) > 1 for a, b in zip(shape, mark, strict=True)):
                return []
            starts.append(i)
    return starts


def structured_row_bands(bounds, lines, fills=()):
    """Split a line-structured text box into per-row bands.

    Enumerated rows (pseudocode steps, numbered items) and
    unnumbered algorithm bodies reach the detector as one
    plain-text box; BabelDOC then builds a single prose
    paragraph, reflows the translation across the whole box, and
    glyphs that stayed outside the paragraph keep their source
    geometry, so the two geometries overprint -- and a glued
    algorithm body can only be retained whole, annotations and
    instructions included. The row structure is recoverable from
    source line geometry. Bands tile the original box exactly --
    each row keeps its own height and no new area is claimed --
    so BabelDOC builds one paragraph per row in place, and
    classification then decides each row on its own content:
    instructions and annotations translate, expressions stay.

    Enumerated rows: at least three visual
    rows whose left edges align and whose leading markers form a
    consecutive sequence; continuation rows stay with the item
    above them. Hanging-indent entries: entry rows at the left
    margin, continuation rows indented by a consistent step, and
    a larger baseline gap between entries than within one (a
    bibliography region detected as a single box). An algorithm
    body: the same pseudocode anchors
    classification uses (Require/Input/Output labels, control
    lines) across at least four visual rows whose right edges
    are ragged like typeset code, not justified like prose. A
    formula wrapping across lines has its own glyph-level boundary
    pass. Ordinary statements, including italic theorems, must
    remain contiguous so conditions translate in context.
    """
    x0, y0, x1, y1 = (float(value) for value in bounds)
    inside = [
        line
        for line in lines
        if x0 <= (line[0] + line[2]) / 2 <= x1
        and y0 <= (line[1] + line[3]) / 2 <= y1
        and line[4].strip()
    ]
    if len(inside) < 2:
        return None

    # Group source lines into visual rows by baseline: a step
    # number and its formula sit on separate extraction lines at
    # the same baseline, while adjacent rows' bounding boxes
    # overlap (tall formula glyphs) and must not merge.
    def baseline(line):
        return float(line[5]) if len(line) > 5 else (line[1] + line[3]) / 2

    rows: list[dict] = []
    for line in sorted(inside, key=lambda item: (baseline(item), item[0])):
        placed = False
        for row in rows:
            if abs(row["baseline"] - baseline(line)) <= 3.0:
                row["lines"].append(line)
                row["top"] = min(row["top"], line[1])
                row["bottom"] = max(row["bottom"], line[3])
                placed = True
                break
        if not placed:
            rows.append(
                {
                    "lines": [line],
                    "top": line[1],
                    "bottom": line[3],
                    "baseline": baseline(line),
                }
            )
    rows.sort(key=lambda row: row["baseline"])
    markers = []
    for index, row in enumerate(rows):
        ordered = sorted(row["lines"], key=lambda item: item[0])
        row["text"] = " ".join(item[4].strip() for item in ordered)
        match = ENUMERATED_ROW.match(row["text"])
        row["left"] = min(item[0] for item in ordered)
        row["right"] = max(item[2] for item in ordered)
        row["marker"] = int(match.group(1)) if match else None
        if match:
            markers.append(index)
            row["label_end"] = ordered[0][6] if len(ordered[0]) > 6 else None

    def bands_for(groups):
        # Boundaries sit a quarter of the baseline pitch below the
        # upper row's baseline, not midway. A glyph's ink is
        # asymmetric around its baseline: ascenders, hats, and
        # fraction numerators reach most of the pitch above it,
        # while descenders and subscripts stay within a quarter
        # pitch below. The paragraph builder anchors each glyph
        # near its ink, so a midway boundary systematically
        # steals the next row's hat/accent glyphs into the row
        # above (Adam's algorithm: the m-hat landed as a trailing
        # placeholder on the v row, defeated annotation
        # isolation, and the re-typeset row overprinted the
        # retained glyphs and the row below). A quarter-pitch
        # boundary keeps every glyph's anchor in its own band.
        def boundary(upper_baseline, lower_baseline):
            return upper_baseline + 0.25 * (lower_baseline - upper_baseline)

        bands = []
        for position, group in enumerate(groups):
            top = (
                y0
                if position == 0
                else boundary(groups[position - 1][-1]["baseline"], group[0]["baseline"])
            )
            bottom = (
                y1
                if position + 1 == len(groups)
                else boundary(group[-1]["baseline"], groups[position + 1][0]["baseline"])
            )
            if bottom - top < 4.0:
                return None
            bands.append((x0, top, x1, bottom))
        return bands

    # A separate paragraph per leading bullet keeps wrapped lines
    # with their own item. A bullet inside an equation is not a margin.
    bullets = [i for i, row in enumerate(rows) if margin_bullet(row["text"], row["left"], x0)]
    if not bullets and not markers:
        bullets = _drawn_bullets(rows, fills, x0, y0, y1)
    if len(bullets) >= 2:
        edges = sorted({0, *bullets, len(rows)})
        return bands_for([rows[a:b] for a, b in pairwise(edges)])

    if len(markers) >= 3:
        numbers = [rows[index]["marker"] for index in markers]
        lefts = [rows[index]["left"] for index in markers]
        # Multi-digit labels add columns on the left of a right-aligned gutter.
        # Compare actual punctuation positions, independent of the instruction length.
        ends = [rows[i]["label_end"] for i in markers]
        aligned = max(lefts) - min(lefts) <= 3 or (None not in ends and max(ends) - min(ends) <= 3)
        if aligned and all(b == a + 1 for a, b in pairwise(numbers)):
            # A numerator or superscript can precede the baseline of its
            # numbered instruction. Assign overlapping lines to the closest
            # marker before choosing the physical cut between adjacent steps.
            # Leading prose gets its own paragraph. A raised numerator above
            # the first label belongs to the formula, even after an introduction.
            first = markers[0]
            while first > 0:
                lead = rows[first - 1]
                if lead["bottom"] <= rows[markers[0]]["top"] or re.search(
                    r"[A-Za-z]{3,}", lead["text"]
                ):
                    break
                first -= 1
            starts = [0, first] if first else [0]
            for prev, current in pairwise(markers):
                row = rows[current]
                mid = (rows[prev]["baseline"] + row["baseline"]) / 2
                first = current
                while first > prev + 1:
                    lead = rows[first - 1]
                    if lead["baseline"] <= mid or lead["bottom"] <= row["top"]:
                        break
                    first -= 1
                starts.append(first)
            groups = [
                rows[index : starts[position + 1] if position + 1 < len(starts) else len(rows)]
                for position, index in enumerate(starts)
            ]
            return bands_for(groups)
    # Hanging-indent entries (a bibliography region the detector
    # returned as one box): entry first rows sit at the box's left
    # margin, continuation rows indent by a consistent step, and
    # entries are separated by a larger baseline gap than the
    # within-entry line step. As one paragraph the entries merge
    # (spacing between them collapses) and glyphs inside the
    # merged paragraph deform -- an arXiv identifier dot became a
    # space in the retained text. One band per entry keeps each
    # entry's paragraph, and its identifiers, intact. Body prose
    # cannot mimic this: a first-line indent puts the first row
    # deeper than the rest, the opposite pattern, and ordinary
    # paragraphs have no recurring entry margin.
    if len(rows) >= 7:
        margin = min(row["left"] for row in rows)
        entry_rows = [index for index, row in enumerate(rows) if row["left"] <= margin + 2.0]
        continuation_rows = [
            index for index, row in enumerate(rows) if margin + 5.0 <= row["left"] <= margin + 20.0
        ]
        steps = sorted(
            rows[index + 1]["baseline"] - rows[index]["baseline"]
            for index in range(len(rows) - 1)
            if rows[index + 1]["baseline"] > rows[index]["baseline"]
        )
        line_step = steps[len(steps) // 2] if steps else 0.0
        if (
            margin <= x0 + 6.0
            and len(entry_rows) >= 4
            and len(continuation_rows) >= 3
            and entry_rows[0] == 0
            and len(entry_rows) + len(continuation_rows) >= 0.9 * len(rows)
            and line_step > 0
            and all(
                rows[index]["baseline"] - rows[index - 1]["baseline"] > 1.3 * line_step
                for index in entry_rows[1:]
            )
        ):
            groups = [
                rows[
                    index : entry_rows[position + 1]
                    if position + 1 < len(entry_rows)
                    else len(rows)
                ]
                for position, index in enumerate(entry_rows)
            ]
            return bands_for(groups)
    # Subscripts can erase the vertical gap at a wrapped equation.
    # The engine then puts symbols from both lines in one page-wide
    # placeholder. Separate only the operator from its next operand;
    # leave the prose on either side free to reflow as paragraphs.
    groups = [[rows[0]]]
    for above, below in pairwise(rows):
        expression = above["text"]
        first = below["text"][0]
        if (
            above["bottom"] >= below["top"]
            and unicodedata.category(expression[-1]) == "Sm"
            and any(_math_letter(c) for c in expression[:-1])
            and (first.isdecimal() or _math_letter(first))
        ):
            groups.append([])
        groups[-1].append(below)
    if len(groups) > 1:
        return bands_for(groups)
    if len(rows) < 4:
        return None
    joined = "\n".join(row["text"] for row in rows)
    instructions = sum(_is_pseudocode_instruction_line(row["text"]) for row in rows)
    ragged = sum(row["right"] < x0 + 0.92 * (x1 - x0) for row in rows)
    if instructions < 2 or not _is_pseudocode_block(joined) or ragged * 5 < len(rows) * 2:
        return None
    return bands_for([[row] for row in rows])
