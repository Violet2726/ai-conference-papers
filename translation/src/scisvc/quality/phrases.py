"""Find literal spans, retained title phrases and bounded source fragments."""

import re

from scisvc.literals import literal_source_values
from scisvc.quality.rich_text import flatten_rich_text
from scisvc.text_normalization import comparison_surface
from scisvc.text_shape import (
    CODE_PATTERN,
    ENGINE_PLACEHOLDER_PATTERN,
    FORMULA_PATTERN,
    LAYOUT_TOKEN_PATTERN,
    MARKER_PATTERN,
    RICH_TAG_PATTERN,
    URL_PATTERN,
)
from scisvc.vocabulary import FUNCTION_WORDS

_RESIDUAL_JOINERS = frozenset({"and"})


_PARENTHETICAL_TERM = re.compile(
    r"(?P<open>\(|（)\s*(?P<term>[A-Za-z]+(?:[-‐‑][A-Za-z]+)*"
    r"(?:\s+[A-Za-z]+(?:[-‐‑][A-Za-z]+)*){1,4})\s*(?P<close>\)|）)"
)


_HAN_CHARACTER = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


_PARENTHETICAL_GLOSS_HEADS = frozenset(
    {
        "algorithm",
        "architecture",
        "attention",
        "classifier",
        "classification",
        "corpus",
        "dataset",
        "decoder",
        "descent",
        "distribution",
        "embedding",
        "encoder",
        "estimator",
        "feature",
        "forest",
        "framework",
        "gradient",
        "graph",
        "kernel",
        "language",
        "learning",
        "loss",
        "machine",
        "matrix",
        "model",
        "network",
        "objective",
        "optimization",
        "optimizer",
        "parameter",
        "pipeline",
        "policy",
        "predictor",
        "processing",
        "representation",
        "retrieval",
        "reward",
        "sequence",
        "solver",
        "system",
        "task",
        "technique",
        "tensor",
        "token",
        "transformer",
        "tree",
        "vector",
        "vision",
        "word",
    }
)


_PARENTHETICAL_GLOSS_CLAUSE_STARTS = frozenset(
    {
        "a",
        "an",
        "he",
        "here",
        "how",
        "i",
        "it",
        "she",
        "that",
        "the",
        "these",
        "they",
        "this",
        "those",
        "we",
        "what",
        "which",
        "who",
        "you",
    }
)


def _without_valid_parenthetical_glosses(source: str, translated: str) -> str:
    source_words = tuple(word.casefold() for word in re.findall(r"[A-Za-z]+", source))
    source_phrases = {
        source_words[start : start + length]
        for length in range(2, 6)
        for start in range(len(source_words) - length + 1)
    }
    replacements = []
    balanced_pairs = {
        ("(", ")"): translated.count("(") == translated.count(")"),
        ("（", "）"): translated.count("（") == translated.count("）"),
    }
    for match in _PARENTHETICAL_TERM.finditer(translated):
        pair = (match.group("open"), match.group("close"))
        if pair not in balanced_pairs or not balanced_pairs[pair]:
            continue
        term_words = tuple(
            word.casefold() for word in re.findall(r"[A-Za-z]+", match.group("term"))
        )
        if (
            term_words not in source_phrases
            or sum(word not in FUNCTION_WORDS for word in term_words) < 2
            or term_words[-1].removesuffix("s") not in _PARENTHETICAL_GLOSS_HEADS
            or any(word.endswith("ly") for word in term_words)
            or term_words[0] in _PARENTHETICAL_GLOSS_CLAUSE_STARTS
        ):
            continue
        prefix = translated[max(0, match.start() - 12) : match.start()]
        preceding_han = list(_HAN_CHARACTER.finditer(prefix))
        if not preceding_han:
            continue
        between_han_and_gloss = prefix[preceding_han[-1].end() :]
        if re.search(r"[A-Za-z0-9.!?。！？;；,，:：]", between_han_and_gloss):
            continue
        replacements.append((match.start(), match.end()))
    if not replacements:
        return translated
    pieces = []
    cursor = 0
    for start, end in replacements:
        pieces.extend((translated[cursor:start], " "))
        cursor = end
    pieces.append(translated[cursor:])
    return "".join(pieces)


