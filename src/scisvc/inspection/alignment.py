"""Align grouped text blocks between stable page anchors with a bounded dynamic program."""

from scisvc.inspection.words import _english_words
from scisvc.quality.language import _han_count, _has_han
from scisvc.quality.numbers import numeric_tokens


def _dp_align_interval(
    source_indices: list[int],
    output_indices: list[int],
    source_blocks: list[str],
    output_blocks: list[str],
    source_geometries: list[tuple[float, float, float, float] | None],
    output_geometries: list[tuple[float, float, float, float] | None],
) -> tuple[dict[int, list[int]], set[int], set[int]] | None:
    """Monotonic many-to-many alignment of one page of blocks.

    Extraction fragments a translated paragraph into per-line blocks
    and merges neighbouring rows into one block, so interval block
    counts rarely match and a one-to-one zip cannot establish which
    output belongs to which source. This dynamic program partitions
    both sequences (extraction order is reading order on a page) into
    groups of consecutive source/output blocks, allowing splits
    (one source, many outputs), merges (many sources, one output),
    skipped sources (missing output) and skipped outputs (extra
    layout fragments). Group evidence is independent of the routing
    classification: geometry overlap between the source and output
    boxes, shared numeric/word tokens, Han presence, and exact word
    identity for retained text.

    Returns (mapping, unverified_sources, unverified_outputs), or
    None when the interval is too large to align within a bounded
    budget. A group is verified only when every block in it is
    geometrically covered by the other side (or the retained word
    sequence is identical); weak groups still provide the mapping
    for residue checks but stay unverified, as do skipped blocks.
    """

    def units(indices, blocks, geometries):
        # Consecutive inert fragments (single glyphs from figures,
        # empty blocks) compress into one unit: they carry no prose
        # evidence and would otherwise blow up the DP table on
        # glyph-dense pages.
        result = []
        for index in indices:
            text = blocks[index]
            inert = not _has_han(text) and len(text.strip()) <= 3
            if inert and result and result[-1]["inert"]:
                result[-1]["indices"].append(index)
                continue
            result.append({"indices": [index], "inert": inert})
        for unit in result:
            texts = [blocks[index] for index in unit["indices"]]
            unit["words"] = [word for text in texts for word in _english_words(text, retained=True)]
            unit["word_set"] = set(unit["words"])
            unit["numbers"] = {token for text in texts for token in numeric_tokens(text)}
            unit["han"] = sum(_han_count(text) for text in texts)
            boxes = [geometries[index] for index in unit["indices"]]
            unit["boxes"] = boxes
            unit["area"] = sum(
                max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])
                for box in boxes
                if box is not None
            )
            unit["has_geometry"] = all(box is not None for box in boxes) and unit["area"] > 0
        return result

    source_units = units(source_indices, source_blocks, source_geometries)
    output_units = units(output_indices, output_blocks, output_geometries)
    source_count, output_count = len(source_units), len(output_units)
    if (source_count + 1) * (output_count + 1) > 120_000:
        return None

    def intersection(source_unit, output_unit):
        total = 0.0
        for sx0, sy0, sx1, sy1 in (box for box in source_unit["boxes"] if box):
            for ox0, oy0, ox1, oy1 in (box for box in output_unit["boxes"] if box):
                width = min(sx1, ox1) - max(sx0, ox0)
                height = min(sy1, oy1) - max(sy0, oy0)
                if width > 0 and height > 0:
                    total += width * height
        return total

    # Pairwise evidence matrices with prefix sums so every candidate
    # group scores in time proportional to its unit count.
    inter = [
        [intersection(source_unit, output_unit) for output_unit in output_units]
        for source_unit in source_units
    ]
    shared_words = [
        [len(source_unit["word_set"] & output_unit["word_set"]) for output_unit in output_units]
        for source_unit in source_units
    ]
    shared_numbers = [
        [len(source_unit["numbers"] & output_unit["numbers"]) for output_unit in output_units]
        for source_unit in source_units
    ]

    def row_prefix(matrix):
        prefix = []
        for row in matrix:
            running = [0.0]
            for value in row:
                running.append(running[-1] + value)
            prefix.append(running)
        return prefix

    def column_prefix(matrix):
        prefix = []
        for column in range(output_count):
            running = [0.0]
            for row in range(source_count):
                running.append(running[-1] + matrix[row][column])
            prefix.append(running)
        return prefix

    inter_rows = row_prefix(inter)
    inter_columns = column_prefix(inter)

    def grid_prefix(matrix):
        # 2D prefix sums: rectangle total in O(1).
        prefix = [[0.0] * (output_count + 1)]
        for row in matrix:
            previous = prefix[-1]
            running = [0.0]
            total = 0.0
            for column, value in enumerate(row):
                total += value
                running.append(previous[column + 1] + total)
            prefix.append(running)
        return prefix

    inter_grid = grid_prefix(inter)
    shared_word_grid = grid_prefix(shared_words)
    shared_number_grid = grid_prefix(shared_numbers)

    def prefix_sums(values):
        running = [0.0]
        for value in values:
            running.append(running[-1] + value)
        return running

    source_areas = [unit["area"] for unit in source_units]
    output_areas = [unit["area"] for unit in output_units]
    source_word_prefix = prefix_sums([len(unit["words"]) for unit in source_units])
    output_word_prefix = prefix_sums([len(unit["words"]) for unit in output_units])
    output_han_prefix = prefix_sums([unit["han"] for unit in output_units])
    source_solid_prefix = prefix_sums([not unit["inert"] for unit in source_units])
    output_solid_prefix = prefix_sums([not unit["inert"] for unit in output_units])
    source_geometry_prefix = prefix_sums([unit["has_geometry"] for unit in source_units])
    output_geometry_prefix = prefix_sums([unit["has_geometry"] for unit in output_units])

    def rectangle(grid, i, j, a, b):
        return grid[i + a][j + b] - grid[i][j + b] - grid[i + a][j] + grid[i][j]

    def group_score(i, j, a, b):
        """Evidence score for source units [i, i+a) with outputs [j, j+b)."""
        solid = (source_solid_prefix[i + a] - source_solid_prefix[i]) + (
            output_solid_prefix[j + b] - output_solid_prefix[j]
        )
        score = 0.2 - 0.08 * (solid - 2 if solid > 2 else 0.0)
        if (
            source_geometry_prefix[i + a] - source_geometry_prefix[i] == a
            and output_geometry_prefix[j + b] - output_geometry_prefix[j] == b
        ):
            if rectangle(inter_grid, i, j, a, b) > 0:
                # Per-unit coverage, saturating at half coverage,
                # with a baseline cost per unit: every block in the
                # group must be accounted for by the other side, so
                # absorbing a missing or extra block into a group
                # scores worse than skipping it explicitly.
                coverage = 0.0
                for k in range(i, i + a):
                    covered = (inter_rows[k][j + b] - inter_rows[k][j]) / (source_areas[k] * 0.5)
                    coverage += (covered if covered < 1.0 else 1.0) - 1.0
                for k in range(j, j + b):
                    covered = (inter_columns[k][i + a] - inter_columns[k][i]) / (
                        output_areas[k] * 0.5
                    )
                    coverage += (covered if covered < 1.0 else 1.0) - 1.0
                score += 2.0 * coverage
                # A group boundary that cuts through a block's
                # overlap with the other side is not identifiable:
                # the block's content belongs to both sides of the
                # boundary (a merged caption whose translation flows
                # into the following paragraph's first output block),
                # so the group can never verify under the dominance
                # criterion below. Without this cost the per-group
                # evidence bonuses (base, Han presence, shared-token
                # ratios) multiply when such a paragraph is split at
                # the extraction boundary, and the unverifiable split
                # outscores the verifiable merged group. The penalty
                # exceeds the bonus a split can multiply, so the DP
                # prefers the coarsest partition the geometry can
                # actually prove. Only prose-scale blocks carry a
                # partition identity worth proving: short figure and
                # table labels stack densely enough that neighbours
                # overlap by design, and their identity comes from
                # exact words and geometry anchors, not the
                # partition.
                # Total overlap is capped at the block's own area:
                # pairwise intersections double-count where the other
                # side's boxes overlap each other (formula fragments
                # nested inside a prose box), inflating the total
                # beyond the area any group could capture and making
                # every partition pay the boundary penalty, so the DP
                # skipped translated blocks instead of grouping them.
                for k in range(i, i + a):
                    if source_units[k]["inert"] or len(source_units[k]["words"]) < 8:
                        continue
                    captured = inter_rows[k][j + b] - inter_rows[k][j]
                    total = min(source_areas[k], inter_rows[k][-1])
                    if 0 < captured < 0.8 * total:
                        score -= 2.5
                for k in range(j, j + b):
                    if output_units[k]["inert"] or (
                        output_units[k]["han"] < 8 and len(output_units[k]["words"]) < 8
                    ):
                        continue
                    captured = inter_columns[k][i + a] - inter_columns[k][i]
                    total = min(output_areas[k], inter_columns[k][-1])
                    if 0 < captured < 0.8 * total:
                        score -= 2.5
            else:
                # Disjoint boxes are positive evidence against the
                # grouping, not merely absent evidence: grouping a
                # missing source with an unrelated output must score
                # worse than skipping both explicitly.
                score -= 3.0
        shared = rectangle(shared_word_grid, i, j, a, b)
        source_words = source_word_prefix[i + a] - source_word_prefix[i]
        if shared:
            output_words = output_word_prefix[j + b] - output_word_prefix[j]
            ratio = shared / (source_words if source_words < output_words else output_words)
            score += ratio if ratio < 1.0 else 1.0
        numbers = rectangle(shared_number_grid, i, j, a, b)
        if numbers:
            score += 0.3 * numbers if numbers < 3 else 0.9
        output_han = output_han_prefix[j + b] - output_han_prefix[j]
        if source_words >= 3 and output_han:
            score += 0.4
        elif source_words >= 8 and not output_han and shared < source_words / 2:
            score -= 0.4
        return score

    def skip_source_penalty(unit):
        if unit["inert"]:
            return -0.05
        return -(0.3 + min(1.2, len(unit["words"]) * 0.05))

    def skip_output_penalty(unit):
        if unit["inert"]:
            return -0.05
        if unit["han"] or len(unit["words"]) >= 3:
            return -(0.3 + min(1.2, (len(unit["words"]) + unit["han"] / 4) * 0.05))
        return -0.1

    negative = float("-inf")
    dp = [[negative] * (output_count + 1) for _ in range(source_count + 1)]
    choice: list[list[tuple[int, int] | None]] = [
        [None] * (output_count + 1) for _ in range(source_count + 1)
    ]
    dp[0][0] = 0.0
    for i in range(source_count + 1):
        for j in range(output_count + 1):
            current = dp[i][j]
            if current == negative:
                continue
            if i < source_count:
                value = current + skip_source_penalty(source_units[i])
                if value > dp[i + 1][j]:
                    dp[i + 1][j] = value
                    choice[i + 1][j] = (1, 0)
            if j < output_count:
                value = current + skip_output_penalty(output_units[j])
                if value > dp[i][j + 1]:
                    dp[i][j + 1] = value
                    choice[i][j + 1] = (0, 1)
            for a, max_b in ((1, 24), (2, 10), (3, 6)):
                if i + a > source_count:
                    break
                for b in range(1, min(max_b, output_count - j) + 1):
                    value = current + group_score(i, j, a, b)
                    if value > dp[i + a][j + b]:
                        dp[i + a][j + b] = value
                        choice[i + a][j + b] = (a, b)

    mapping: dict[int, list[int]] = {}
    unverified_sources: set[int] = set()
    unverified_outputs: set[int] = set()
    i, j = source_count, output_count
    while (i, j) != (0, 0):
        step = choice[i][j]
        if step is None:  # unreachable in a complete DP table
            return None
        a, b = step
        group_sources = source_units[i - a : i] if a else []
        group_outputs = output_units[j - b : j] if b else []
        if a and b:
            source_word_sequence = [word for unit in group_sources for word in unit["words"]]
            output_word_sequence = [word for unit in group_outputs for word in unit["words"]]
            exact_identity = (
                len(source_word_sequence) >= 3 and source_word_sequence == output_word_sequence
            )
            verified = exact_identity
            if not verified and all(
                unit["has_geometry"] for unit in (*group_sources, *group_outputs)
            ):
                # Each block must be substantially covered by the
                # group, and the group must capture nearly all of
                # the block's overlap with the other side: a
                # translation expanding into empty space is still
                # identified, one expanding over a neighbouring
                # block is ambiguous.
                source_coverage = [
                    (inter_rows[k][j] - inter_rows[k][j - b]) for k in range(i - a, i)
                ]
                output_coverage = [
                    (inter_columns[k][i] - inter_columns[k][i - a]) for k in range(j - b, j)
                ]
                covered_by_group = all(
                    covered / source_units[k]["area"] >= 0.3
                    for k, covered in zip(range(i - a, i), source_coverage, strict=True)
                ) and all(
                    covered / output_units[k]["area"] >= 0.45
                    for k, covered in zip(range(j - b, j), output_coverage, strict=True)
                )
                # A translation expanding into empty space has low
                # output coverage but the group still captures nearly
                # all overlap either side has with the other.
                # Totals cap at block area for the same double-count
                # reason as the boundary penalty above.
                dominates_overlap = all(
                    covered / source_units[k]["area"] >= 0.3
                    and covered >= 0.8 * min(source_units[k]["area"], inter_rows[k][-1])
                    for k, covered in zip(range(i - a, i), source_coverage, strict=True)
                ) and all(
                    covered / output_units[k]["area"] >= 0.15
                    and covered >= 0.8 * min(output_units[k]["area"], inter_columns[k][-1])
                    for k, covered in zip(range(j - b, j), output_coverage, strict=True)
                )
                verified = covered_by_group or dominates_overlap
            output_block_indices = [index for unit in group_outputs for index in unit["indices"]]
            for unit in group_sources:
                for index in unit["indices"]:
                    mapping[index] = list(output_block_indices)
                    if not verified:
                        unverified_sources.add(index)
            if not verified:
                unverified_outputs.update(output_block_indices)
        elif a:
            for unit in group_sources:
                unverified_sources.update(unit["indices"])
        else:
            for unit in group_outputs:
                unverified_outputs.update(unit["indices"])
        i -= a
        j -= b
    return mapping, unverified_sources, unverified_outputs
