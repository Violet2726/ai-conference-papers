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
    n, m = len(source_units), len(output_units)
    if (n + 1) * (m + 1) > 120_000:
        return None
    if not n or not m:
        return {}, set(source_indices), set(output_indices)

    # The numerical library is a PDF dependency. Keep text-only imports light.
    import numpy as np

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
    overlaps = np.asarray(
        [
            [intersection(source_unit, output_unit) for output_unit in output_units]
            for source_unit in source_units
        ]
    )
    shared_words = [
        [len(source_unit["word_set"] & output_unit["word_set"]) for output_unit in output_units]
        for source_unit in source_units
    ]
    shared_numbers = [
        [len(source_unit["numbers"] & output_unit["numbers"]) for output_unit in output_units]
        for source_unit in source_units
    ]

    # Prefix sums have one leading zero on each summed axis. Keep the
    # row-then-column order for intersections at a boundary.
    def totals(values):
        return np.cumsum([0, *values])

    def sums(values, length):
        return values[length:] - values[:-length]

    def grid(values):
        return np.pad(np.cumsum(np.cumsum(values, axis=1), axis=0), ((1, 0), (1, 0)))

    def rectangles(g, a, b):
        return g[a:, b:] - g[:-a, b:] - g[a:, :-b] + g[:-a, :-b]

    inter_rows = np.pad(overlaps.cumsum(axis=1), ((0, 0), (1, 0)))
    inter_columns = np.pad(overlaps.cumsum(axis=0).T, ((0, 0), (1, 0)))
    inter_grid = grid(overlaps)
    shared_word_grid = grid(shared_words)
    shared_number_grid = grid(shared_numbers)

    def features(units, lines, translated=False):
        areas = np.array([u["area"] for u in units])
        # A cut through a substantial paragraph is ambiguous. A label
        # in a crowded table can rely on its exact word/box anchors.
        prose = np.array(
            [
                not u["inert"] and (len(u["words"]) >= 8 or translated and u["han"] >= 8)
                for u in units
            ]
        )
        # Neighbouring boxes can overlap each other. Saturate at the
        # area of this block before testing the 80% dominance threshold.
        limits = np.where(prose, 0.8 * np.minimum(areas, lines[:, -1]), 0.0)
        half = np.where(areas > 0, areas * 0.5, 1.0)
        return (
            totals([len(u["words"]) for u in units]),
            totals([not u["inert"] for u in units]),
            totals([u["has_geometry"] for u in units]),
            limits,
            half,
        )

    src_words, src_solid, src_geom, src_limit, src_half = features(source_units, inter_rows)
    dst_words, dst_solid, dst_geom, dst_limit, dst_half = features(
        output_units, inter_columns, True
    )
    dst_han = totals([u["han"] for u in output_units])

    def score_groups(a, b):
        """Score all positions of a fixed-size group on both sides.

        Each row starts at a successive source index, each column at a
        successive output index. Disjoint blocks incur a penalty only
        when both sides have boxes. Check every overlapping block's
        individual coverage so a large group cannot hide a missing row.
        """
        solid = sums(src_solid, a)[:, None] + sums(dst_solid, b)
        score = 0.2 - 0.08 * np.maximum(solid - 2, 0)
        has_geometry = (sums(src_geom, a)[:, None] == a) & (sums(dst_geom, b) == b)
        touching = rectangles(inter_grid, a, b) > 0
        score[has_geometry & ~touching] -= 3.0
        i, j = np.nonzero(has_geometry & touching)
        if i.size:
            coverage = np.zeros(i.size)
            cuts = np.zeros(i.size, dtype=np.int32)
            for k in range(a):
                block = i + k
                covered = inter_rows[block, j + b] - inter_rows[block, j]
                coverage += np.minimum(covered / src_half[block], 1.0) - 1.0
                cuts += (covered > 0) & (covered < src_limit[block])
            for k in range(b):
                block = j + k
                covered = inter_columns[block, i + a] - inter_columns[block, i]
                coverage += np.minimum(covered / dst_half[block], 1.0) - 1.0
                cuts += (covered > 0) & (covered < dst_limit[block])
            score[i, j] += 2.0 * coverage
            # Preserve the order of floating-point additions at ties.
            for cut in range(cuts.max()):
                mask = cuts > cut
                score[i[mask], j[mask]] -= 2.5
        shared = rectangles(shared_word_grid, a, b)
        left = sums(src_words, a)[:, None]
        right = sums(dst_words, b)
        score += np.minimum(shared / np.maximum(np.minimum(left, right), 1), 1.0)
        numbers = rectangles(shared_number_grid, a, b)
        score += np.where(numbers < 3, 0.3 * numbers, 0.9)
        han = sums(dst_han, b)
        score[(left >= 3) & (han > 0)] += 0.4
        score[(left >= 8) & (han == 0) & (shared < left / 2)] -= 0.4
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

    # At a tie the first predecessor in reading order wins. This means
    # longer source groups first, then longer output groups. A skip costs
    # less than matching unrelated text and is last in each ordering.
    shapes = [
        (a, b)
        for a, limit in ((3, 6), (2, 10), (1, 24))
        if a <= n
        for b in range(min(m, limit), 0, -1)
    ]
    # Entry [i, k, j] ends at prefix lengths i and j using shape k.
    # The existing cell budget bounds this float64 workspace below 38 MiB.
    # A skipped output depends on the cell immediately to its left, so
    # it is resolved during the forward pass instead of in this matrix.
    candidates = np.full((n + 1, len(shapes) + 1, m + 1), -np.inf)
    for k, (a, b) in enumerate(shapes):
        candidates[a:, k, b:] = score_groups(a, b)
    candidates[1:, -1] = np.array([skip_source_penalty(u) for u in source_units])[:, None]
    shapes.append((1, 0))
    skip = len(shapes)
    penalties = [skip_output_penalty(u) for u in output_units]
    dp = np.zeros((n + 1, m + 1))
    choices = np.full((n + 1, m + 1), skip, dtype=np.uint8)
    dp[0, 1:] = np.cumsum(penalties)
    columns = np.arange(m + 1)
    for i in range(1, n + 1):
        row = candidates[i]
        for k, (a, b) in enumerate(shapes):
            if a <= i:
                row[k, b:] += dp[i - a, : m + 1 - b]
        best = row.argmax(axis=0)
        values = row[best, columns].tolist()
        for j, penalty in enumerate(penalties, 1):
            value = values[j - 1] + penalty
            if value > values[j]:
                values[j] = value
                best[j] = skip
        choices[i] = best
        dp[i] = values

    shapes.append((0, 1))
    mapping: dict[int, list[int]] = {}
    unverified_sources: set[int] = set()
    unverified_outputs: set[int] = set()
    i, j = n, m
    while (i, j) != (0, 0):
        a, b = shapes[choices[i, j]]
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
