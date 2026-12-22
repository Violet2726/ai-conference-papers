"""Extract baseline, font and marker geometry, then assign detector boxes to line groups."""

from __future__ import annotations

import re
import unicodedata
from copy import copy

from scisvc.classification.annotations import _is_pseudocode_instruction_line
from scisvc.translation.line_groups import _ENUMERATED_ROW, structured_row_bands


def split_structured_rows(result, source_page, source_blocks, words) -> None:
    # Line-structured rows (enumerated steps, algorithm
    # bodies, italic statement blocks) merged into one
    # plain-text box lose their line structure: reflowed
    # translation overprints retained formula glyphs, and a
    # statement's formulas collapse into one placeholder.
    # Split such boxes into per-row bands; the block-text
    # prefilter keeps line geometry off pages without them.
    if source_page is not None and any(
        result.names.get(int(box.cls), "") == "plain text" for box in result.boxes
    ):
        marker_lines = sum(
            1
            for block in source_blocks
            for line in str(block[4]).splitlines()
            if _ENUMERATED_ROW.match(line.strip()) or _is_pseudocode_instruction_line(line.strip())
        )
        # Statement blocks need the same line geometry; only
        # pages carrying inline mathematics can contain one,
        # so the span-level extraction stays off other pages.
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
        if marker_lines >= 3 or math_lines >= 2 or tall_plain_box:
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

            def italic_fraction(line):
                # Share of prose-font characters set in an
                # italic face. Math fonts (CM*, MS*, and the
                # other TeX symbol families) are not prose:
                # their glyphs must not make a roman paragraph
                # read as an italic statement, and subscript
                # sizes are not the prose size either.
                largest = max(span["size"] for span in line["spans"])
                prose = italic = 0
                for span in line["spans"]:
                    font = str(span.get("font", "")).split("+")[-1]
                    if span["size"] < largest - 0.5 or re.match(
                        r"(CM|MS|EU|LA|RS|XY|MT|BL)[A-Z]|rsfs|txsy|wasy|stmary",
                        font,
                    ):
                        continue
                    chars = sum(char.isalpha() for char in span["text"])
                    prose += chars
                    if "ital" in font.casefold() or "oblique" in font.casefold():
                        italic += chars
                return italic / prose if prose else 0.0

            label_edges = {
                (block_id, line_id): float(x1)
                for _, _, x1, _, text, *position in words
                if len(position) == 3
                for block_id, line_id, index in [position]
                if index == 0 and _ENUMERATED_ROW.fullmatch(text)
            }
            source_lines = [
                (
                    float(line["bbox"][0]),
                    float(line["bbox"][1]),
                    float(line["bbox"][2]),
                    float(line["bbox"][3]),
                    "".join(span["text"] for span in line["spans"]),
                    line_baseline(line),
                    italic_fraction(line),
                    label_edges.get((block.get("number"), line_number)),
                )
                for block in source_page.get_text("dict")["blocks"]
                if block.get("type") == 0
                for line_number, line in enumerate(block["lines"])
                if line["spans"]
            ]
            split_boxes = []
            for box in result.boxes:
                bands = None
                if result.names.get(int(box.cls), "") == "plain text":
                    bands = structured_row_bands(box.xyxy[:4], source_lines)
                if not bands:
                    split_boxes.append(box)
                    continue
                for band in bands:
                    replacement = copy(box)
                    replacement.xyxy = list(band)
                    split_boxes.append(replacement)
            result.boxes = split_boxes
