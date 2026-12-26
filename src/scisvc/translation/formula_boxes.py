"""Reconcile overlapping prose and formula regions using source word geometry."""

from __future__ import annotations

import unicodedata
from copy import copy
from itertools import pairwise

import pymupdf

from scisvc.classification.decision import classify_row
from scisvc.translation.geometry import (
    layout_class,
    merge_source_regions,
    overlap_area,
    subtract_box,
)


def separate_formulas(result, source_blocks, source_words, text_label_ids) -> None:
    # BabelDOC may return overlapping formula and prose detections.
    # Source-word geometry bounds text to its translatable block and
    # removes only that block from a larger formula detection. Without
    # extracted words, classifications stay fail-closed.
    formula_label_ids = {
        int(class_id) for class_id, label in result.names.items() if label == "isolate_formula"
    }
    formula_box_replacements: dict[int, list] = {}
    source_blocks_by_number = {int(block[5]): block for block in source_blocks if len(block) >= 6}
    decisions: dict[tuple[int, str], bool] = {}

    def translates(block, label):
        # All words in a block use the same classification. Keep the
        # decision local to this page so a later paper cannot reuse it.
        key = (int(block[5]), label)
        if key not in decisions:
            decisions[key] = classify_row(block[4], label).should_translate
        return decisions[key]

    text_box_source_regions: dict[int, set[tuple[str, tuple[float, ...]]]] = {}
    if formula_label_ids and text_label_ids:
        for text_box in result.boxes:
            if int(text_box.cls) not in text_label_ids:
                continue
            text_bounds = tuple(float(value) for value in text_box.xyxy[:4])
            text_area = max(
                0.0,
                (text_bounds[2] - text_bounds[0]) * (text_bounds[3] - text_bounds[1]),
            )
            if not text_area:
                continue
            label = result.names[int(text_box.cls)]
            for word in source_words:
                if not isinstance(word[4], str) or not word[4].strip():
                    continue
                word_bounds = tuple(float(value) for value in word[:4])
                word_area = max(
                    0.0,
                    (word_bounds[2] - word_bounds[0]) * (word_bounds[3] - word_bounds[1]),
                )
                if not word_area or overlap_area(text_bounds, word_bounds) / word_area < 0.8:
                    continue
                block = source_blocks_by_number.get(int(word[5]))
                if not block or not translates(block, label):
                    continue
                block_bounds = tuple(float(value) for value in block[:4])
                block_area = max(
                    0.0,
                    (block_bounds[2] - block_bounds[0]) * (block_bounds[3] - block_bounds[1]),
                )
                if not block_area or overlap_area(text_bounds, block_bounds) / block_area < 0.8:
                    continue
                text_box_source_regions.setdefault(id(text_box), set()).add(
                    (
                        label,
                        (
                            block_bounds[0] - 0.5,
                            block_bounds[1] - 0.5,
                            block_bounds[2] + 0.5,
                            block_bounds[3] + 0.5,
                        ),
                    )
                )
        for formula_box in result.boxes:
            if int(formula_box.cls) not in formula_label_ids:
                continue
            prose_regions = set()
            for text_box in result.boxes:
                if int(text_box.cls) not in text_label_ids:
                    continue
                formula_area = max(
                    0.0,
                    (float(formula_box.xyxy[2]) - float(formula_box.xyxy[0]))
                    * (float(formula_box.xyxy[3]) - float(formula_box.xyxy[1])),
                )
                text_area = max(
                    0.0,
                    (float(text_box.xyxy[2]) - float(text_box.xyxy[0]))
                    * (float(text_box.xyxy[3]) - float(text_box.xyxy[1])),
                )
                formula_bounds = tuple(float(value) for value in formula_box.xyxy[:4])
                text_bounds = tuple(float(value) for value in text_box.xyxy[:4])
                if (
                    not formula_area
                    or not text_area
                    or not overlap_area(formula_bounds, text_bounds)
                ):
                    continue
                label = result.names[int(text_box.cls)]
                for word in source_words:
                    if not isinstance(word[4], str) or not word[4].strip():
                        continue
                    word_box = tuple(float(value) for value in word[:4])
                    word_area = max(
                        0.0,
                        (word_box[2] - word_box[0]) * (word_box[3] - word_box[1]),
                    )
                    if (
                        not word_area
                        or overlap_area(formula_bounds, word_box) / word_area < 0.8
                        or overlap_area(text_bounds, word_box) / word_area < 0.8
                    ):
                        continue
                    block = source_blocks_by_number.get(int(word[5]))
                    if not block:
                        continue
                    if not translates(block, label):
                        continue
                    block_bounds = tuple(float(value) for value in block[:4])
                    block_area = max(
                        0.0,
                        (block_bounds[2] - block_bounds[0]) * (block_bounds[3] - block_bounds[1]),
                    )
                    if not block_area or overlap_area(text_bounds, block_bounds) / block_area < 0.8:
                        continue
                    # The detector rectangle may span a neighboring
                    # equation as well as prose. Assign only the
                    # source-backed prose block to text; subtracting
                    # the broad detector box would erase that equation's
                    # formula ownership.
                    prose_regions.add(
                        (
                            block_bounds[0] - 0.5,
                            block_bounds[1] - 0.5,
                            block_bounds[2] + 0.5,
                            block_bounds[3] + 0.5,
                        )
                    )
            if prose_regions:
                formula_fragments = [formula_bounds]
                for prose_region in sorted(prose_regions):
                    formula_fragments = [
                        fragment
                        for current in formula_fragments
                        for fragment in subtract_box(current, prose_region)
                    ]
                replacements = []
                for fragment in formula_fragments:
                    replacement = copy(formula_box)
                    replacement.xyxy = list(fragment)
                    replacements.append(replacement)
                formula_box_replacements[id(formula_box)] = replacements
    if formula_box_replacements or text_box_source_regions:
        box_replacements = dict(formula_box_replacements)
        formula_bounds = [
            tuple(float(value) for value in other.xyxy[:4])
            for other in result.boxes
            if int(other.cls) in formula_label_ids
        ]
        # A broad paragraph can extend into the first line of the
        # following paragraph. That line is safe to exclude only when
        # a neighbouring detection also covers its actual source block.
        clipped = {}
        for box in result.boxes:
            source_regions = text_box_source_regions.get(id(box))
            if source_regions:
                clipped[id(box)] = merge_source_regions(
                    tuple(float(value) for value in box.xyxy[:4]),
                    [bounds for _label, bounds in source_regions],
                )
        owned_regions = [r for regions in clipped.values() for r in regions]
        for box in result.boxes:
            merged_regions = clipped.get(id(box))
            if not merged_regions:
                continue
            detector_bounds = tuple(float(value) for value in box.xyxy[:4])
            # Shrinking a detector box to its source regions is
            # only sound when no word the detector covered is
            # cut away: a region set built from the blocks that
            # mostly overlap the box can miss a continuation
            # block whose lines the detector did include, and
            # the shrunken edge then slices those lines
            # mid-glyph into fragment paragraphs. Ownership is
            # per word, not per extraction block -- a
            # formula-dense block classification must not
            # license clipping its prose words. Words under a
            # formula detection belong to that formula, so
            # excluding them from the text region is the point
            # of shrinking. When coverage is incomplete the
            # detector box itself is the one text region.
            clips_prose = False
            for word in source_words:
                if not isinstance(word[4], str) or not word[4].strip():
                    continue
                center_x = (float(word[0]) + float(word[2])) / 2
                center_y = (float(word[1]) + float(word[3])) / 2
                if not (
                    detector_bounds[0] <= center_x <= detector_bounds[2]
                    and detector_bounds[1] <= center_y <= detector_bounds[3]
                ):
                    continue
                if any(
                    region[0] <= center_x <= region[2] and region[1] <= center_y <= region[3]
                    for region in owned_regions
                ):
                    continue
                if any(
                    bounds[0] <= center_x <= bounds[2] and bounds[1] <= center_y <= bounds[3]
                    for bounds in formula_bounds
                ):
                    continue
                clips_prose = True
                break
            if clips_prose:
                continue
            replacements = []
            for bounds in merged_regions:
                replacement = copy(box)
                replacement.xyxy = list(bounds)
                replacements.append(replacement)
            box_replacements[id(box)] = replacements
        result.boxes = [
            replacement
            for box in result.boxes
            for replacement in box_replacements.get(id(box), [box])
        ]


