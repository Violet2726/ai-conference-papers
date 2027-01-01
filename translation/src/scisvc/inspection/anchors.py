"""Map text and geometry anchors to rendered blocks and surface ambiguous alignments."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from scisvc.classification.decision import _is_section_heading
from scisvc.classification.surface import (
    plain_text,
)
from scisvc.inspection.alignment import _dp_align_interval
from scisvc.inspection.completeness import tracked_spans
from scisvc.inspection.words import _english_words, classify_block
from scisvc.quality.language import _has_han
from scisvc.text_normalization import comparison_surface


@dataclass(slots=True)
class BlockMapping:
    outputs: list[list[int]]
    unverified: set[int]
    anchors: dict[int, int]
    assigned: set[int]
    source_classes: list[bool]


def _coincide(left, right):
    """Require the same physical location even for exact tracked paragraphs."""

    def bounds(boxes):
        x, y, r, b = zip(*boxes, strict=True)
        return min(x), min(y), max(r), max(b)

    if not all(left) or not all(right):
        return False
    x, y, r, b = bounds(left)
    u, v, w, h = bounds(right)
    width = min(r, w) - max(x, u)
    height = min(b, h) - max(y, v)
    return (
        width > 0 and height > 0 and 2 * width * height >= min((r - x) * (b - y), (w - u) * (h - v))
    )


def map_blocks(
    source_blocks: list[str],
    output_blocks: list[str],
    source_geometries,
    output_geometries,
    minimum_words: int,
    output_x_offset: float,
    translatable_source_blocks: set[int],
    alignment_status: dict | None,
    translations=(),
) -> BlockMapping:
    # PyMuPDF can split one source row into many blocks or merge several
    # rows into one. Exact text signatures provide identity anchors and
    # a monotonic DP partition aligns the rest on geometry/text
    # evidence. String-only inputs cannot prove identity for every
    # translated block, so structural ambiguity is surfaced as partial
    # coverage unless a source-backed residue provides evidence for a
    # translation failure.
    output_indices_by_source: list[list[int]] = [[] for _ in source_blocks]
    alignment_unverified_sources: set[int] = set()
    geometry_anchor_count = 0

    source_alignment_words = [_english_words(block, retained=True) for block in source_blocks]
    output_alignment_words = [_english_words(block, retained=True) for block in output_blocks]

    source_classes = [classify_block(block).should_translate for block in source_blocks]
    output_classes = [classify_block(block).should_translate for block in output_blocks]
    output_han = [_has_han(block) for block in output_blocks]
    source_signature_counts = Counter(
        (source_classes[index], tuple(source_alignment_words[index]))
        for index in range(len(source_blocks))
        if len(source_alignment_words[index]) >= 3
    )
    output_indices_by_signature: dict[tuple[bool, tuple[str, ...]], list[int]] = {}
    for output_index, words in enumerate(output_alignment_words):
        signature = (output_classes[output_index], tuple(words))
        if len(words) >= 3:
            output_indices_by_signature.setdefault(signature, []).append(output_index)

    anchor_pairs: dict[int, int] = {}
    for source_index, words in enumerate(source_alignment_words):
        signature = (source_classes[source_index], tuple(words))
        output_matches = output_indices_by_signature.get(signature, [])
        if len(words) >= 3 and source_signature_counts[signature] == 1 and len(output_matches) == 1:
            anchor_pairs[source_index] = output_matches[0]
            output_indices_by_source[source_index] = [output_matches[0]]

    # Geometry is only a partial anchor: require a unique output with at
    # least 80% source-box coverage and no competing source box. It does not
    # establish a complete page mapping when some boxes lack candidates.
    geometry_candidates_by_source: dict[int, list[int]] = {}
    geometry_candidates_by_output: dict[int, list[int]] = {}
    short_source_indices = {
        source_index
        for source_index, block in enumerate(source_blocks)
        if source_classes[source_index]
        and 0 < len(re.findall(r"[A-Za-z]+", plain_text(comparison_surface(block)))) < minimum_words
    }
    for source_index, source_box in enumerate(source_geometries):
        if source_box is None or not source_blocks[source_index].strip():
            continue
        sx0, sy0, sx1, sy1 = source_box
        source_area = max(0.0, sx1 - sx0) * max(0.0, sy1 - sy0)
        if source_area <= 0:
            continue
        for output_index, output_box in enumerate(output_geometries):
            if output_box is None or not output_blocks[output_index].strip():
                continue
            ox0, oy0, ox1, oy1 = output_box
            ox0 += output_x_offset
            ox1 += output_x_offset
            if sx1 <= ox0 or ox1 <= sx0 or sy1 <= oy0 or oy1 <= sy0:
                continue
            overlap_width = min(sx1, ox1) - max(sx0, ox0)
            overlap_height = min(sy1, oy1) - max(sy0, oy0)
            translated_row = output_han[output_index]
            minimum_coverage = (
                0.35
                if translated_row and source_index in short_source_indices
                else 0.5
                if translated_row
                else 0.8
            )
            if overlap_width * overlap_height / source_area >= minimum_coverage:
                geometry_candidates_by_source.setdefault(source_index, []).append(output_index)
                geometry_candidates_by_output.setdefault(output_index, []).append(source_index)
    anchored_output_indices = set(anchor_pairs.values())
    for source_index, candidates in geometry_candidates_by_source.items():
        if source_index in anchor_pairs or len(candidates) != 1:
            continue
        output_index = candidates[0]
        if output_index not in anchored_output_indices and geometry_candidates_by_output[
            output_index
        ] == [source_index]:
            anchor_pairs[source_index] = output_index
            output_indices_by_source[source_index] = [output_index]
            anchored_output_indices.add(output_index)
            geometry_anchor_count += 1

    def numbered_heading(text: str) -> str | None:
        if not _is_section_heading(plain_text(text)):
            return None
        match = re.match(r"^\s*((?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?)\s+", plain_text(text))
        return match.group(1) if match else None

    source_heading_numbers = Counter(numbered_heading(block) for block in source_blocks)
    output_heading_numbers: dict[str, list[int]] = {}
    for output_index, block in enumerate(output_blocks):
        number_match = re.match(
            r"^\s*((?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?)\s+",
            plain_text(block),
        )
        if number_match and output_han[output_index]:
            output_heading_numbers.setdefault(number_match.group(1), []).append(output_index)
    for source_index, block in enumerate(source_blocks):
        number = numbered_heading(block)
        output_matches = output_heading_numbers.get(number, []) if number else []
        if (
            source_index not in anchor_pairs
            and number
            and source_heading_numbers[number] == 1
            and len(output_matches) == 1
            and output_matches[0] not in anchor_pairs.values()
        ):
            anchor_pairs[source_index] = output_matches[0]
            output_indices_by_source[source_index] = [output_matches[0]]

    # A PDF text span can merge a retained title with a translated
    # neighboring row. If the exact retained-title anchor shares a block
    # with Han text, reuse that block for its sole adjacent translatable
    # source row; the title masker below removes only the retained phrase.
    shared_anchor_blocks: list[tuple[int, int]] = []
    for source_index, output_index in tuple(anchor_pairs.items()):
        if source_classes[source_index] or not output_han[output_index]:
            continue
        adjacent_sources = [
            neighbor
            for neighbor in (source_index - 1, source_index + 1)
            if neighbor in translatable_source_blocks
        ]
        if len(adjacent_sources) == 1:
            shared_anchor_blocks.append((adjacent_sources[0], output_index))
            output_indices_by_source[adjacent_sources[0]] = [output_index]

    unmatched_sources = [index for index in range(len(source_blocks)) if index not in anchor_pairs]
    unmatched_sources = [
        index for index in unmatched_sources if not output_indices_by_source[index]
    ]
    anchored_outputs = set(anchor_pairs.values())
    # Unanchored English-only non-translatable blocks are not candidates
    # for a body mapping (notably, a later bibliography entry).
    unmatched_outputs = [
        index
        for index in range(len(output_blocks))
        if index not in anchored_outputs and (output_classes[index] or output_han[index])
    ]

    # Exact text and unique geometry signatures are identity anchors.
    # When anchors respect extraction order, a monotonic DP partition
    # aligns the whole page: an anchor is one fragment of a possibly
    # fragmented paragraph, so treating anchors as hard interval
    # boundaries would cut groups apart and abandon the remainder.
    # The DP scores groups on the same geometry/text evidence, so
    # anchors re-emerge inside their groups. Crossing prose anchors
    # mean extraction order is not reading order on this page; there
    # the anchor mapping stands and the rest stays unverified.
    # Only anchors carrying prose identity testify about reading
    # order: a formula glyph or figure fragment that happens to sit
    # uniquely inside an output box extracts in arbitrary order, and
    # letting two such fragments cross vetoed the whole page's
    # alignment, reporting every unanchored paragraph as unverified
    # at full magnitude. Prose identity uses the same scale exact
    # anchors require.
    ordered_anchors = sorted(
        (source_index, output_index)
        for source_index, output_index in anchor_pairs.items()
        if len(source_alignment_words[source_index]) >= 3 or _has_han(source_blocks[source_index])
    )
    anchors_are_ordered = all(
        earlier_output < later_output
        for (_earlier_source, earlier_output), (_later_source, later_output) in zip(
            ordered_anchors,
            ordered_anchors[1:],
            strict=False,
        )
    )
    weak_output_indices: set[int] = set()
    aligned = None
    if anchors_are_ordered:
        adjusted_output_geometries = [
            None
            if geometry is None
            else (
                geometry[0] + output_x_offset,
                geometry[1],
                geometry[2] + output_x_offset,
                geometry[3],
            )
            for geometry in output_geometries
        ]
        aligned = _dp_align_interval(
            list(range(len(source_blocks))),
            list(range(len(output_blocks))),
            source_blocks,
            output_blocks,
            source_geometries,
            adjusted_output_geometries,
        )
    if aligned is not None:
        mapping, unverified_sources, unverified_outputs = aligned
        output_indices_by_source = [
            list(mapping.get(index, [])) for index in range(len(source_blocks))
        ]
        alignment_unverified_sources.update(
            index for index in unverified_sources if index in translatable_source_blocks
        )
        weak_output_indices.update(unverified_outputs)
    else:
        for source_index in unmatched_sources:
            output_indices_by_source[source_index] = []
            if source_index in translatable_source_blocks:
                alignment_unverified_sources.add(source_index)
    for neighbor, output_index in shared_anchor_blocks:
        if output_index not in output_indices_by_source[neighbor]:
            output_indices_by_source[neighbor] = sorted(
                {*output_indices_by_source[neighbor], output_index}
            )
        # The exact retained title inside the shared Han block
        # identifies the merged block as this row's translation.
        alignment_unverified_sources.discard(neighbor)

    # The tracker cannot certify what was printed. Require independent, unique
    # whole-block matches in both PDFs and physical overlap. The residue scan
    # below still checks the actual characters of the matched translation.
    if (
        aligned is not None
        and translations
        and (alignment_unverified_sources or weak_output_indices)
    ):
        for src, dst in tracked_spans(translations, source_blocks, output_blocks):
            if not _coincide(
                [source_geometries[i] for i in src], [adjusted_output_geometries[i] for i in dst]
            ):
                continue
            if any((i in src) != (j in dst) for i, j in anchor_pairs.items()):
                continue
            for index in src:
                output_indices_by_source[index] = list(dst)
            alignment_unverified_sources.difference_update(src)
            weak_output_indices.difference_update(dst)

    assigned_output_indices = {
        output_index for mapping in output_indices_by_source for output_index in mapping
    }
    unverified_output_indices = (set(unmatched_outputs) - assigned_output_indices) | (
        weak_output_indices & set(unmatched_outputs)
    )
    if alignment_status is not None:
        alignment_status.update(
            alignment_unverified=bool(alignment_unverified_sources or unverified_output_indices),
            geometry_anchor_count=geometry_anchor_count,
            unverified_source_block_indices=sorted(alignment_unverified_sources),
            unverified_output_block_indices=sorted(unverified_output_indices),
        )

    return BlockMapping(
        output_indices_by_source,
        alignment_unverified_sources,
        anchor_pairs,
        assigned_output_indices,
        source_classes,
    )
