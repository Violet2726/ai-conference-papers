"""Find English residue in corresponding blocks and inspect ambiguous mappings separately."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable

from scisvc.classification.annotations import _is_pseudocode_block
from scisvc.classification.citations import is_acm_citation
from scisvc.classification.surface import (
    plain_text,
)
from scisvc.inspection.anchors import map_blocks
from scisvc.inspection.source_index import folded_word_stream, index_source, residual_words
from scisvc.inspection.words import _english_words, _retained_title_matches
from scisvc.literals import sequence_tokens, serialized_input
from scisvc.quality.language import _has_han
from scisvc.quality.names import without_cited_names, without_declared_names
from scisvc.quality.residual import _untranslated_english_fragments
from scisvc.text_normalization import comparison_surface
from scisvc.text_shape import strip_urls


def unpack_block(
    block: str | tuple[str, float, float, float, float],
) -> tuple[str, tuple[float, float, float, float] | None]:
    if isinstance(block, str):
        return block, None
    if len(block) >= 5 and isinstance(block[0], str):
        try:
            return block[0], tuple(float(value) for value in block[1:5])
        except (TypeError, ValueError):
            return block[0], None
    return str(block), None


def _cited_identifiers(blocks: list[str]) -> Counter[tuple[str, str]]:
    """A sequence of named datasets is not a surviving English sentence."""
    return Counter(
        (name, citation)
        for block in blocks
        if "[" in block
        for name, citation in re.findall(r"(?<![a-zA-Z0-9])([A-Z][a-zA-Z0-9-]+)\s*\[(\d+)\]", block)
        if not name.isupper() and re.search(r"[A-Z0-9]", name[1:])
    )


def _quoted_sequences(text: str, *, source: bool = False):
    """Index complete quoted inputs, without projecting offsets across PDF reflow."""
    result: dict[tuple[str, ...], list[tuple[int, int]]] = {}
    for match in re.finditer(r'“[^“”"]+”|"[^“”"]+"|‘[^‘’]+’', text):
        value = match[0][1:-1]
        if source:
            # Only a physical line break may split a tracked word. The joined
            # spelling must also be present in the tracker and the output.
            value = re.sub(r"(?<=[a-zA-Z])[-\u00ad][ \t]*\n\s*(?=[a-z])", "", value)
        if serialized_input(value):
            result.setdefault(sequence_tokens(value), []).append(match.span())
    return result


def _mask_verbatim(source: list[str], output: list[str], values: Counter[str]) -> list[str]:
    """Ignore only complete, equally frequent values, even across line and block breaks."""
    original = "\n".join(source)
    printed = "\n".join(output)
    sequences = Counter()
    for value, count in values.items():
        if serialized_input(value):
            sequences[sequence_tokens(value)] += count
            continue
        words = value.split()
        if not words or not any(c.isascii() and c.islower() for c in value):
            continue
        pattern = re.compile(
            r"(?<![a-zA-Z0-9])" + r"\s+".join(map(re.escape, words)) + r"(?![a-zA-Z0-9])"
        )
        if len(pattern.findall(original)) == count == len(pattern.findall(printed)):
            printed = pattern.sub(lambda m: " " * len(m[0]), printed)
    if sequences:
        inputs = _quoted_sequences(original, source=True)
        outputs = _quoted_sequences(printed)
        chars = list(printed)
        for tokens, count in sequences.items():
            spans = outputs.get(tokens, ())
            if len(inputs.get(tokens, ())) == count == len(spans):
                for start, end in spans:
                    chars[start:end] = " " * (end - start)
        printed = "".join(chars)
    pieces = []
    offset = 0
    for block in output:
        pieces.append(printed[offset : offset + len(block)])
        offset += len(block) + 1
    return pieces


def _unchanged_english_run(
    source_blocks: list[str | tuple[str, float, float, float, float]],
    output_blocks: list[str | tuple[str, float, float, float, float]],
    *,
    minimum_words: int = 10,
    retained_texts: Iterable[str | tuple[str, ...]] = (),
    verbatim: Counter[str] | None = None,
    reference_blocks: frozenset[int] | set[int] = frozenset(),
    output_x_offset: float = 0.0,
    alignment_status: dict[str, object] | None = None,
    translations: Iterable[tuple[str, str]] = (),
) -> tuple[int, str, int, int]:
    if alignment_status is not None:
        alignment_status.clear()
        alignment_status.update(
            alignment_unverified=False,
            geometry_anchor_count=0,
            unverified_source_block_indices=[],
            unverified_output_block_indices=[],
            candidate_scan_truncated=False,
        )

    source_records = [unpack_block(block) for block in source_blocks]
    output_records = [unpack_block(block) for block in output_blocks]
    source_geometries = [geometry for _text, geometry in source_records]
    output_geometries = [geometry for _text, geometry in output_records]
    source_blocks = [text for text, _geometry in source_records]
    output_blocks = [text for text, _geometry in output_records]

    prose = index_source(source_blocks, minimum_words, retained_texts, reference_blocks)
    if prose is None:
        return 0, "", -1, -1
    alignment = map_blocks(
        source_blocks,
        output_blocks,
        source_geometries,
        output_geometries,
        minimum_words,
        output_x_offset,
        prose.translatable_blocks,
        alignment_status,
        translations,
    )
    # A cited identifier must keep both its spelling and its reference.
    # The exact multiplicity check also protects any uncited use as prose.
    literals = Counter(verbatim or {})
    cited = _cited_identifiers(source_blocks)
    if cited:
        for (name, _), count in (cited & _cited_identifiers(output_blocks)).items():
            literals[name] = max(literals[name], count)
    if literals:
        output_blocks = _mask_verbatim(source_blocks, output_blocks, literals)
    output_text_by_mapping: dict[tuple[int, ...], str] = {}
    output_words_by_mapping: dict[tuple[int, ...], list[str]] = {}
    output_windows_by_mapping: dict[tuple[int, ...], set[tuple[str, ...]]] = {}

    def output_mapping(block_index: int) -> tuple[int, ...]:
        return tuple(alignment.outputs[block_index])

    def output_for_source(block_index: int) -> str:
        if not source_blocks or not output_blocks:
            return ""
        mapping = output_mapping(block_index)
        if mapping not in output_text_by_mapping:
            output_text_by_mapping[mapping] = "\n".join(output_blocks[index] for index in mapping)
        return output_text_by_mapping[mapping]

    def output_words_for_source(block_index: int) -> list[str]:
        mapping = output_mapping(block_index)
        if mapping not in output_words_by_mapping:
            output_words_by_mapping[mapping] = _english_words(output_for_source(block_index))
        return output_words_by_mapping[mapping]

    def output_windows_for_source(block_index: int) -> set[tuple[str, ...]]:
        mapping = output_mapping(block_index)
        if mapping not in output_windows_by_mapping:
            words = output_words_for_source(block_index)
            output_windows_by_mapping[mapping] = {
                tuple(words[index : index + minimum_words])
                for index in range(max(0, len(words) - minimum_words + 1))
            }
        return output_windows_by_mapping[mapping]

    # Index title patterns only under overlapping output blocks, then reuse
    # their matches for every source row sharing the same mapped stream.
    retained_title_patterns_by_output: dict[int, list[tuple[int, re.Pattern[str]]]] = {}
    for source_index, source in enumerate(source_blocks):
        words = re.findall(r"[A-Za-z]+", plain_text(comparison_surface(source)))
        if len(words) < 2 or not all(
            word.isupper() or (word[0].isupper() and word[1:].islower()) for word in words
        ):
            continue
        pattern = re.compile(
            r"(?<![A-Za-z])" + r"\s+".join(re.escape(word) for word in words) + r"(?![A-Za-z])"
        )
        for output_index in alignment.outputs[source_index]:
            retained_title_patterns_by_output.setdefault(output_index, []).append(
                (source_index, pattern)
            )

    retained_title_matches_by_stream: dict[
        tuple[tuple[int, ...], str], tuple[tuple[int, int, int], ...]
    ] = {}
    retained_title_matches_by_text: dict[str, tuple[tuple[int, int, int], ...]] = {}

    def without_other_retained_titles(block_index: int, text: str) -> str:
        # PyMuPDF can merge a running title/name with an adjacent translated
        # prose block. If that title belongs to a different source block,
        # don't attribute its shared words (e.g. "new") to this paragraph.
        # Keep the same phrase visible when checking its own source block.
        # Title patterns are built from folded words, so the text they
        # mask folds the same way; downstream checks fold again.
        text = comparison_surface(text)
        mapping = output_mapping(block_index)
        cache_key = (mapping, text)
        if cache_key not in retained_title_matches_by_stream:
            relevant_patterns = {
                (source_index, pattern.pattern): (source_index, pattern)
                for output_index in mapping
                for source_index, pattern in retained_title_patterns_by_output.get(output_index, ())
            }
            if not relevant_patterns:
                retained_title_matches_by_stream[cache_key] = ()
            elif text in retained_title_matches_by_text:
                retained_title_matches_by_stream[cache_key] = retained_title_matches_by_text[text]
            else:
                retained_title_matches_by_stream[cache_key] = _retained_title_matches(
                    text,
                    tuple(relevant_patterns.values()),
                )
        matches = [
            (start, end)
            for source_index, start, end in retained_title_matches_by_stream[cache_key]
            if source_index != block_index
        ]
        if not matches:
            return text
        matches.sort()
        merged_matches: list[tuple[int, int]] = []
        for start, end in matches:
            if merged_matches and start <= merged_matches[-1][1]:
                merged_matches[-1] = (merged_matches[-1][0], max(end, merged_matches[-1][1]))
            else:
                merged_matches.append((start, end))
        parts = []
        cursor = 0
        for start, end in merged_matches:
            parts.extend((text[cursor:start], " "))
            cursor = end
        parts.append(text[cursor:])
        return "".join(parts)

    def prose_output_for_source(block_index: int) -> str:
        if block_index in prose_output_cache:
            return prose_output_cache[block_index]
        # Initials are evidence for the adjacent full name. Check both
        # before the prose-only pass removes standalone abbreviations.
        output = output_for_source(block_index)
        if _has_han(output):
            output = without_cited_names(source_blocks[block_index], output)
            output = without_declared_names(source_blocks[block_index], output)
        output = re.sub(r"\b[A-Z]{2,}\b", " ", output)
        output = without_other_retained_titles(block_index, output)
        prose_output_cache[block_index] = output
        return output

    prose_output_cache: dict[int, str] = {}

    anchor_source_by_output = {
        output_index: source_index for source_index, output_index in alignment.anchors.items()
    }
    reference_output_indices = {
        output_index
        for source_index, output_index in alignment.anchors.items()
        if source_index in reference_blocks or is_acm_citation(source_blocks[source_index])
    }
    candidate_retained_title_patterns: dict[str, tuple[int, re.Pattern[str]]] = {}
    for source_index, source in enumerate(source_blocks):
        words = re.findall(r"[A-Za-z]+", plain_text(comparison_surface(source)))
        if (
            alignment.source_classes[source_index]
            or len(words) < 2
            or not all(
                word.isupper() or (word[0].isupper() and word[1:].islower()) for word in words
            )
        ):
            continue
        pattern = re.compile(
            r"(?<![A-Za-z])" + r"\s+".join(re.escape(word) for word in words) + r"(?![A-Za-z])"
        )
        candidate_retained_title_patterns.setdefault(pattern.pattern, (source_index, pattern))
    retained_title_patterns = tuple(candidate_retained_title_patterns.values())

    def without_retained_candidate_titles(text: str) -> str:
        text = comparison_surface(text)
        if not retained_title_patterns:
            return text
        if text not in retained_title_matches_by_text:
            retained_title_matches_by_text[text] = _retained_title_matches(
                text, retained_title_patterns
            )
        matches = retained_title_matches_by_text[text]
        if not matches:
            return text
        spans = sorted((start, end) for _source_index, start, end in matches)
        merged_spans: list[tuple[int, int]] = []
        for start, end in spans:
            if merged_spans and start <= merged_spans[-1][1]:
                merged_spans[-1] = (merged_spans[-1][0], max(end, merged_spans[-1][1]))
            else:
                merged_spans.append((start, end))
        parts = []
        cursor = 0
        for start, end in merged_spans:
            parts.extend((text[cursor:start], " "))
            cursor = end
        parts.append(text[cursor:])
        return "".join(parts)

    output_indices_by_word: dict[str, set[int]] = {}
    output_residual_word_sets: list[set[str]] = []
    output_candidate_blocks: list[str] = []
    for output_index, block in enumerate(output_blocks):
        candidate_block = without_retained_candidate_titles(block)
        output_candidate_blocks.append(candidate_block)
        words = set(residual_words(candidate_block))
        output_residual_word_sets.append(words)
        if (
            output_index in reference_output_indices
            or is_acm_citation(output_blocks[output_index])
            # Mixed-language blocks are candidates wherever they sit;
            # an English-only block is a candidate only when alignment
            # left it unassigned (assigned retained text is already
            # checked through its mapping, and an unassigned English
            # fragment sharing source prose is residue evidence).
            or (not _has_han(candidate_block) and output_index in alignment.assigned)
            or not words
            or tuple(_english_words(candidate_block, retained=True))
            in prose.retained_word_signatures
            or _is_pseudocode_block(candidate_block)
        ):
            continue
        for word in words:
            output_indices_by_word.setdefault(word, set()).add(output_index)

    # Order and geometry are partial evidence. Search a bounded set of
    # source/output candidates for source-backed mixed-language residue,
    # including long prose and short function words absent from _english_words.
    maximum_candidate_outputs = 32
    for block_index in sorted(alignment.unverified):
        block = source_blocks[block_index]
        source_token_counts = Counter(residual_words(block))
        source_token_counts.subtract(prose.untracked_label_word_counts.get(block_index, Counter()))
        source_tokens = {word for word, count in source_token_counts.items() if count > 0}
        if not source_tokens:
            continue
        candidates = set().union(
            *(output_indices_by_word.get(word, set()) for word in source_tokens)
        )
        ranked_candidates = sorted(
            candidates,
            key=lambda output_index: (
                -len(source_tokens & output_residual_word_sets[output_index]),
                output_index,
            ),
        )
        if len(ranked_candidates) > maximum_candidate_outputs:
            ranked_candidates = ranked_candidates[:maximum_candidate_outputs]
            if alignment_status is not None:
                alignment_status["candidate_scan_truncated"] = True
        for output_index in ranked_candidates:
            anchor_owner = anchor_source_by_output.get(output_index)
            if anchor_owner == block_index:
                continue
            residuals = _untranslated_english_fragments(
                block, output_candidate_blocks[output_index]
            )
            if not residuals:
                continue
            if anchor_owner is not None:
                alignment.unverified.update((block_index, anchor_owner))
                if alignment_status is not None:
                    alignment_status.update(
                        alignment_unverified=True,
                        unverified_source_block_indices=sorted(alignment.unverified),
                        unverified_output_block_indices=sorted(
                            set(alignment_status.get("unverified_output_block_indices", []))
                            | {output_index}
                        ),
                    )
                continue
            excerpt = max(residuals, key=lambda item: (len(item.split()), len(item)))
            source_words = residual_words(block)
            first_word = excerpt.split()[0].casefold()
            word_offset = next(
                (index for index, word in enumerate(source_words) if word == first_word),
                0,
            )
            return max(len(excerpt.split()), 1), excerpt, block_index, word_offset

    for block_index, block, word_count in prose.section_heading_blocks:
        local_output = without_other_retained_titles(block_index, output_for_source(block_index))
        heading_stream = folded_word_stream(block)
        output_stream = folded_word_stream(local_output)
        if heading_stream and heading_stream in output_stream:
            return max(word_count, 1), plain_text(block).strip(), block_index, 0
    for block_index, block, word_count in prose.titlecase_prose_blocks:
        local_output = without_other_retained_titles(block_index, output_for_source(block_index))
        source_stream = folded_word_stream(block)
        output_stream = folded_word_stream(local_output)
        if source_stream and source_stream in output_stream:
            return max(word_count, 1), plain_text(block).strip(), block_index, 0
    for block_index, block, _word_count in prose.short_translatable_blocks:
        residuals = _untranslated_english_fragments(block, prose_output_for_source(block_index))
        if residuals:
            excerpt = max(residuals, key=lambda item: (len(item.split()), len(item)))
            source_words = residual_words(block)
            first_word = excerpt.split()[0].casefold()
            word_offset = next(
                (index for index, word in enumerate(source_words) if word == first_word),
                0,
            )
            return max(len(excerpt.split()), 1), excerpt, block_index, word_offset

    for joined, position in prose.short_runs.items():
        block_index = position[0]
        normalized = unicodedata.normalize(
            "NFKC", comparison_surface(output_for_source(block_index))
        )
        normalized = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>|`[^`\n]+`", " ", normalized)
        normalized = strip_urls(normalized)
        output_stream = "".join(word.casefold() for word in re.findall(r"[A-Za-z]+", normalized))
        if joined not in output_stream:
            continue
        # This older glued-word fallback is useful when extraction collapses
        # a short source sentence into one token. Keep the source-backed phrase
        # local so an unrelated title elsewhere on the page cannot trigger it.
        residuals = _untranslated_english_fragments(
            source_blocks[block_index], prose_output_for_source(block_index)
        )
        if residuals:
            excerpt = max(residuals, key=lambda item: (len(item.split()), len(item)))
            first_word = excerpt.split()[0].casefold()
            source_words = residual_words(source_blocks[block_index])
            word_offset = next(
                (index for index, word in enumerate(source_words) if word == first_word),
                position[1],
            )
            return max(len(excerpt.split()), 1), excerpt, block_index, word_offset

    for source_index, source_block in enumerate(source_blocks):
        source_windows = prose.windows.get(source_index, {})
        source_residuals = prose.residual_words.get(source_index, {})
        if not source_windows and not source_residuals:
            continue
        if source_residuals:
            residuals = set(
                _untranslated_english_fragments(source_block, prose_output_for_source(source_index))
            )
            for word, word_offset in source_residuals.items():
                if word in residuals:
                    return 1, word, source_index, word_offset
        output_windows = output_windows_for_source(source_index)
        for window, word_offset in source_windows.items():
            if window in output_windows:
                return minimum_words, " ".join(window), source_index, word_offset
    for block_index, block, word_count in prose.phrase_blocks:
        if word_count < minimum_words:
            continue
        residuals = _untranslated_english_fragments(block, prose_output_for_source(block_index))
        if residuals:
            excerpt = max(residuals, key=lambda item: (len(item.split()), len(item)))
            source_words = residual_words(block)
            first_word = excerpt.split()[0].casefold()
            word_offset = next(
                (index for index, word in enumerate(source_words) if word == first_word),
                0,
            )
            return max(len(excerpt.split()), 1), excerpt, block_index, word_offset
    return 0, "", -1, -1