# Without a Unicode map a TeX hat can share a code with a Latin letter.
def _glyph_lines(page):
    flags = (
        pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_IGNORE_ACTUALTEXT
    ) & ~pymupdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE
    painted = (1 << 3) | (1 << 4)
    for block in page.get_textpage(flags=flags).extractRAWDICT()["blocks"]:
        for line in block["lines"]:
            if line["dir"] == (1.0, 0.0):
                yield [
                    (char, span)
                    for span in line["spans"]
                    if span["alpha"] and span["char_flags"] & painted
                    for char in span["chars"]
                ]


def _accents(chars, left=0.0):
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
            yield (c, base["c"]), a | b


def variable_accents(page, *, left=0.0):
    """Yield attached overprints in the selected portion of the page."""
    for line in _glyph_lines(page):
        yield from _accents(line, left)


def _scripts(chars):
    """Use a real baseline change to keep a variable and its script in one box."""
    for i, ((base, font), (script, style)) in enumerate(pairwise(chars)):
        if (
            font is style
            or not base["c"].isalpha()
            or not (script["c"].isalnum() or script["c"] in "′″‴")
        ):
            continue
        size = font["size"]
        if size <= 0 or not 0.48 * size <= style["size"] <= 0.9 * size:
            continue
        rise = (base["origin"][1] - script["origin"][1]) / size
        if not 0.10 <= abs(rise) <= 0.7:
            continue
        if not -0.25 * size <= script["bbox"][0] - base["bbox"][2] <= 0.3 * size:
            continue
        if i and chars[i - 1][1] is font and chars[i - 1][0]["c"].isalnum():
            continue
        # A smaller digit beside a name may be a footnote. Require a
        # mathematical base, italic variable or an explicit prime.
        if not (
            font["flags"] & pymupdf.TEXT_FONT_ITALIC
            or unicodedata.name(base["c"], "").startswith(("MATHEMATICAL", "GREEK"))
            or script["c"] in "′″‴"
        ):
            continue
        b = pymupdf.Rect(base["bbox"])
        for j in range(i + 1, len(chars)):
            char, span = chars[j]
            if span is not style or not (char["c"].isalnum() or char["c"] in "′″‴"):
                break
            b |= pymupdf.Rect(char["bbox"])
        yield b


def protect_variable_groups(result, page) -> None:
    """Keep relative glyph positions intact as prose moves around the formula."""
    if not result.boxes:
        return
    boxes = []
    for chars in _glyph_lines(page):
        boxes.extend(rect for _, rect in _accents(chars))
        boxes.extend(_scripts(chars))
    if not boxes:
        return
    label = layout_class(result, "formula")
    for rect in boxes:
        region = copy(result.boxes[0])
        region.xyxy = list(rect)
        region.cls = label
        result.boxes.append(region)
