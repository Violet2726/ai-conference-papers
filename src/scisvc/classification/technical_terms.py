"""Separate units, hardware names and adjoining prose from the paper's own spelling."""

from __future__ import annotations

import re
from collections import defaultdict

_CAPACITY = re.compile(r"(?<=\d)(?:[KMGT](?:i?B)?|[kMGT]?Hz)\s+[A-Z]{1,8}\d{2,6}[A-Za-z]?\b")
_MODEL_CONTEXT = re.compile(
    r"\b[A-Z]{1,8}\s*\d{2,7}\s+(?:for|with|and|in|by|to|on|at|from|is|was|are|were)\b"
)
_AMOUNT = r"\d+(?:[.,]\d+)?(?:[KMGTB](?:i?B)?)?"
_PROSE_QUANTITY = re.compile(rf"(?<![\w./-])[a-z]{{2,}}\s+{_AMOUNT}(?![\w/-])")
_CODE = re.compile(
    rf"(?<![\w./-])(?:[A-Z]{{1,12}}\d{{2,7}}[A-Za-z]{{0,5}}|[a-z]{{2,}}{_AMOUNT})(?![\w/-])"
)


def attested_spacing(text: str) -> dict[str, str]:
    """Accept one unambiguous spaced spelling. A real joined code vetoes a split."""
    candidates: dict[str, set[str]] = defaultdict(set)
    for pattern in (_CAPACITY, _MODEL_CONTEXT, _PROSE_QUANTITY):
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