def _without_literal_source_values(
    source: str, translated: str, literal_values: list[str] | None = None
) -> str:
    """Mask the source's quoted literal strings in the translation.

    Protection hid each literal behind a marker and restoration
    returned it verbatim, so its English wording is retained by
    design, not untranslated prose. Re-deriving that judgement from
    the translated surface fails exactly where it matters: the quote
    marks are the model's own (unstyled, so the typeset signal is
    gone), and flattening rich text inserts spaces at run boundaries
    ("\u201c a satellite photo of a {v39} label {v42}. \u201d"), breaking
    both the quote opener and the template slot. Exemption therefore
    follows the source-side judgement: one occurrence per literal
    value in the source is masked, in its restored form or with
    spacing/tag boundaries varied; any further identical English is
    still residue evidence.

    The judgement itself must be read from a serialization that
    still carries its evidence. The coverage gate strips engine
    placeholders from both sides before validating (they are
    renumbered per row, so identifier validation cannot read them),
    which deletes the very slot morphology -- "{v1}label{v2}" --
    that marks a plain row's template literal; re-deriving from the
    stripped source then counts the retained template as untranslated
    prose (CLIP p7, after the same template passed batch validation
    and the styled cross-page row passed the gate on its typeset
    signal). Callers that strip apparatus therefore pass the values
    judged on the unstripped source, and the mask tolerates the slot
    apparatus -- engine placeholders, or the brace glyphs they hide
    in the flattened serialization -- being absent from the surface
    being masked. Every validation path (batch, plain, continuation,
    repair, coverage gate) thus shares this one judgement and mask.
    """
    if literal_values is None:
        literal_values = literal_source_values(source)
    for value in literal_values:
        # Callers judge on the raw source while the surfaces masked
        # here are comparison surfaces; put the value on the same
        # surface the derived path (judged on it) already is.
        # Keep the original slots if direct comparison fails. A slot
        # can be a field delimiter between two styled words. Folding
        # them into one token loses a boundary the translation kept.
        raw = value
        value = comparison_surface(value)
        if value in translated:
            translated = translated.replace(value, " ", 1)
            continue
        visible = RICH_TAG_PATTERN.sub(
            "", comparison_surface(ENGINE_PLACEHOLDER_PATTERN.sub(r" \g<0> ", raw))
        )
        tokens = re.findall(r"\{[vf]\d+\}|[A-Za-z]+|\d+(?:\.\d+)?|[^\sA-Za-z0-9]", visible)
        if not tokens:
            continue
        pattern = re.compile(
            rf"(?:\s|(?i:{RICH_TAG_PATTERN.pattern}))*+".join(
                # Slot apparatus in any serialization: an engine
                # placeholder, the brace glyph it hides, or neither
                # where the gate stripped it.
                r"(?:\{[vf]\d+\}|[{}])?"
                if token in "{}" or re.fullmatch(r"\{[vf]\d+\}", token, re.IGNORECASE)
                else re.escape(token)
                for token in tokens
            ),
            re.IGNORECASE,
        )
        translated = pattern.sub(" ", translated, count=1)
    return translated


def _best_joined_source_phrase(token: str, joined_phrases: dict[str, str]) -> str | None:
    """Find the longest source phrase in one bounded-length run-on token."""
    best_phrase = None
    best_word_count = 0
    token_end = min(len(token), 128)
    for start in range(token_end):
        for end in range(start + 8, token_end + 1):
            phrase = joined_phrases.get(token[start:end])
            if phrase is None:
                continue
            word_count = len(phrase.split())
            if word_count > best_word_count:
                best_phrase = phrase
                best_word_count = word_count
    return best_phrase


def _maximal_source_phrase_leaves(phrases: set[str]) -> set[str]:
    """Remove matched phrases contained in longer matched source windows.

    Each source window has at most 12 words, so indexing its contiguous
    subphrases costs at most 36 insertions instead of pairwise comparisons.
    """
    words_by_phrase = {phrase: tuple(phrase.split()) for phrase in phrases}
    contained: set[tuple[str, ...]] = set()
    for words in words_by_phrase.values():
        for start in range(len(words)):
            for end in range(start + 4, min(len(words), start + 12) + 1):
                if end - start < len(words):
                    contained.add(words[start:end])
    return {phrase for phrase, words in words_by_phrase.items() if words not in contained}


