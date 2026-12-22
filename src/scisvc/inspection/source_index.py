"""Index source prose and retained labels once for each rendered page."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from scisvc.classification.citations import is_acm_citation
from scisvc.classification.decision import _is_section_heading, classify_row
from scisvc.classification.surface import (
    plain_text,
)
from scisvc.inspection.annotations import _formula_annotation_lines
from scisvc.inspection.words import _english_words, _label_windows
from scisvc.quality.phrases import _is_natural_title_case_prose
from scisvc.text_normalization import comparison_surface
from scisvc.text_shape import MARKER_PATTERN, strip_urls
from scisvc.vocabulary import FUNCTION_WORDS, RESIDUAL_ENGLISH_WORDS


def folded_word_stream(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", comparison_surface(text))
    return "".join(word.casefold() for word in re.findall(r"[A-Za-z0-9]+", normalized))


def residual_words(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", comparison_surface(text))
    normalized = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>|`[^`\n]+`", " ", normalized)
    normalized = strip_urls(normalized)
    normalized = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", normalized)
    normalized = MARKER_PATTERN.sub(" ", normalized)
    return [
        match.group().casefold()
        for match in re.finditer(r"[A-Za-z]+", normalized)
        if not match.group().isupper()
    ]


@dataclass(slots=True)
class SourceIndex:
    windows: dict[int, dict[tuple[str, ...], int]]
    short_runs: dict[str, tuple[int, int, int, str]]
    residual_words: dict[int, dict[str, int]]
    short_translatable_blocks: list[tuple[int, str, int]]
    phrase_blocks: list[tuple[int, str, int]]
    section_heading_blocks: list[tuple[int, str, int]]
    titlecase_prose_blocks: list[tuple[int, str, int]]
    translatable_blocks: set[int]
    retained_word_signatures: set[tuple[str, ...]]
    untracked_label_word_counts: dict[int, Counter[str]]


def index_source(
    source_blocks: list[str],
    minimum_words: int,
    retained_texts: Iterable[str | tuple[str, ...]],
    reference_blocks: set[int] | frozenset[int],
) -> SourceIndex | None:
    # Returns (unchanged_words, excerpt, source_block_index,
    # window_word_offset). The excerpt stays in memory for offline
    # diagnosis; metrics carry only the structural position, never
    # paper text, so a final-check failure remains locatable after
    # the task workspace is cleaned up.
    # Word windows from rows retained in the source language by policy
    # (the bibliography above all) are exempt: PyMuPDF splits each
    # reference entry into author and body blocks, so no single block
    # carries retention evidence, yet the entry legitimately stays
    # English. Prose that no retained row covers still counts.
    # Exemption by 6-word overlap, not exact 10-word equality: block
    # fragments start mid-name ("ning, and Quoc Le...") where the
    # retained row has the whole surname, and accent debris differs
    # between the retained row and the PDF block ("Rücklé" extracts
    # as "ckl" in one and "uckl" in the other), so exact windows
    # differ at the edges and around the debris while the interior
    # is identical reference text. Six consecutive retained words
    # inside a 10-word unchanged window is still reference text,
    # not prose the tracking gate left unaccounted for.
    exempt_span = max(4, minimum_words - 4)
    exempt_windows = set()
    # Retained rows glue words together ("Proceedingsof",
    # "frameworkfor") where the PDF block keeps them apart, so word
    # windows diverge while the character stream stays identical over
    # long runs. A 28-character shared run is reference text, not
    # coincidentally shared prose. Index every 28-character substring
    # of the retained streams once: a shared run of at least 28
    # characters exists exactly when one of the window's own
    # 28-character substrings is in the index. Comparing each window
    # against each retained stream with SequenceMatcher instead made
    # final validation quadratic in retained text (a full-paper
    # bibliography cost tens of seconds per output PDF after the
    # engine had already finished).
    retained_runs: set[str] = set()
    retained_word_signatures: set[tuple[str, ...]] = set()
    for row in retained_texts:
        variants = row if isinstance(row, tuple) else (str(row),)
        for text in variants:
            words = _english_words(str(text), retained=True)
            if words:
                retained_word_signatures.add(tuple(words))
            stream = "".join(words)
            retained_runs.update(
                stream[index : index + 28] for index in range(max(0, len(stream) - 27))
            )
            exempt_windows.update(
                tuple(words[index : index + exempt_span])
                for index in range(max(0, len(words) - exempt_span + 1))
            )

    retained_cache: dict[tuple[str, ...], bool] = {}

    def _retained(window: tuple[str, ...]) -> bool:
        cached = retained_cache.get(window)
        if cached is not None:
            return cached
        result = any(
            window[offset : offset + exempt_span] in exempt_windows
            for offset in range(minimum_words - exempt_span + 1)
        )
        if not result and retained_runs:
            stream = "".join(window)
            result = any(
                stream[index : index + 28] in retained_runs
                for index in range(max(0, len(stream) - 27))
            )
        retained_cache[window] = result
        return result

    untracked_label_word_counts: dict[int, Counter[str]] = {}
    for block_index, block in enumerate(source_blocks):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 5 or any(
            len(line) > 40 or len(_english_words(line)) > 5 or re.search(r"[.!?;]", line)
            for line in lines
        ):
            continue
        row_counts: Counter[str] = Counter()
        for line in lines:
            classification = classify_row(line, "fallback_line")
            if classification.evidence and not classification.should_translate:
                row_counts.update(_english_words(line, retained=True))
        if row_counts:
            untracked_label_word_counts[block_index] = row_counts

    source_windows_by_block: dict[int, dict[tuple[str, ...], int]] = {}
    short_source_runs: dict[str, tuple[int, int, int, str]] = {}
    residual_source_words_by_block: dict[int, dict[str, int]] = {}
    short_translatable_blocks: list[tuple[int, str, int]] = []
    phrase_source_blocks: list[tuple[int, str, int]] = []
    section_heading_blocks: list[tuple[int, str, int]] = []
    titlecase_prose_blocks: list[tuple[int, str, int]] = []
    translatable_source_blocks: set[int] = set()
    for block_index, block in enumerate(source_blocks):
        if block_index in reference_blocks or is_acm_citation(block):
            continue
        # Pseudocode/algorithm blocks stay in the source language by
        # policy; their comments are not untranslated prose. A code
        # listing split by extraction into a block whose every line
        # carries retention evidence (DPO p.20: a wrapped assignment
        # whose continuation line starts with "=") is the same policy
        # case, judged by the same per-line classification that routes
        # translation rows -- not by counting assignment-shaped lines,
        # which the wrap defeats. Formula brace annotations are
        # retained for the same structural reason and reported through
        # possible_untranslated_pages instead of failing here.
        code_lines = sum(
            1
            for line in block.splitlines()
            if line.lstrip().startswith("#") or re.search(r"[A-Za-z_]\w*\s*=|\w+\([^)]*\)", line)
        )
        block_lines = [line.strip() for line in block.splitlines() if line.strip()]
        line_classes = [classify_row(line) for line in block_lines]
        if (
            code_lines >= 2
            or _formula_annotation_lines(block)
            or (
                # Positive retention evidence on every line, anchored
                # by at least one line classified as code: a wrapped
                # listing, not a stack of short fragments that merely
                # lack prose evidence individually.
                line_classes
                and all(item.preserve for item in line_classes)
                and any(item.evidence == "code" for item in line_classes)
            )
        ):
            continue
        # A block built only from retained rows (a figure axis
        # label, legend lines merged into one block) is retained
        # text, not untranslated prose: the retained-row exemption
        # must reach the short/phrase block paths below, not only
        # the long-window check, or a four-word axis label fails
        # the whole paper for staying English by policy.
        if retained_word_signatures and block_lines:
            line_signatures = [tuple(_english_words(line, retained=True)) for line in block_lines]
            if any(line_signatures) and all(
                not signature or signature in retained_word_signatures
                for signature in line_signatures
            ):
                continue
        labels = _label_windows(block, minimum_words)
        words = _english_words(block)
        translatable = classify_row(block).should_translate
        titlecase_prose = translatable and _is_natural_title_case_prose(block)
        if translatable:
            translatable_source_blocks.add(block_index)
            lowercase_source_words = sum(
                word.islower()
                for word in re.findall(r"[A-Za-z]+", plain_text(comparison_surface(block)))
            )
            if lowercase_source_words >= 2 or titlecase_prose:
                phrase_source_blocks.append((block_index, block, len(words)))
            if words and len(words) < minimum_words:
                short_translatable_blocks.append((block_index, block, len(words)))
            if _is_section_heading(plain_text(block)):
                section_heading_blocks.append((block_index, block, len(words)))
            if titlecase_prose:
                titlecase_prose_blocks.append((block_index, block, len(words)))
            for word_offset, word in enumerate(residual_words(block)):
                if word in RESIDUAL_ENGLISH_WORDS:
                    residual_source_words_by_block.setdefault(block_index, {}).setdefault(
                        word, word_offset
                    )
        if words and len(words) < minimum_words and translatable:
            normalized = unicodedata.normalize("NFKC", comparison_surface(block))
            normalized = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>|`[^`\n]+`", " ", normalized)
            normalized = strip_urls(normalized)
            normalized = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", normalized)
            normalized = MARKER_PATTERN.sub(" ", normalized)
            normalized = re.sub(
                r"\b[A-Z]\s*\[[^\]]*[\d=±−+*/^_∑∏∫<>][^\]]*\]",
                " ",
                normalized,
            )
            short_words = [word.casefold() for word in re.findall(r"[A-Za-z]+", normalized)]
            for start in range(len(short_words)):
                for end in range(start + 4, min(len(short_words), start + 12) + 1):
                    window = tuple(short_words[start:end])
                    joined = "".join(window)
                    content_words = [
                        word for word in window if len(word) >= 4 and word not in FUNCTION_WORDS
                    ]
                    if (
                        len(joined) < 8
                        or not any(word in FUNCTION_WORDS for word in window)
                        or len(content_words) < 2
                    ):
                        continue
                    label_words = tuple(word for word in window if len(word) >= 3)
                    if len(label_words) >= 4 and label_words in _label_windows(
                        block, len(label_words)
                    ):
                        continue
                    short_source_runs.setdefault(
                        joined,
                        (
                            block_index,
                            sum(len(word) >= 3 for word in short_words[:start]),
                            len(window),
                            " ".join(window),
                        ),
                    )
        for index in range(max(0, len(words) - minimum_words + 1)):
            window = tuple(words[index : index + minimum_words])
            if window in labels and not titlecase_prose:
                continue
            if (exempt_windows or retained_runs) and _retained(window):
                continue
            local_retained = untracked_label_word_counts.get(block_index, Counter())
            if not (Counter(window) - local_retained):
                continue
            source_windows_by_block.setdefault(block_index, {}).setdefault(window, index)
    if not source_windows_by_block and not short_source_runs and not residual_source_words_by_block:
        if (
            not short_translatable_blocks
            and not section_heading_blocks
            and not titlecase_prose_blocks
        ):
            return None

    return SourceIndex(
        source_windows_by_block,
        short_source_runs,
        residual_source_words_by_block,
        short_translatable_blocks,
        phrase_source_blocks,
        section_heading_blocks,
        titlecase_prose_blocks,
        translatable_source_blocks,
        retained_word_signatures,
        untracked_label_word_counts,
    )
