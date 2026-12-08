"""Shared deterministic checks for protected scientific content and translation output."""

import re
import secrets
import unicodedata
from collections import Counter

from scisvc.errors import ServiceError

_FORMULA = re.compile(
    r"\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|"
    r"\\begin\{(?:equation|align|gather|multline|split|cases|array)\*?\}[\s\S]*?"
    r"\\end\{(?:equation|align|gather|multline|split|cases|array)\*?\}|"
    r"(?<!\\)\$(?!\s)[^$\n]+?\$"
)
_LATEX_REF = re.compile(
    r"\\(?:cite[a-zA-Z*]*|ref|eqref|autoref|label)\*?(?:\[[^\]]*\]){0,2}\{[^{}]*\}"
)
_NUMERIC_CITATION = re.compile(r"\[(?:\d+)(?:\s*[,;–-]\s*\d+)*\]")
_IDENTIFIER_WITH_DIGIT = re.compile(
    r"(?<![\w])(?:[A-Za-z][A-Za-z0-9_./:+-]*\d[A-Za-z0-9_./:+-]*)(?!\w)"
)
_NUMBER = re.compile(
    r"(?<![\w])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?(?:%|‰)?(?!\w)"
)
_UNIT = re.compile(
    r"(?<!\w)(?:°[CF]|μs|ns|ms|s|min|h|Hz|kHz|MHz|GHz|Pa|kPa|MPa|eV|keV|MeV|GeV|"
    r"mW|kW|W|mJ|kJ|J|mm|cm|km|m|kg|mg|μg|g|mL|L|MB|GB|KB|dB)(?!\w)",
    re.IGNORECASE,
)
_SOURCE_REFUSAL = re.compile(
    r"\b(?:i\s+(?:cannot|can't|am unable to)|as an ai|unable to help|"
    r"cannot translate|can't translate)\b|(?:无法|不能)(?:帮助|协助|翻译|满足|处理)|违反使用政策",
    re.IGNORECASE,
)
_RESPONSE_REFUSAL = re.compile(
    r"^\s*(?:sorry[,，.!]?\s*)?(?:i\s+(?:cannot|can't|am unable to)|"
    r"as an ai|unable to help|cannot translate|can't translate)\b|"
    r"^\s*(?:抱歉[,，。！]?\s*)?(?:我)?(?:无法|不能)(?:帮助|协助|翻译|满足|处理)|"
    r"^\s*违反使用政策",
    re.IGNORECASE,
)
_UNWANTED_TRANSLATION_PREFIX = re.compile(
    r"^\s*(?:简体中文译文|中文翻译|翻译结果|以下是(?:翻译|译文)|译文)\s*[:：]",
    re.IGNORECASE,
)
MARKER_PATTERN = re.compile(r"⟪SVC(?:[0-9a-f]+-\d{4}|[a-z]{12})⟫")


def _protected_spans(text: str) -> list[tuple[int, int]]:
    spans = [
        match.span()
        for pattern in (
            _FORMULA,
            _LATEX_REF,
            _NUMERIC_CITATION,
            _IDENTIFIER_WITH_DIGIT,
            _NUMBER,
            _UNIT,
        )
        for match in pattern.finditer(text)
    ]
    spans.sort()
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def protect(text: str, marker_seed: str) -> tuple[str, dict[str, str]]:
    spans = _protected_spans(text)
    tokens: dict[str, str] = {}
    parts: list[str] = []
    cursor = 0
    for index, (start, end) in enumerate(spans):
        token = f"⟪SVC{marker_seed}-{index:04d}⟫"
        parts.extend((text[cursor:start], token))
        tokens[token] = text[start:end]
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts), tokens


def restore(text: str, tokens: dict[str, str]) -> str:
    for token, original in tokens.items():
        if text.count(token) != 1:
            raise ServiceError(
                "PROTECTED_CONTENT_MISMATCH",
                "The model changed a protected formula, number, or citation marker.",
                422,
            )
        text = text.replace(token, original)
    if MARKER_PATTERN.search(text):
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The model returned an unexpected protected-content marker.",
            422,
        )
    return text


def _han_count(text: str) -> int:
    return sum("CJK UNIFIED IDEOGRAPH" in unicodedata.name(char, "") for char in text)


def _has_han(text: str) -> bool:
    return _han_count(text) > 0


