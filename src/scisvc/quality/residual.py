"""Detect untranslated English prose, source echoes and ungrounded terminology."""

import re
from bisect import bisect_left

from scisvc.protection import protect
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
    _without_literal_quoted_values,
    _without_valid_parenthetical_glosses,
)
from scisvc.quality.rich_text import flatten_rich_text
from scisvc.text_normalization import comparison_surface
from scisvc.text_shape import (
    CODE_PATTERN,
    FORMULA_PATTERN,
    MARKER_PATTERN,
    URL_PATTERN,
    glued_prose_spans,
)
from scisvc.vocabulary import FUNCTION_WORDS, RESIDUAL_ENGLISH_WORDS


def _untranslated_english_fragments(
    source: str, translated: str, literal_values: list[str] | None = None
) -> list[str]:
    # Both sides read as comparison surfaces before any word
    # extraction: a retained name whose accented glyph extraction
    # detached or hid behind a placeholder is one title-case word,
    # not the lowercase prose fragments its pieces resemble.
    source = comparison_surface(source)
    translated = comparison_surface(translated)
    translated = _without_literal_quoted_values(source, translated, literal_values)
    translated = _without_valid_parenthetical_glosses(source, translated)

    def titlecase_text(text: str) -> str:
        text = flatten_rich_text(text)
        text = CODE_PATTERN.sub(" ", text)
        text = URL_PATTERN.sub(" ", text)
        text = FORMULA_PATTERN.sub(" ", text)
        text = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", text)
        return MARKER_PATTERN.sub(" ", text)

    def prose_words(text: str) -> list[str]:
        text = flatten_rich_text(text)
        protected, _ = protect(text)
        protected = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>", " ", protected, flags=re.IGNORECASE)
        protected = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", protected)
        # The marker seed is random; its letters must not enter the
        # word set, or residue detection varies between runs. An
        # empty sentinel keeps marker adjacency semantics stable
        # without creating a word both sides can match on.
        words = []
        for segment in MARKER_PATTERN.split(protected):
            words.extend(word.casefold() for word in re.findall(r"[A-Za-z]+", segment))
            words.append("")
        words.pop()
        ordinary = flatten_rich_text(text)
        ordinary = CODE_PATTERN.sub(" ", ordinary)
        ordinary = URL_PATTERN.sub(" ", ordinary)
        ordinary = FORMULA_PATTERN.sub(" ", ordinary)
        ordinary = re.sub(r"<[^>]*>", " ", ordinary)
        words.extend(
            word
            for word in RESIDUAL_ENGLISH_WORDS
            if re.search(
                rf"(?<![A-Za-z]){re.escape(word)}\s*\d+[A-Za-z]?(?![A-Za-z])",
                ordinary,
                re.IGNORECASE,
            )
        )
        return words

    def titlecase_runs(text: str) -> list[tuple[tuple[str, ...], tuple[int, ...]]]:
        text = titlecase_text(text)
        runs: list[tuple[tuple[str, ...], tuple[int, ...]]] = []
        current: list[str] = []
        current_positions: list[int] = []

        def flush() -> None:
            if len(current) >= 2 and any(item not in FUNCTION_WORDS for item in current):
                runs.append((tuple(current), tuple(current_positions)))
            current.clear()
            current_positions.clear()

        previous_end = 0
        for word_index, match in enumerate(re.finditer(r"[A-Za-z]+", text)):
            if current and re.search(r"[,;:!?。，；：]", text[previous_end : match.start()]):
                flush()
            word = match.group()
            if word[0].isupper() and word[1:].islower():
                current.append(word.casefold())
                current_positions.append(word_index)
            else:
                flush()
            previous_end = match.end()
        flush()
        return runs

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

    # A translator can leave a sentence fragment in English while
    # title-casing it ("... predicts graph labels accurately"). It is not
    # a retained title when every corresponding source word was ordinary
    # lowercase prose. Keep this check phrase-based instead of extending
    # the short-residue vocabulary with individual content words.
    def lowercase_runs(text: str) -> list[tuple[str, ...]]:
        runs: list[tuple[str, ...]] = []
        current: list[str] = []
        previous_end = 0
        for match in re.finditer(r"[A-Za-z]+", text):
            if current and re.search(
                r"[.!?;:,，。；：_=←<>±×÷/^ˆ+*()\[\]{}\-‐‑–—]",
                text[previous_end : match.start()],
            ):
                runs.append(tuple(current))
                current.clear()
            word = match.group()
            if word.islower():
                current.append(word.casefold())
            elif current:
                runs.append(tuple(current))
                current.clear()
            previous_end = match.end()
        if current:
            runs.append(tuple(current))
        return runs

    source_lower_runs = lowercase_runs(source_title_text)
    # A code/comment delimiter marks its left side as pseudocode, not
    # natural-language phrase evidence. Function calls are likewise removed
    # before looking for source-backed two-word prose remnants.
    source_pair_text = (
        source_title_text.rsplit("//", 1)[-1] if "//" in source_title_text else source_title_text
    )
    source_pair_text = re.sub(r"\b[A-Za-z_]\w*\s*\([^)]*\)", " ", source_pair_text)
    source_pair_runs = lowercase_runs(source_pair_text)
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

    def joined_words(words: list[str]) -> set[str]:
        return {
            left + right for left, right in zip(words, words[1:], strict=False) if left and right
        }

    source_joined = joined_words(source_words)
    output_joined = joined_words(output_words)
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
                content_words = [word for word in phrase if word not in FUNCTION_WORDS]
                if (
                    phrase in output_title_phrases
                    and len(content_words) >= 2
                    and sum(len(word) for word in content_words) >= 8
                ):
                    fragments.add(" ".join(phrase))
    for source_run in source_pair_runs:
        for start in range(len(source_run) - 1):
            phrase = source_run[start : start + 2]
            content_words = [word for word in phrase if word not in FUNCTION_WORDS]
            if (
                len(content_words) == 2
                and sum(len(word) for word in content_words) >= 8
                and phrase in output_word_positions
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
    for left, right in zip(output_words, output_words[1:], strict=False):
        if not left or not right:
            continue
        joined = left + right
        if joined in RESIDUAL_ENGLISH_WORDS and joined in source_set:
            fragments.add(joined)

    # A run-on PDF span can collapse a whole unchanged clause into one
    # extracted token ("Toderiveaboundoftheobjectivegap"). Match only a
    # contiguous source phrase with several words, ordinary function words,
    # and enough content to distinguish it from names or identifiers.
    source_prose_windows: dict[tuple[str, ...], str] = {}
    joined_source_prose: dict[str, str] = {}
    for start in range(len(source_words)):
        for end in range(start + 4, min(len(source_words), start + 12) + 1):
            window = tuple(source_words[start:end])
            if "" in window:
                continue
            joined = "".join(window)
            if (
                len(joined) < 8
                or not any(word in FUNCTION_WORDS for word in window)
                or sum(len(word) >= 4 and word not in FUNCTION_WORDS for word in window) < 2
            ):
                continue
            phrase = " ".join(window)
            source_prose_windows[window] = phrase
            joined_source_prose[joined] = phrase
    if source_prose_windows and not source_is_all_title_case:
        matched_source_phrases = set()
        for start in range(len(output_words)):
            for end in range(start + 4, min(len(output_words), start + 12) + 1):
                window = tuple(output_words[start:end])
                if phrase := source_prose_windows.get(window):
                    matched_source_phrases.add(phrase)
        for token in output_set - source_set:
            if len(token) > 128:
                continue
            if phrase := _best_joined_source_phrase(token, joined_source_prose):
                matched_source_phrases.add(phrase)

        fragments.update(_maximal_source_phrase_leaves(matched_source_phrases))

    def visible_words(text: str) -> list[str]:
        text = CODE_PATTERN.sub(" ", text)
        text = URL_PATTERN.sub(" ", text)
        text = FORMULA_PATTERN.sub(" ", text)
        text = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", text)
        text = MARKER_PATTERN.sub(" ", text)
        return [word.casefold() for word in re.findall(r"[A-Za-z]+", text)]

    split_source_words = visible_words(source)
    if (
        len(split_source_words) == 2
        and (split_residual := "".join(split_source_words)) in RESIDUAL_ENGLISH_WORDS
        and set(split_source_words) & set(visible_words(translated))
    ):
        # If a layout-split word was translated only in part, retain the
        # failure signal. For example, "a t" -> "一个 t" is not complete.
        fragments.add(split_residual)

    # Prose glued onto a value ("to1", "The10,000", "L2-regularized")
    # is scanned on the raw text, never through protect(): deciding
    # visibility with the same span judgment that hid the word from
    # the model made protection and this check blind in exactly the
    # same places. Morphology alone (text_shape) proves these words
    # are prose, so one surviving in the output, backed by the same
    # word in the source, is residue however it was protected. Both
    # the flattened text and the tag-joined text are scanned, since
    # a style boundary can hide the weld from either reading alone.
    def glued_words(text: str, *, strip_glosses: bool = False) -> set[str]:
        variants = {flatten_rich_text(text), re.sub(r"<[^>]*>", "", text)}
        words: set[str] = set()
        for variant in variants:
            variant = CODE_PATTERN.sub(" ", variant)
            variant = URL_PATTERN.sub(" ", variant)
            variant = FORMULA_PATTERN.sub(" ", variant)
            variant = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", variant)
            variant = MARKER_PATTERN.sub(" ", variant)
            if strip_glosses:
                # A parenthetical English gloss directly after Han
                # ("正则化（L2-regularized）") is retained terminology,
                # the same allowance multiword glosses already get.
                variant = re.sub(
                    r"(?<=[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff])\s*[（(][^()（）]*[)）]",
                    " ",
                    variant,
                )
            words.update(variant[start:end].casefold() for start, end in glued_prose_spans(variant))
        return words

    source_word_set = {
        word.casefold()
        for variant in (flatten_rich_text(source), re.sub(r"<[^>]*>", "", source))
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
    clean_source = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", clean_source)
    clean_output = flatten_rich_text(translated)
    clean_output = MARKER_PATTERN.sub(" ", clean_output)
    clean_output = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", clean_output)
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
        text = re.sub(r"<[^>]*>", " ", text)
        text = MARKER_PATTERN.sub(" ", text)
        return {word.casefold() for word in re.findall(r"[A-Za-z]{2,}", text)}

    source_forms = {singular(word) for word in prose_tokens(source)}
    return sorted(word for word in prose_tokens(translated) if singular(word) not in source_forms)
