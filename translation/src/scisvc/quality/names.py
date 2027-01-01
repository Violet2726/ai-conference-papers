"""Recognize source-backed labels and mathematical operators inside Chinese prose."""

import re
from collections import Counter

from scisvc.text_shape import AUTHOR_YEAR_CITATION, NUMERIC_CITATION, RICH_TAG_PATTERN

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
_HYPHENATED = re.compile(
    r"(?<![A-Za-z0-9_-])[A-Z][A-Za-z0-9]{2,}(?:-\s*[A-Za-z0-9]{1,40}){2,12}(?![A-Za-z0-9_-])"
)


def _literal(match):
    return re.sub(r"\s+", "", match[0])


def _consume(pattern: re.Pattern[str], source: str, translated: str, key=_literal) -> str:
    available = Counter(k for m in pattern.finditer(source) if (k := key(m)))
    if not available:
        return translated

    def consume(m: re.Match[str]) -> str:
        k = key(m)
        if available[k]:
            available[k] -= 1
            return " "
        return m[0]

    return pattern.sub(consume, translated)


def without_cited_names(source: str, translated: str) -> str:
    """A hyphenated resource name may contain an entire English clause.

    Require its exact spelling and adjacent reference on both sides.
    Consume an occurrence only once, even across a printed line break.
    """
    if "-" not in source or "-" not in translated or not _HAN.search(translated):
        return translated

    def key(match: re.Match[str]):
        label = _literal(match)
        if _COMPOUND.fullmatch(label):  # Already counted by the title-case rule.
            return None
        tail = RICH_TAG_PATTERN.sub("", match.string[match.end() : match.end() + 1024]).lstrip()
        tail = tail.translate(str.maketrans("（），；", "(),;"))
        citation = AUTHOR_YEAR_CITATION.match(tail) or NUMERIC_CITATION.match(tail)
        return (label, _literal(citation)) if citation else None

    return _consume(_HYPHENATED, source, translated, key)


def without_declared_names(source: str, translated: str) -> str:
    """A title-case name with a matching acronym must survive as a unit.

    Accept the source spelling only next to the same initials. Do not
    exempt a second copy, a different expansion or a phrase in isolation.
    """
    # Printed names can wrap across lines in the original or output.
    # At a lowercase continuation only, remove a discretionary hyphen.
    source = re.sub(r"(?<=[a-z])-\s*\n\s*(?=[a-z])", "", source)
    for match in re.finditer(
        r"(?<!\w)([A-Z][a-z]+(?: [A-Z][a-z]+){1,4}) \(([A-Z]{2,5})\)", " ".join(source.split())
    ):
        name, initials = match.groups()
        if "".join(w[0] for w in name.split()) != initials:
            continue
        # Typesetting uses nonbreaking spaces inside short style runs.
        phrase = r"\s+".join(name.split())
        translated = re.sub(
            rf"(?<![A-Za-z]){phrase}(?=\s*[(（,，]\s*{initials}\s*[)）])",
            " ",
            translated,
            count=1,
        )
    return translated


def without_retained_labels(source: str, translated: str) -> str:
    """Match each literal occurrence once. Unseen or extra words stay visible."""
    if not _HAN.search(translated):
        return translated
    translated = without_cited_names(source, translated)
    if "(" in source and "(" in translated:
        translated = _consume(AUTHOR_YEAR_CITATION, source, translated)
    if "(" in source and ("(" in translated or "（" in translated):
        translated = without_declared_names(source, translated)
    if "-" in source and "-" in translated:
        translated = _consume(_COMPOUND, source, translated)
    if "<style" in source and "<style" in translated:
        translated = _consume(_OPERATOR, source, translated)
    return translated
