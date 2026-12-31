"""Recover spaces from an unambiguous sequence of printed words."""

from __future__ import annotations

import re
from array import array

from scisvc.literals import _visible_stream
from scisvc.text_shape import RICH_TAG_PATTERN

# Keep punctuation that can belong to a path outside the token boundary.
# A comma inside a quantity belongs to the token. A prose comma can
# still separate words when extraction drops the space after it.
_ATOM = r"[A-Za-z0-9]+(?:(?:[-./]|(?<=\d),(?=\d))[A-Za-z0-9]+)*"
_CODE = re.compile(rf"(?<![\w./-]){_ATOM}(?![\w/-])")


def word_offsets(text: str) -> array:
    """Map a position in a compact spelling back to the source with spaces."""
    return array("I", (i for i, letter in enumerate(text) if letter != " "))


def attested_spacing(token: str, source: str, compact: str, offsets: array) -> str:
    """Only insert spaces. A different spelling or a real joined code vetoes the split."""
    key = token.lower()
    pos = compact.find(key)
    proven = None
    while pos != -1:
        start, stop = offsets[pos], offsets[pos + len(key) - 1] + 1
        pos = compact.find(key, pos + 1)
        if stop < len(source) and source[stop].isalnum():
            continue
        if (
            start
            and source[start - 1].isalnum()
            and not (source[start - 1].isdigit() and token[0].isupper())
        ):
            continue
        spelling = source[start:stop]
        if spelling == key or "- " in spelling or (proven and spelling != proven):
            return token
        proven = spelling
    if not proven:
        return token
    letters = iter(token)
    return "".join(" " if c == " " else next(letters) for c in proven)


def restore_spacing(text: str, resolve) -> str:
    """Match tokens through styles without disturbing the original tag order."""
    if "<" not in text:
        return _CODE.sub(lambda m: resolve(m[0]), text)
    plain = RICH_TAG_PATTERN.sub("", text)
    positions = set()
    for match in _CODE.finditer(plain):
        token = match[0]
        repaired = resolve(token)
        if token == repaired:
            continue
        pos = match.start()
        for c in repaired:
            if c == " ":
                positions.add(pos)
            else:
                pos += 1
    if not positions:
        return text
    _, offsets, _ = _visible_stream(text)
    parts = []
    start = 0
    for i in sorted(positions):
        parts.append(text[start : offsets[i]])
        start = offsets[i]
    parts.append(text[start:])
    return " ".join(parts)
