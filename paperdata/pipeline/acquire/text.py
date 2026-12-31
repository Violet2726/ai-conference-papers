"""Text normalisation helpers shared by the source parsers."""

from __future__ import annotations

import html
import re
import unicodedata

_WHITESPACE = re.compile(r"\s+")
# ACM abstracts may contain HTML links. Keep the visible label while dropping
# the href, which can be a tracking redirect and is not paper text.
_ANCHOR_TAGS = re.compile(r"</?a\b[^>]*>", re.I)
# Only well-known formatting tags are removed, so text such as "$a<b$" is left alone.
_INLINE_TAGS = re.compile(
    r"</?(?:em|i|b|strong|sup|sub|span|u|tt|code|small|font)(?:\s[^<>]*)?/?>", re.I
)
_BLOCK_TAGS = re.compile(r"</?(?:p|br|div|li|ul|ol)(?:\s[^<>]*)?/?>", re.I)
_ANY_TAG = re.compile(r"<[^<>]+>")


_BIDI_LAYOUT = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_REDUNDANT_JOINER = re.compile(r"(?<!\S)\u200c(?=[a-zA-Z])")
_ENTITY = re.compile(r"&(?:amp|apos|quot|#\d+|#x[\da-fA-F]+);")


def author_name(name: str) -> str:
    """Decode punctuation in nested metadata. Preserve apostrophes within names."""
    name = _BIDI_LAYOUT.sub("", name)
    while _ENTITY.search(name):
        decoded = _ENTITY.sub(lambda m: html.unescape(m[0]), name)
        if decoded == name:
            break
        name = decoded
    return _WHITESPACE.sub(" ", name).strip().removesuffix(";").rstrip()


def clean(value: object) -> str:
    """Unescape HTML entities, drop formatting tags and collapse whitespace."""
    if value is None:
        return ""
    text = _REDUNDANT_JOINER.sub("", _BIDI_LAYOUT.sub("", str(value)))
    if "&" in text:
        text = html.unescape(text)
    if "<" in text:
        text = _ANCHOR_TAGS.sub("", text)
        text = _BLOCK_TAGS.sub(" ", _INLINE_TAGS.sub("", text))
    return _WHITESPACE.sub(" ", text).strip()


def clean_or_none(value: object) -> str | None:
    text = clean(value)
    return text or None


_INVALID_ABSTRACT = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd\ufeff]|<(?:/?(?:jats:|mml:|span|script|font|sub>|sup>))"
    r"|&(?:#\d+|nbsp|quot|apos|lt|gt|amp);|^\s*(?:this (?:paper|article|submission) (?:has been|is) )?withdrawn\b",
    re.I,
)


def clean_abstract(value: str | None) -> str | None:
    if not value:
        return None
    text = clean(unicodedata.normalize("NFC", value))
    text = re.sub(
        r"^\\begin(?:\{abstract\}|abstract\b)\s*|\s*\\end(?:\{abstract\}|abstract)$",
        "",
        text,
        flags=re.I,
    )
    text = re.sub(r"^abstract\s*[:.]\s*", "", text, flags=re.I)
    if _INVALID_ABSTRACT.search(text):
        return None
    return text if 100 <= len(text) <= 8000 else None


def strip_tags(value: object) -> str:
    """For short labels (issue titles, headings) where any tag can go."""
    return clean(_ANY_TAG.sub(" ", str(value or "")))


def title_key(title: str) -> str:
    """Aggressive normalisation for matching titles across sources."""
    text = unicodedata.normalize("NFKD", title)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"\\[a-zA-Z]+", "", text)  # LaTeX commands such as \textit
    return re.sub(r"[\W_]+", "", text.lower())


def paper_record(**fields) -> dict:
    """Build a record with the canonical field order."""
    from ..dataset import FIELDS

    record = {name: fields.get(name) for name in FIELDS}
    unknown = set(fields) - set(FIELDS)
    if unknown:
        raise TypeError(f"unknown fields {sorted(unknown)}")
    if record["authors"]:
        record["authors"] = [author_name(n) for n in record["authors"]]
    return record
