"""Detect untranslated English prose, source echoes and ungrounded terminology."""

import re
from bisect import bisect_left
from collections.abc import Iterator

from scisvc.quality.english_tokens import (
    glued_words,
    lowercase_runs,
    prose_words,
    titlecase_runs,
    titlecase_text,
    visible_words,
)
from scisvc.quality.names import without_retained_labels
from scisvc.quality.phrases import (
    _ADJECTIVE_SUFFIXES,
    _COPULA_WORDS,
    _RESIDUAL_JOINERS,
    _best_joined_source_phrase,
    _bounded_titlecase_phrases,
    _han_is_near_output_phrase,
    _is_natural_title_case_prose,
    _maximal_source_phrase_leaves,
    _source_predicate_tails,
    _without_literal_source_values,
    _without_valid_parenthetical_glosses,
)
from scisvc.quality.rich_text import flatten_rich_text
from scisvc.text_normalization import comparison_surface
from scisvc.text_shape import (
    CODE_PATTERN,
    FORMULA_PATTERN,
    LAYOUT_TOKEN_PATTERN,
    MARKER_PATTERN,
    RICH_TAG_PATTERN,
    TEMPLATE_FIELD_PATTERN,
    URL_PATTERN,
)
from scisvc.vocabulary import FUNCTION_WORDS, RESIDUAL_ENGLISH_WORDS


def _prose_windows(words: list[str]) -> Iterator[tuple[str, ...]]:
    for start in range(len(words)):
        for end in range(start + 4, min(len(words), start + 12) + 1):
            window = tuple(words[start:end])
            if "" in window:  # Protected values and retained names break a phrase.
                break
            yield window


