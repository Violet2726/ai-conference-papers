"""Text normalisation helpers shared by the source parsers."""
from __future__ import annotations

import html
import re
import unicodedata
from typing import Optional
from xml.etree.ElementTree import Element

_WHITESPACE = re.compile(r"\s+")
# ACM abstracts may contain HTML links. Keep the visible label while dropping
# the href, which can be a tracking redirect and is not paper text.
_ANCHOR_TAGS = re.compile(r"</?a\b[^>]*>", re.I)
# Only well-known formatting tags are removed, so text such as "$a<b$" is left alone.
_INLINE_TAGS = re.compile(r"</?(?:em|i|b|strong|sup|sub|span|u|tt|code|small|font)(?:\s[^<>]*)?/?>", re.I)
_BLOCK_TAGS = re.compile(r"</?(?:p|br|div|li|ul|ol)(?:\s[^<>]*)?/?>", re.I)
_ANY_TAG = re.compile(r"<[^<>]+>")


def clean(value: object) -> str:
    """Unescape HTML entities, drop formatting tags and collapse whitespace."""
    if value is None:
        return ""
    text = str(value)
    if "&" in text:
        text = html.unescape(text)
    if "<" in text:
        text = _ANCHOR_TAGS.sub("", text)
        text = _BLOCK_TAGS.sub(" ", _INLINE_TAGS.sub("", text))
    return _WHITESPACE.sub(" ", text).strip()


def clean_or_none(value: object) -> Optional[str]:
    text = clean(value)
    return text or None


def strip_tags(value: object) -> str:
    """For short labels (issue titles, headings) where any tag can go."""
    return clean(_ANY_TAG.sub(" ", str(value or "")))


def xml_text(element: Optional[Element]) -> str:
    """All text inside an XML element (markup such as <fixed-case> is flattened)."""
    return clean("".join(element.itertext())) if element is not None else ""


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
    return record
