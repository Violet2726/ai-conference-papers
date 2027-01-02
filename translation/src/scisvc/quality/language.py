"""Estimate required Chinese content while crediting retained names and code."""

import re
import unicodedata
from collections import Counter
from math import ceil

from scisvc.protection import protect
from scisvc.quality.phrases import _is_natural_title_case_prose
from scisvc.text_normalization import comparison_surface
from scisvc.text_shape import (
    CAPTION_LAYOUTS,
    CAPTION_PREFIX,
    CODE_PATTERN,
    LAYOUT_TOKEN_PATTERN,
    MARKER_PATTERN,
    RICH_TAG_PATTERN,
    URL_PATTERN,
    is_uppercase_heading,
    uppercase_styled_ranges,
)
from scisvc.vocabulary import COMMON_HEADINGS, FUNCTION_WORDS


def _han_count(text: str) -> int:
    return sum("CJK UNIFIED IDEOGRAPH" in unicodedata.name(char, "") for char in text)


def _has_han(text: str) -> bool:
    return _han_count(text) > 0


_OPEN_PREDICATE = re.compile(
    r"(?:将|可[以能]?|能[够]?|须|需[要]?|应[当]?|请)\s*(?:在|于|从|通过|向)\s*$"
)
_STYLE = r"""<style id=['"](\d+)['"]>"""
_EMPTY_RUN = re.compile(_STYLE + r"\s*</style>")
_INLINE_RUN = re.compile(r"(?<=\w)\s*" + _STYLE + r"([^<>]*)</style>\s*(?=\w)")


def incomplete_clause(source: str, translated: str) -> bool:
    """A review signal, independent of lexical coverage and link presence."""
    # A pair can survive while the qualifier it surrounded disappears.
    # Only isolated emphasis inside running prose: adjacent style runs
    # often split one phrase. Never infer the missing words or retry.
    if "</style>" in translated:
        empty = set(_EMPTY_RUN.findall(translated))
        if empty and any(
            m[1] in empty and any(c.isalpha() for c in m[2]) for m in _INLINE_RUN.finditer(source)
        ):
            return True
    return prose_gap(source, translated) or unfinished_link(source, translated)


def prose_gap(source: str, translated: str) -> bool:
    """An added ellipsis between words, distinct from a series, formula or leader."""
    return (
        "…" in translated
        and "…" not in source
        and "..." not in source
        and re.search(r"[\u3400-\u9fff]\s*…+\s*[\u3400-\u9fff]", translated) is not None
    )


def unfinished_link(source: str, translated: str) -> bool:
    if not URL_PATTERN.search(source):
        return False
    # A modal and preposition followed by a link still need a verb.
    # Accept predicates on either side of a link, including after styling.
    text = RICH_TAG_PATTERN.sub("", translated)
    for url in URL_PATTERN.finditer(text):
        if _OPEN_PREDICATE.search(text[: url.start()]) and re.match(
            r"\s*([。；！？.!?;]|$)", text[url.end() :]
        ):
            return True
    return False


def source_was_echoed(source: str, translated: str) -> bool:
    translated = comparison_surface(translated)
    plain_translated = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>", " ", translated, flags=re.I)
    plain_translated = LAYOUT_TOKEN_PATTERN.sub(" ", plain_translated)
    output_words = re.findall(r"[A-Za-z]{3,}", plain_translated.casefold())
    # An echo requires at least 70% of at least three words.
    if len(output_words) < 3:
        return False
    protected, _ = protect(comparison_surface(source))
    plain_source = MARKER_PATTERN.sub(" ", protected)
    plain_source = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>", " ", plain_source, flags=re.I)
    plain_source = LAYOUT_TOKEN_PATTERN.sub(" ", plain_source)
    # Acronyms are already hidden behind markers, so uppercase words
    # still visible here are capital-typeset prose and count toward
    # an echo just like lowercase prose.
    source_words = [
        word.casefold()
        for word in re.findall(r"[A-Za-z]{3,}", plain_source)
        if word.islower() or word.isupper()
    ]
    if _is_natural_title_case_prose(plain_source, require_sentence_punctuation=True):
        source_words = [word.casefold() for word in re.findall(r"[A-Za-z]{3,}", plain_source)]
    if len(source_words) < 3:
        return False
    overlap = sum((Counter(source_words) & Counter(output_words)).values())
    return overlap / len(source_words) >= 0.7


