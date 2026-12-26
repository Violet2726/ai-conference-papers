"""Separate units, hardware names and adjoining prose from the paper's own spelling."""

from __future__ import annotations

import re
from collections import defaultdict

_CAPACITY = re.compile(r"(?<=\d)(?:[KMGT](?:i?B)?|[kMGT]?Hz)\s+[A-Z]{1,8}\d{2,6}[A-Za-z]?\b")
_AMOUNT = r"\d+(?:[.,]\d+)?(?:[KMGTB](?:i?B)?)?"
_NAME = r"(?=[A-Za-z0-9-]*\d)[A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*"
_WORD = r"[a-z]{2,}"
# Keep punctuation that can belong to a path outside the token boundary.
# A comma inside a quantity belongs to the token. A prose comma can
# still separate words when extraction drops the space after it.
_ATOM = r"[A-Za-z0-9]+(?:(?:[-.]|(?<=\d),(?=\d))[A-Za-z0-9]+)*"
_CODE = re.compile(rf"(?<![\w./-]){_ATOM}(?![\w/-])")
_TRANSITION = re.compile(
    rf"(?<![\w./-])({_ATOM})(</style><style\s+id=['\"]\d+['\"]>)({_ATOM})(?![\w/-])"
)
_SPELLED = (
    _CAPACITY,
    re.compile(rf"(?<![\w./-]){_WORD}\s+(?:{_AMOUNT}|{_NAME})(?![\w/-])"),
    re.compile(rf"(?<![\w./-])(?:[A-Z]+\s+\d+|{_NAME})\s+{_WORD}(?![\w/-])"),
)


def attested_spacing(text: str) -> dict[str, str]:
    """Accept one unambiguous spaced spelling. A real joined code vetoes a split."""
    candidates: dict[str, set[str]] = defaultdict(set)
    for pattern in _SPELLED:
        for match in pattern.finditer(text):
            spaced = " ".join(match[0].split())
            candidates[spaced.replace(" ", "")].add(spaced)
    if not candidates:
        return {}
    for token in _CODE.finditer(text):
        candidates.pop(token[0], None)
    return {key: next(iter(values)) for key, values in candidates.items() if len(values) == 1}


def restore_spacing(text: str, terms: dict[str, str]) -> str:
    if not terms:
        return text
    return _CODE.sub(lambda m: terms.get(m[0], m[0]), text)


def restore_styled_spacing(text: str, terms: dict[str, str]) -> str:
    """Keep attached prose out of protected names across a change of font."""
    if not terms or "</style><style" not in text:
        return text

    def split(match: re.Match[str]) -> str:
        left, tags, right = match.groups()
        if terms.get(left + right) == f"{left} {right}":
            return f"{left}{tags} {right}"
        return match[0]

    return _TRANSITION.sub(split, text)
