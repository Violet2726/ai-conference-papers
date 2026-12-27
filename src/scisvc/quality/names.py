"""Recognize source-backed labels and mathematical operators inside Chinese prose."""

import re
from collections import Counter

from scisvc.text_shape import AUTHOR_YEAR_CITATION

# Require title-case components linked by lowercase function words. Names
# survive even in references to the same benchmark outside its definition.
_COMPOUND = re.compile(
    r"(?<![A-Za-z-])[A-Z][A-Za-z0-9]{2,}"
    r"(?:-(?:in|of|to|at|for|on|by|and|with)(?:-(?:a|an|the))?-[A-Z][A-Za-z0-9]{2,})+"
    r"(?![A-Za-z-])"
)
# A styled subscript followed by a function call is notation. Folding
# case and flattening the runs first would turn A subscript T into "at".
_OPERATOR = re.compile(r"(?<![A-Za-z])[A-Za-z]\s*<style\b[^>]*>\s*[A-Za-z]\s*</style>(?=\s*[(（])")
_HAN = re.compile(r"[\u3400-\u9fff]")


def _consume(pattern: re.Pattern[str], source: str, translated: str) -> str:
    def token(m: re.Match[str]) -> str:
        return re.sub(r"\s+", "", m[0])

    available = Counter(token(m) for m in pattern.finditer(source))

    def consume(m: re.Match[str]) -> str:
        if available[token(m)]:
            available[token(m)] -= 1
            return " "
        return m[0]

    return pattern.sub(consume, translated)


def without_retained_labels(source: str, translated: str) -> str:
    """Match each literal occurrence once. Unseen or extra words stay visible."""
    if not _HAN.search(translated):
        return translated
    if "(" in source and "(" in translated:
        translated = _consume(AUTHOR_YEAR_CITATION, source, translated)
    if "-" in source and "-" in translated:
        translated = _consume(_COMPOUND, source, translated)
    if "<style" in source and "<style" in translated:
        translated = _consume(_OPERATOR, source, translated)
    return translated