def _repeated_segments(text: str) -> tuple[int, set[str]]:
    clean = MARKER_PATTERN.sub(" ", text)
    clean = LAYOUT_TOKEN_PATTERN.sub(" ", clean)
    segments = [
        re.sub(r"[^\w\u3400-\u9fff]+", "", part).casefold()
        for part in re.split(r"[。！？!?;；\n]+", clean)
    ]
    segments = [part for part in segments if len(part) >= 6]
    counts = Counter(segments)
    repeated = {part for part, count in counts.items() if count >= 2}
    return sum(len(part) * count for part, count in counts.items() if part in repeated), repeated


def _looks_like_repeated_placeholder(source: str, translated: str) -> bool:
    repeated_chars, repeated = _repeated_segments(translated)
    if not repeated:
        return False
    _source_repeated_chars, source_repeated = _repeated_segments(source)
    visible_chars = max(1, len(MARKER_PATTERN.sub("", translated)))
    return repeated_chars / visible_chars >= 0.35 and not repeated.issubset(source_repeated)


_SHORT_FUNCTION_WORDS = frozenset(
    {"the", "and", "for", "with", "from", "that", "this", "are", "was", "were", "not", "but"}
)


def _is_identifier_word(word: str) -> bool:
    if len(word) == 1 or word.isupper():
        return True
    if word.islower():
        # Short lowercase abbreviations (ppl, dev) only; ordinary prose
        # words and function words keep the row translatable.
        return len(word) <= 3 and word not in _SHORT_FUNCTION_WORDS
    # Mixed case with an internal capital (SQuAD, McCann, LeCun) is a
    # name or identifier; plain title case is prose.
    return any(char.isupper() for char in word[1:])


def _title_minimum(word_count: int, letters: int) -> int:
    """A lone word between protected names may be just one conjunction."""
    compact = min(5, word_count + 1) if word_count > 1 else word_count
    return max(compact, ceil(letters * 0.15))