_TITLE_CASE_PROSE_CONNECTORS = FUNCTION_WORDS | {
    "across",
    "all",
    "any",
    "both",
    "each",
    "every",
    "than",
    "then",
    "when",
    "where",
    "while",
    "which",
    "who",
    "whose",
    "you",
}


_COPULA_WORDS = frozenset({"am", "are", "be", "been", "being", "is", "was", "were"})


_ADJECTIVE_SUFFIXES = ("able", "al", "ate", "ful", "ible", "ic", "ive", "less", "ous")


_COMMON_PREDICATE_ADJECTIVES = frozenset(
    {"bad", "better", "best", "good", "high", "low", "near", "valid", "well", "worse", "worst"}
)


def _bounded_titlecase_phrases(
    run: tuple[str, ...],
    *,
    maximum_words: int = 12,
) -> set[tuple[str, ...]]:
    """Return only title phrases the output matcher can actually consider."""
    return {
        run[start:end]
        for start in range(len(run))
        for end in range(start + 2, min(len(run), start + maximum_words) + 1)
    }


def _source_predicate_tails(source_words: list[str]) -> set[tuple[str, str]]:
    tails = set()
    for index in range(1, len(source_words) - 1):
        copula, adjective = source_words[index : index + 2]
        if copula not in _COPULA_WORDS:
            continue
        if adjective not in _COMMON_PREDICATE_ADJECTIVES and not adjective.endswith(
            _ADJECTIVE_SUFFIXES
        ):
            continue
        if any(word not in FUNCTION_WORDS for word in source_words[max(0, index - 4) : index]):
            tails.add((copula, adjective))
    return tails


def _han_is_near_output_phrase(text: str, phrase: tuple[str, ...]) -> bool:
    pattern = re.compile(
        r"(?<![A-Za-z])" + r"\s+".join(re.escape(word) for word in phrase) + r"(?![A-Za-z])",
        re.IGNORECASE,
    )
    for match in pattern.finditer(text):
        prefix = text[max(0, match.start() - 12) : match.start()]
        preceding_han = list(_HAN_CHARACTER.finditer(prefix))
        if preceding_han and not re.search(
            r"[A-Za-z0-9.!?。！？;；,，:：]", prefix[preceding_han[-1].end() :]
        ):
            return True
    return False


def _is_natural_title_case_prose(
    text: str,
    *,
    require_sentence_punctuation: bool = False,
) -> bool:
    """Recognize sentence-like prose whose words were all title-cased."""
    visible = flatten_rich_text(text)
    visible = CODE_PATTERN.sub(" ", visible)
    visible = URL_PATTERN.sub(" ", visible)
    visible = FORMULA_PATTERN.sub(" ", visible)
    visible = LAYOUT_TOKEN_PATTERN.sub(" ", visible)
    visible = MARKER_PATTERN.sub(" ", visible)
    words = re.findall(r"[A-Za-z]+", visible)
    if len(words) < 6 or not all(word.istitle() or word.isupper() for word in words):
        return False
    connectors = [
        word.casefold() for word in words if word.casefold() in _TITLE_CASE_PROSE_CONNECTORS
    ]
    distinct_connectors = len(set(connectors))
    if require_sentence_punctuation:
        return distinct_connectors >= 2 and bool(re.search(r"[.!?]\s*$", visible))
    if distinct_connectors >= 3:
        return True
    has_inflected_predicate = any(
        1 <= index <= len(words) - 3
        and len(word) >= 6
        and (
            word.casefold().endswith(("ed", "ing"))
            or (word.casefold().endswith("s") and not word.casefold().endswith(("ss", "us", "is")))
        )
        for index, word in enumerate(words)
    )
    return (distinct_connectors >= 2 and bool(re.search(r"[.!?]\s*$", visible))) or (
        distinct_connectors >= 1 and has_inflected_predicate
    )