def is_author_line(text: str) -> bool:
    plain = re.sub(r"<[^>]*>", " ", text)
    plain = MARKER_PATTERN.sub(" ", plain)
    if any(char in plain for char in "!?;:@"):
        return False
    plain = re.sub(r"\b([A-Z])\.", r"\1", plain)
    groups = [
        group.strip()
        for group in re.split(r"\d+|[,;]|\band\b|&", plain, flags=re.IGNORECASE)
        if group.strip()
    ]
    name_groups = []
    for group in groups:
        words = re.findall(r"[^\W\d_]+", group, flags=re.UNICODE)
        if words:
            name_groups.append(words)
    valid_groups = [
        words
        for words in name_groups
        if 2 <= len(words) <= 4 and all(word.istitle() or word.isupper() for word in words)
    ]
    if len(valid_groups) >= 2 and len(valid_groups) == len(name_groups):
        return True
    words = [word for group in name_groups for word in group]
    affiliation_markers = sum(char.isdigit() or char in "¹²³⁴⁵⁶⁷⁸⁹" for char in text)
    return (
        len(words) >= 6
        and affiliation_markers >= 2
        and all(word.istitle() or word.isupper() for word in words)
    )


def source_was_echoed(source: str, translated: str) -> bool:
    if is_author_line(source):
        return False
    protected, _ = protect(source, secrets.token_hex(8))
    plain_source = MARKER_PATTERN.sub(" ", protected)
    plain_source = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>", " ", plain_source, flags=re.I)
    plain_source = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", plain_source)
    source_words = [
        word.casefold() for word in re.findall(r"[A-Za-z]{3,}", plain_source) if word.islower()
    ]
    if len(source_words) < 3:
        return False
    plain_translated = re.sub(r"<code\b[^>]*>[\s\S]*?</code\s*>", " ", translated, flags=re.I)
    plain_translated = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", plain_translated)
    output_words = re.findall(r"[A-Za-z]{3,}", plain_translated.casefold())
    overlap = sum((Counter(source_words) & Counter(output_words)).values())
    return overlap / len(source_words) >= 0.7


def _is_refusal(text: str, source: str = "") -> bool:
    """Reject standalone refusals while allowing papers to discuss refusal language."""
    return not _SOURCE_REFUSAL.search(source) and bool(_RESPONSE_REFUSAL.search(text))


def has_unwanted_translation_prefix(text: str, source: str = "") -> bool:
    """Reject chat-style prefaces without rejecting a paper that quotes one."""
    return not _UNWANTED_TRANSLATION_PREFIX.search(source) and bool(
        _UNWANTED_TRANSLATION_PREFIX.search(text)
    )


def _check_translation_content(text: str) -> bool:
    folded = text.casefold()
    negated_causal_claim = bool(
        re.search(
            r"(?:不|未|无|没|非|不能|无法|尚未).{0,8}因果|因果.{0,8}(?:不|未|无|没|非)",
            folded,
        )
    )
    uncertainty = any(
        term in folded
        for term in (
            "不确定",
            "不明确",
            "不清楚",
            "尚未确定",
            "未能确定",
            "证据不足",
            "尚无定论",
        )
    )
    return _has_han(text) and negated_causal_claim and uncertainty


def _validate_translation_field(source: str, translated: str, field: str) -> None:
    if not source:
        if translated:
            raise ServiceError(
                "MODEL_OUTPUT_INVALID", f"The model added content to the empty {field} field.", 422
            )
        return
    if has_unwanted_translation_prefix(translated, source):
        raise ServiceError(
            "MODEL_OUTPUT_INVALID", f"The model added a translation label to the {field}.", 422
        )
    if not translated or _is_refusal(translated, source):
        raise ServiceError("MODEL_REFUSED", f"The model did not translate the {field} field.", 422)
    if len(translated) > max(80000, len(source) * 8):
        raise ServiceError("MODEL_OUTPUT_TOO_LARGE", f"The translated {field} is too long.", 422)
    if len(source) >= 80 and len(translated) < len(source) * 0.2:
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE", f"The translated {field} appears incomplete.", 422
        )
    if source_was_echoed(source, translated):
        raise ServiceError(
            "MODEL_LANGUAGE_MISMATCH", f"The model returned the {field} mostly unchanged.", 422
        )
    unprotected, _ = protect(source, secrets.token_hex(6))
    source_words = re.findall(r"[A-Za-z]{2,}", MARKER_PATTERN.sub(" ", unprotected))
    if source_words and not _has_han(translated):
        raise ServiceError(
            "MODEL_LANGUAGE_MISMATCH", f"The {field} is not in Simplified Chinese.", 422
        )
    if field == "title" and len(source_words) >= 3 and _han_count(translated) < 2:
        raise ServiceError("MODEL_OUTPUT_INCOMPLETE", "The translated title is incomplete.", 422)