def required_han_count(source: str, *, field: str = "paragraph", layout_label: str = "") -> int:
    # Resolve the printed locator before masking. Roman numerals, a
    # capitalized label or a panel suffix can otherwise change the count.
    caption = None
    if layout_label in CAPTION_LAYOUTS:
        visible = RICH_TAG_PATTERN.sub("", source).strip()
        if caption := CAPTION_PREFIX.match(visible):
            source = visible[caption.end() :].strip()
    protected_source, source_markers = protect(source)
    plain = MARKER_PATTERN.sub(" ", protected_source)
    plain = LAYOUT_TOKEN_PATTERN.sub(" ", plain)
    plain = CODE_PATTERN.sub(" ", plain)
    words = re.findall(r"[A-Za-z]+", plain)
    if caption:
        # Budget one character for the locator. Apply the same title
        # minimum to its description and count longer runs of lowercase
        # prose separately, since category names can remain in English.
        if not words:
            return 0
        title = _title_minimum(len(words), sum(map(len, words)))
        prose = sum(len(word) for word in words if word.islower())
        return 1 + max(title, ceil(prose / 5))
    heading = re.sub(r"^[\s\d.()]+|[\s\d.()]+$", "", plain).casefold()
    if heading in COMMON_HEADINGS:
        return 1
    # Capital-typeset prose ("AN IMAGE IS WORTH ...", "ABSTRACT",
    # "EXTENSIONS") is all-uppercase too, but its styled ranges hold
    # ordinary words; a table header's ranges are short acronyms
    # only. A numbered heading whose words are a name ("7.1 ADAMAX")
    # is heading-shaped without styled evidence: it reaches the
    # model, but no Han is demanded of a faithful unchanged name.
    styled_prose = any(
        len(word) >= 4
        for start, end in uppercase_styled_ranges(plain)
        for word in re.findall(r"[A-Za-z]+", plain[start:end])
    )
    uppercase_prose = is_uppercase_heading(source)
    if words and all(_is_identifier_word(word) for word in words) and not styled_prose:
        # Identifier-only rows ("4.2 SQuAD v1.1", a table header such as
        # "#H #A LM (ppl) MNLI-m MRPC SST-2") have no prose to render
        # into Han characters; demanding any makes a faithful unchanged
        # result fail completeness deterministically. Title-case prose
        # words ("Related Work", "Model Architecture") are not
        # identifiers and keep their requirement.
        return 0
    if field in {"paragraph", "abstract"} and layout_label not in {
        "title",
        "figure_caption",
        "fallback_line",
    }:
        # Footnote and availability rows mix a few prose words with
        # emails, URL paths, affiliations, and names that stay in
        # English; counting every letter demands more Han characters
        # than a faithful translation of the prose can contain.
        # Word fragments touching a {vN} placeholder are parts of a
        # styled identifier or formula run, not standalone prose:
        # "Each pair of (yw{v1}idxs{v2}i{v3}yl{v4}idxs{v5}i{v6})
        # represents the" counted yw/idxs/i/yl as prose letters and
        # demanded 7 Han where a faithful rendering has 6, failing
        # batch, repair, and short-line repair alike (DPO docstring).
        # The placeholder form is read from the source because the
        # plain form above has already stripped the placeholders.
        # protect() hides each {vN} inside a marker; adjacency is read
        # against those markers, before markers themselves are stripped.
        placeholder_markers = [
            re.escape(marker)
            for marker, value in source_markers.items()
            if re.search(r"\{[vf]\d+\}", value, re.IGNORECASE)
        ]
        fragments = RICH_TAG_PATTERN.sub(" ", protected_source)
        if placeholder_markers:
            alternation = "|".join(placeholder_markers)
            fragments = re.sub(
                rf"({alternation})[A-Za-z]+|[A-Za-z]+(?={alternation})",
                lambda match: (match.group(1) or "") + " ",
                fragments,
            )
        plain = MARKER_PATTERN.sub(" ", fragments)
        plain = CODE_PATTERN.sub(" ", plain)
        plain = re.sub(r"(?:[\w.+-]+,\s*)*[\w.+-]+(?:\{\s*\})?\s*@[\w.-]+", " ", plain)
        plain = re.sub(r"\S*/\S*", " ", plain)
        letters = sum(
            len(word.replace("-", ""))
            for word in re.findall(r"[A-Za-z][A-Za-z-]*", plain)
            if word.islower()
        )
        if letters == 0 and (styled_prose or uppercase_prose):
            # Capital-typeset prose has no lowercase letters to count;
            # acronyms are already hidden behind markers, so the
            # remaining uppercase letters are translatable prose.
            letters = sum(char.isascii() and char.isalpha() for char in plain)
    else:
        letters = sum(char.isascii() and char.isalpha() for char in plain)
    if letters == 0 and uppercase_prose:
        visible_source = LAYOUT_TOKEN_PATTERN.sub(" ", source)
        letters = sum(char.isascii() and char.isalpha() for char in visible_source)
    if letters == 0 and _is_natural_title_case_prose(plain):
        letters = sum(char.isascii() and char.isalpha() for char in plain)
    if letters == 0:
        return 0
    if field == "title":
        if letters <= 2 and plain.strip().isupper():
            return 0
        return _title_minimum(len(words), letters)
    if layout_label in {"figure_caption", "fallback_line"}:
        return 2 if letters <= 50 else max(4, ceil(letters * 0.2))
    if layout_label == "title":
        if uppercase_prose:
            return 2
        return 2 if letters <= 20 else max(2, ceil(letters * 0.15))
    if letters < 20:
        return 1
    # Enumeration labels carry no prose. English articles are usually
    # implicit in Chinese noun phrases. Estimate a single list item from
    # its content, retaining the normal minimum and sentence checks.
    if field == "paragraph" and (
        item := re.fullmatch(r"\s*\(([ivxl]+|[a-z])\)\s+([^.!?;:]+)[.;]?\s*", plain, re.I)
    ):
        letters -= sum(len(word) for word in re.findall(r"\b(?:a|an|the)\b", item[2]))
        if item[1].islower():
            letters -= len(item[1])
    return max(4, ceil(letters * 0.2))