def _untranslated_english_fragments(
    source: str, translated: str, literal_values: list[str] | None = None
) -> list[str]:
    # Both sides read as comparison surfaces before any word
    # extraction: a retained name whose accented glyph extraction
    # detached or hid behind a placeholder is one title-case word,
    # not the lowercase prose fragments its pieces resemble.
    translated = comparison_surface(without_retained_labels(source, translated))
    if not re.search(r"[A-Za-z]", translated):
        return []
    source = comparison_surface(source)
    translated = _without_literal_source_values(source, translated, literal_values)
    translated = _without_valid_parenthetical_glosses(source, translated)
    translated = TEMPLATE_FIELD_PATTERN.sub(" ", translated)

    source_words = prose_words(source)
    output_words = prose_words(translated)
    source_title_text = titlecase_text(source)
    source_visible_words = list(re.finditer(r"[A-Za-z]+", source_title_text))
    source_is_all_title_case = bool(source_visible_words) and all(
        match.group()[0].isupper() and (match.group()[1:].islower() or match.group().isupper())
        for match in source_visible_words
    )
    source_is_natural_title_case_prose = _is_natural_title_case_prose(source_title_text)
    # Preserve retained multiword proper names and titles. Exact title-case
    # runs embedded in sentence-case source are evidence of names or titles.
    # A whole all-title-case source is not evidence by itself: it may be
    # ordinary prose whose words were capitalized by a copied title style.
    output_title_runs = titlecase_runs(translated)
    output_visible_words = [
        match.group().casefold() for match in re.finditer(r"[A-Za-z]+", titlecase_text(translated))
    ]

    source_lower_runs = lowercase_runs(source_title_text)
    # A code/comment delimiter marks its left side as pseudocode, not
    # natural-language phrase evidence. Function calls are likewise removed
    # before looking for source-backed two-word prose remnants.
    source_pair_text = (
        source_title_text.rsplit("//", 1)[-1] if "//" in source_title_text else source_title_text
    )
    source_pair_text = re.sub(r"\b[A-Za-z_]\w*\s*\([^)]*\)", " ", source_pair_text)
    source_pair_runs = (
        source_lower_runs
        if source_pair_text == source_title_text
        else lowercase_runs(source_pair_text)
    )
    source_titlecase_prose_runs = (
        titlecase_runs(source_pair_text) if source_is_natural_title_case_prose else []
    )

    source_title_phrases = set()
    if not source_is_all_title_case:
        for source_run, _positions in titlecase_runs(source):
            source_title_phrases.update(_bounded_titlecase_phrases(source_run))

    def phrase_positions(words: list[str]) -> dict[tuple[str, ...], list[int]]:
        positions: dict[tuple[str, ...], list[int]] = {}
        for start in range(len(words)):
            for end in range(start + 2, min(len(words), start + 12) + 1):
                positions.setdefault(tuple(words[start:end]), []).append(start)
        return positions

    output_word_positions = phrase_positions(output_words)
    output_visible_positions = phrase_positions(output_visible_words)
    output_title_positions: dict[tuple[str, ...], list[int]] = {}
    for run, run_positions in output_title_runs:
        for start in range(len(run)):
            for end in range(start + 2, min(len(run), start + 12) + 1):
                output_title_positions.setdefault(run[start:end], []).append(run_positions[start])
    output_starts = {
        title: output_word_positions[title]
        for title in source_title_phrases
        if title in output_title_positions and title in output_word_positions
    }
    masked_start_lengths: dict[int, int] = {}
    for source_title, candidates in output_starts.items():
        visible_occurrences = output_visible_positions.get(source_title, [])
        for target_position in output_title_positions[source_title]:
            occurrence = bisect_left(visible_occurrences, target_position)
            if occurrence < len(candidates):
                start = candidates[occurrence]
                masked_start_lengths[start] = max(
                    len(source_title),
                    masked_start_lengths.get(start, 0),
                )
    for start, title_length in masked_start_lengths.items():
        output_words[start : start + title_length] = [""] * title_length
    source_set = set(source_words)
    output_set = {word for word in output_words if word}

    def joined_words(words: list[str], surface: str) -> set[str]:
        # PDF can split a single word between font runs. Tokenization
        # alone would also fuse unrelated operands across operators and
        # punctuation, or across a complete Chinese clause.
        pairs = {
            (a, b)
            for a, b in zip(words, words[1:], strict=False)
            if a and b and a + b in RESIDUAL_ENGLISH_WORDS
        }
        if not pairs:
            return set()
        flat = flatten_rich_text(surface).casefold()
        return {a + b for a, b in pairs if re.search(rf"(?<![a-z]){a}\s+{b}(?![a-z])", flat)}

    source_joined = joined_words(source_words, source)
    output_joined = joined_words(output_words, translated)
    fragments = set(
        RESIDUAL_ENGLISH_WORDS
        & (
            (source_set & output_set)
            | (source_joined & output_set)
            | (output_joined & source_set)
            | (source_joined & output_joined)
        )
    )

    output_title_phrases = {phrase for phrase in output_title_positions if len(phrase) >= 3}
    for source_run in source_lower_runs:
        for start in range(len(source_run)):
            for end in range(start + 3, min(len(source_run), start + 12) + 1):
                phrase = source_run[start:end]
                if phrase not in output_title_phrases:
                    continue
                content_words = [word for word in phrase if word not in FUNCTION_WORDS]
                if len(content_words) >= 2 and sum(len(word) for word in content_words) >= 8:
                    fragments.add(" ".join(phrase))
    # A name can be capitalized in prose and lowercased as a literal
    # command or environment name. Its neighbour alone cannot prove that
    # two words of ordinary prose were left untranslated.
    acronyms = {word.lower() for word in re.findall(r"\b[A-Z]{2,}\b", source_title_text)}
    for source_run in source_pair_runs:
        for start in range(len(source_run) - 1):
            phrase = source_run[start : start + 2]
            # A single function word can link the same two content words.
            # Require uninterrupted lowercase running prose. Leave glosses
            # and identifiers to their own checks.
            linked = phrase[1] in FUNCTION_WORDS and start + 2 < len(source_run)
            if linked:
                phrase = source_run[start : start + 3]
            content_words = [
                word for word in phrase if word not in FUNCTION_WORDS and word not in acronyms
            ]
            if (
                len(content_words) == 2
                and sum(len(word) for word in content_words) >= 8
                and phrase in output_word_positions
                and (
                    not linked
                    or re.search(
                        r"(?<![A-Za-z0-9_(（-])" + r"\s+".join(phrase) + r"(?![A-Za-z0-9_)）-])",
                        translated,
                    )
                )
            ):
                # A short unchanged phrase need not contain one of the
                # common-residue words: two source-backed content words
                # in ordinary lowercase prose are sufficient evidence.
                fragments.add(" ".join(phrase))
    for source_run in source_lower_runs:
        for index, word in enumerate(source_run):
            if (
                len(word) >= 6
                and word.endswith("ly")
                and 0 < index < len(source_run) - 1
                and source_run[index - 1] in _COPULA_WORDS
                and source_run[index + 1].endswith(_ADJECTIVE_SUFFIXES)
                and word in output_set
            ):
                fragments.add(word)
    for predicate_tail in _source_predicate_tails(source_words):
        if predicate_tail in output_word_positions and _han_is_near_output_phrase(
            translated, predicate_tail
        ):
            fragments.add(" ".join(predicate_tail))
    for source_run, _positions in source_titlecase_prose_runs:
        for start in range(len(source_run) - 1):
            phrase = source_run[start : start + 2]
            content_words = [word for word in phrase if word not in FUNCTION_WORDS]
            if (
                len(content_words) == 2
                and sum(len(word) for word in content_words) >= 8
                and phrase in output_word_positions
            ):
                fragments.add(" ".join(phrase))

    # Layout extraction can glue a short connective to an ordinary word
    # ("andobserve") or split a word such as "at" into adjacent glyphs.
    for token in output_set - source_set:
        if len(token) > 32:
            continue
        for boundary in range(2, len(token) - 1):
            left, right = token[:boundary], token[boundary:]
            if (
                left in source_set
                and right in source_set
                and (
                    left in _RESIDUAL_JOINERS
                    and right in RESIDUAL_ENGLISH_WORDS
                    or right in _RESIDUAL_JOINERS
                    and left in RESIDUAL_ENGLISH_WORDS
                )
            ):
                fragments.add(f"{left} {right}")
                break

    # A run-on PDF span can collapse a whole unchanged clause into one
    # extracted token ("Toderiveaboundoftheobjectivegap"). Match only a
    # contiguous source phrase with several words, ordinary function words,
    # and enough content to distinguish it from names or identifiers.
    run_ons = {token for token in output_set - source_set if 8 <= len(token) <= 128}
    output_phrases = set(_prose_windows(output_words))
    if not source_is_all_title_case and (run_ons or output_phrases):
        matched = set()
        joined: dict[str, str] = {}
        for window in _prose_windows(source_words):
            if not run_ons and window not in output_phrases:
                continue
            if not any(word in FUNCTION_WORDS for word in window):
                continue
            if sum(len(word) >= 4 and word not in FUNCTION_WORDS for word in window) < 2:
                continue
            phrase = " ".join(window)
            if window in output_phrases:
                matched.add(phrase)
            if run_ons:
                joined["".join(window)] = phrase
        for token in run_ons:
            if joined and (phrase := _best_joined_source_phrase(token, joined)):
                matched.add(phrase)
        fragments.update(_maximal_source_phrase_leaves(matched))

    split_source_words = visible_words(source)
    if (
        len(split_source_words) == 2
        and (split_residual := "".join(split_source_words)) in RESIDUAL_ENGLISH_WORDS
        and set(split_source_words) & set(visible_words(translated))
    ):
        # If a layout-split word was translated only in part, retain the
        # failure signal. For example, "a t" -> "一个 t" is not complete.
        fragments.add(split_residual)

    source_word_set = {
        word.casefold()
        for variant in (flatten_rich_text(source), RICH_TAG_PATTERN.sub("", source))
        for word in re.findall(r"[A-Za-z]+", variant)
    }
    fragments.update(glued_words(translated, strip_glosses=True) & source_word_set)
    return sorted(fragments)


