"""Tokenize rendered text and index retained labels and title spans."""

import re
import unicodedata
from collections import Counter
from functools import lru_cache

from scisvc.classification.decision import RowClassification, classify_row
from scisvc.text_normalization import comparison_surface, without_engine_apparatus
from scisvc.text_shape import MARKER_PATTERN, RICH_TAG_PATTERN
from scisvc.vocabulary import FUNCTION_WORDS

# The isolated verifier exits with this PDF. Only memoize short, exact
# text and role pairs. An identical line may be prose in one layout
# and a label in another. Neither geometry nor verdicts are reused.
_short_row = lru_cache(maxsize=2048)(classify_row)


def classify_block(text: str, layout_label: str = "") -> RowClassification:
    decide = _short_row if len(text) <= 1024 else classify_row
    return decide(text, layout_label)


def _pdf_word_tokens(text: str) -> list[str]:
    return [
        unicodedata.normalize("NFKC", token).casefold()
        for token in re.findall(r"[^\W_]+", comparison_surface(text), flags=re.UNICODE)
    ]


def _token_coverage(expected: str, actual: str) -> float:
    expected_tokens = Counter(_pdf_word_tokens(expected))
    total = sum(expected_tokens.values())
    if total == 0:
        return 1.0
    actual_tokens = Counter(_pdf_word_tokens(actual))
    matched = sum(min(count, actual_tokens[token]) for token, count in expected_tokens.items())
    return matched / total


def _english_words(block: str, *, retained: bool = False) -> list[str]:
    # Only blocks with positive retention evidence (names, references,
    # venue lines) are exempt from the unchanged-English check; a prose
    # block misread by any classifier still counts.
    if not block.strip() or (not retained and classify_block(block).allows_unchanged):
        return []
    # Word extraction must agree between a PyMuPDF block fragment and
    # the retained row it came from: NFKC folds ligatures (ﬁ -> fi),
    # diacritics fold to base letters before NFKC spaces a spacing
    # clone away from its word (a detached accent must not split a
    # retained name into lowercase fragments), hyphen splits
    # rejoin, and no citation/acronym protection hides words on one
    # side only.
    normalized = unicodedata.normalize("NFKC", comparison_surface(block))
    normalized = RICH_TAG_PATTERN.sub(" ", normalized)
    normalized = MARKER_PATTERN.sub(" ", normalized)
    normalized = without_engine_apparatus(normalized)
    normalized = re.sub(r"(?<=[A-Za-z])[-\u00ad]\s+(?=[A-Za-z])", "", normalized)
    return [word.casefold() for word in re.findall(r"[A-Za-z]{3,}", normalized)]


def _label_windows(block: str, minimum_words: int) -> set[tuple[str, ...]]:
    """Title-case/acronym word windows: diagram labels, not prose.

    Figure-internal labels ("Image Encoder ResNet Vision Transformer
    Text Encoder CBOW Text Transformer") never enter a translation
    row, so the final check must not demand their translation; a
    prose window always carries lowercase function words. Table rows
    flatten into the same shape with a few lowercase qualifiers mixed
    in ("Diffusion (original) Gated PixelCNN Sparse Transformer
    PixelIQN EBM NCSNv NCSN"): no function words and at least half
    title-case or acronym words is a label sequence, not prose.
    """
    normalized = unicodedata.normalize("NFKC", comparison_surface(block))
    normalized = RICH_TAG_PATTERN.sub(" ", normalized)
    raw = re.findall(r"[A-Za-z]{3,}", normalized)
    windows = set()
    for index in range(max(0, len(raw) - minimum_words + 1)):
        window = raw[index : index + minimum_words]
        capitalized = sum(1 for word in window if word[0].isupper())
        # An author-name run kept by instruction inside a translated
        # row ("Qiang Wang, Bei Li, ..., and Lidia Chao") is every word
        # capitalized but the connector; sentence prose never is. One
        # short lowercase fragment may stand in for an accented surname
        # the PDF layer split apart ("Rücklé" -> "uckl"): the tracking
        # layer can fragment such an entry so no retained row carries
        # the whole author sequence, and the name run is still not
        # untranslated prose. A lowercase function word is never
        # debris, so title-case prose keeps failing the check.
        connectors = {"and", "et", "al"}
        debris = [
            word for word in window if not word[0].isupper() and word.casefold() not in connectors
        ]
        name_run = capitalized >= len(window) - 2 and (
            not debris
            or (
                len(debris) == 1
                and len(debris[0]) <= 4
                and debris[0].casefold() not in FUNCTION_WORDS
            )
        )
        if (
            name_run
            or capitalized == len(window)
            or (
                capitalized * 2 >= len(window)
                and not any(word.casefold() in FUNCTION_WORDS for word in window)
            )
        ):
            windows.add(tuple(word.casefold() for word in window))
    return windows


def _retained_title_matches(
    text: str,
    title_patterns: tuple[tuple[int, re.Pattern[str]], ...],
) -> tuple[tuple[int, int, int], ...]:
    return tuple(
        (source_index, match.start(), match.end())
        for source_index, pattern in title_patterns
        for match in pattern.finditer(text)
    )