# Lower-case mathematical operator names can remain literal in a Chinese
# explanation. Do not extend the credit to ordinary lower-case vocabulary.
_OPERATORS = frozenset(
    {
        "argmin",
        "argmax",
        "softmax",
        "logsoftmax",
        "logsumexp",
        "tanh",
        "sigmoid",
        "softplus",
        "softsign",
    }
)


def retained_name_credit(source: str, translated: str, minimum_han: int) -> int:
    """Han-equivalent credit for proper names kept in the translation.

    The prompt instructs the model to keep names and identifiers
    unchanged, but the Han-volume floor is derived from source
    letters, so a short heading whose faithful rendering retains a
    model name ("4.5 INSPECTING VISION TRANSFORMER" ->
    "4.5 审视视觉 Transformer", 4 Han against a floor of 6) failed
    completeness deterministically, in batch and repair alike.
    A source word reappearing in the candidate in proper-name form
    (titlecase or internal capital) is rendered content, not
    untranslated prose; the same word left in capital-typeset or
    lowercase prose form earns nothing. The echo gate still
    rejects wholesale retention. Credit is capped so retained
    names can never substitute for translating the prose itself.
    """
    if minimum_han <= 0:
        return 0
    source = comparison_surface(source)
    translated = comparison_surface(translated)
    # A mathematical label can be complete with one retained symbol
    # and one Han character. Give the symbol credit only when the
    # complete term, including the head noun, is accounted for.
    if minimum_han == 2 and (
        term := re.fullmatch(
            r"([a-zA-Zα-ωΑ-Ω])(?:\s*[-‐‑]\s*|\s+)(?i:(values?|ax(?:is|es)))", source.strip()
        )
    ):
        noun = "值" if term[2].lower().startswith("v") else "轴"
        if re.fullmatch(re.escape(term[1]) + r"\s*" + noun, translated.strip()):
            return 1
    plain, _ = protect(source)
    plain = MARKER_PATTERN.sub(" ", plain)
    plain = RICH_TAG_PATTERN.sub(" ", plain)
    source_words = Counter(
        word.casefold()
        for word in re.findall(r"[A-Za-z][A-Za-z-]*", plain)
        if len(word) >= 4 and word.casefold() not in FUNCTION_WORDS
    )
    if not source_words:
        return 0
    retained = Counter(
        word.casefold()
        for word in re.findall(r"[A-Za-z][A-Za-z-]*", translated)
        if (word.istitle() or any(char.isupper() for char in word[1:]))
        and word.casefold() in source_words
    )
    matched = sum(min(count, source_words[word]) for word, count in retained.items())
    # Count only known operators still visible in the
    # translation. The contribution cannot exceed its original letter weight.
    operators = Counter(w for w in re.findall(r"[A-Za-z][A-Za-z-]*", translated) if w in _OPERATORS)
    kept_letters = sum(
        len(w) * min(count, source_words[w] - retained[w])
        for w, count in operators.items()
        if source_words[w] > retained[w]
    )
    return min(2 * matched + kept_letters // 5, 6, minimum_han // 2)