def _repeated_cjk_term_before_enumeration(source: str, translated: str) -> str | None:
    """Catch a duplicated translated term before a numbered assumptions list.

    Character-level reduplication ("慢慢", "看看") is valid Chinese and does
    not match this multi-character-term pattern. The enumeration context is
    an additional guard against rejecting ordinary Chinese repetition.
    """
    clean_source = flatten_rich_text(source)
    clean_source = MARKER_PATTERN.sub(" ", clean_source)
    clean_source = LAYOUT_TOKEN_PATTERN.sub(" ", clean_source)
    clean_output = flatten_rich_text(translated)
    clean_output = MARKER_PATTERN.sub(" ", clean_output)
    clean_output = LAYOUT_TOKEN_PATTERN.sub(" ", clean_output)
    pattern = re.compile(
        r"(?P<term>[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]{2,})\s*"
        r"(?P=term)(?=\s*[0-9一二三四五六七八九十]+[、，,])"
    )
    for match in pattern.finditer(clean_output):
        term = match.group("term")
        if len(set(term)) < 2:
            continue
        if any(
            source_match.group("term") == term for source_match in pattern.finditer(clean_source)
        ):
            continue
        return term
    return None


def _unexpected_english_tokens(source: str, translated: str) -> list[str]:
    """Catch English words invented in Chinese output without rejecting retained source terms.

    Number is not identity: a translation that writes the singular of
    a source plural (or the reverse) retained the term, it did not
    invent prose -- "大语言模型（LLM）" for a source that only spells
    "LLMs" cost a repair round on a real abstract, and the repair
    itself could fail the whole field. Both sides therefore compare
    by a light singular form; genuinely new words still differ.
    """

    def singular(word: str) -> str:
        # Recognize the lowercase plural suffix before case folding.
        # LMs can appear as LM in Chinese, while LMS is a different acronym.
        if word.endswith("s") and word[:-1].isupper():
            return word[:-1].casefold()
        word = word.casefold()
        if len(word) > 4 and word.endswith("ies"):
            return word[:-3] + "y"
        if len(word) > 4 and word.endswith(("sses", "xes", "zes", "ches", "shes")):
            return word[:-2]
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            return word[:-1]
        return word

    def prose_tokens(text: str) -> set[str]:
        # No protect() here: it masks identifiers by surrounding
        # context, so the same retained name (HIDDENBENCH) was masked
        # in the English source but not inside Chinese prose, and the
        # comparison then reported it as invented. Markers are
        # stripped directly; both sides count the same words.
        text = flatten_rich_text(text)
        text = CODE_PATTERN.sub(" ", text)
        text = URL_PATTERN.sub(" ", text)
        text = FORMULA_PATTERN.sub(" ", text)
        text = RICH_TAG_PATTERN.sub(" ", text)
        text = MARKER_PATTERN.sub(" ", text)
        return set(re.findall(r"[A-Za-z]{2,}", text))

    source_forms = {singular(word) for word in prose_tokens(source)}
    return sorted(
        {word.casefold() for word in prose_tokens(translated) if singular(word) not in source_forms}
    )
