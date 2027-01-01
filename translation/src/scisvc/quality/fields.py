"""Check refusal, meaning-bearing title qualifiers and sentence coverage for each field."""

import re

from scisvc.classification.rows import fixed_label
from scisvc.errors import ServiceError
from scisvc.protection import protect
from scisvc.quality.language import (
    _han_count,
    _looks_like_repeated_placeholder,
    required_han_count,
    retained_name_credit,
    source_was_echoed,
)
from scisvc.quality.numbers import _validate_preserved_numbers
from scisvc.quality.residual import _unexpected_english_tokens
from scisvc.quality.rich_text import _validate_rich_tags
from scisvc.text_shape import CODE_PATTERN, LAYOUT_TOKEN_PATTERN, MARKER_PATTERN, source_sentences

ACADEMIC_CHINESE_GUIDANCE = (
    "采用准确、自然的中文学术表达，统一题名和正文中的术语。可拆分长句，保持修饰关系和列举次序。"
    "逐项核对主体、对象、起点、终点和条件。单向关系不可改成双向，原文未指明的一端不要补写。"
    "保留范围、否定、可能性与限制。比较时写清基准和优劣方向，明确区分统计显著性与一般改善。"
    "数量须保留计数对象、范围和单位，区分比例、相对变化和倍数。英文拼写的数值也要准确译出。"
    "未指明增减的 from … to … 用中性的“从…到…”，不要根据占位符猜测变化方向。"
    "术语按学科语境翻译，避免逐字硬译。保留比较级和最高级，准确表达当前最佳水平或最新进展。"
    "中文与英文、阿拉伯数字或网址之间留一个空格。"
)


TITLE_COMPLETENESS_GUIDANCE = (
    "Preserve the full scope, task, method, granularity and comparison in the title. "
    "Express the relationship between the task and method in natural Chinese. Keep "
    "every symbol with the property it qualifies. Use established Chinese method "
    "names and Chinese punctuation, without copying English modifier hyphens."
)


# Linguistic units express a scale. General "-level" compounds can be
# idioms, and a faithful translation need not contain a literal level.
_TEXT_GRANULARITY = re.compile(
    r"\b(?:character|subword|token|word|phrase|sentence|paragraph|document)[\s‐‑-]level\b",
    re.IGNORECASE,
)
_GRANULARITY_CUE = re.compile(
    r"粒度|为单位|(?:逐|每|按)(?:个)?(?:[字词句段篇]|标记|文档|token)"
    r"|(?:[字词符元句段篇档牌记]|句子|段落|短语|token)(?:层|级)|\blevel\b",
    re.IGNORECASE,
)


FORMULA_PROSE_GUIDANCE = (
    "When a row mixes mathematical notation with ordinary prose, preserve the "
    "notation and translate every ordinary word on both sides. Keep complete "
    "mathematical qualifiers such as 'for every', 'for each', 'for any', or "
    "'for all' in Chinese even if extraction splits the following noun into "
    "another layout fragment; never translate only the preposition or echo the "
    "qualifier in English."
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


def _is_refusal(text: str, source: str = "") -> bool:
    """Reject standalone refusals while allowing papers to discuss refusal language."""
    return not _SOURCE_REFUSAL.search(source) and bool(_RESPONSE_REFUSAL.search(text))


def has_unwanted_translation_prefix(text: str, source: str = "") -> bool:
    """Reject chat-style prefaces without rejecting a paper that quotes one."""
    return not _UNWANTED_TRANSLATION_PREFIX.search(source) and bool(
        _UNWANTED_TRANSLATION_PREFIX.search(text)
    )


def _source_prose_sentence_count(source: str) -> int:
    """Count prose sentences in the source, ignoring protected values.

    Protection runs first so decimals, citations, and formulas cannot
    create false boundaries. A piece counts only when it carries at
    least three lowercase words, which keeps headings, table labels,
    and identifier fragments out of the count; abbreviation-final
    pieces rejoin their neighbour instead of counting twice.
    """
    plain, _ = protect(source)
    plain = MARKER_PATTERN.sub(" ", plain)
    plain = LAYOUT_TOKEN_PATTERN.sub(" ", plain)
    plain = CODE_PATTERN.sub(" ", plain)
    return sum(
        1
        for piece in source_sentences(plain)
        if sum(1 for word in re.findall(r"[A-Za-z][A-Za-z-]*", piece) if word.islower()) >= 3
    )


def _translated_sentence_count(translated: str) -> int:
    """Count sentence units in a Chinese translation.

    Full stops, question and exclamation marks, and semicolons all
    close a unit: merging two source sentences with a semicolon is
    faithful rendering, not omission. A trailing Han fragment with
    no terminator (a caption ending) counts as one final unit.
    """
    units = len(re.findall(r"[。！？；]", translated))
    tail = re.split(r"[。！？；]", translated)[-1]
    if _han_count(tail) >= 4:
        units += 1
    return units


def _validate_sentence_completeness(source: str, translated: str, field: str) -> None:
    """Reject a translation that drops whole source sentences.

    The Han-volume gate cannot see one dropped sentence inside a
    long paragraph, and a dropped sentence without numbers or
    citations leaves no structural trace. Sentence-unit parity is
    the remaining signal. Keep legitimate sentence merging unless
    fewer than half the units remain or a doubled subject also shows
    that two clauses collapsed together.
    """
    source_sentences = _source_prose_sentence_count(source)
    if source_sentences < 2:
        return
    translated_sentences = _translated_sentence_count(translated)
    # Deleting the second pronoun could conceal an omitted predicate.
    # Let the existing paragraph repair see the deficit and both sentences.
    doubled = (
        translated_sentences < source_sentences
        and re.search(
            r"(?:^|[，。；：！？])\s*(我们|他们|她们|它们|你们)\s*\1(?=[\u3400-\u9fff])", translated
        )
        and not re.search(r"[\u3400-\u9fff]", source)
    )
    if doubled or (source_sentences >= 3 and translated_sentences * 2 < source_sentences):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            f"The translated {field} appears to omit whole sentences.",
            422,
            details={
                "source_sentences": source_sentences,
                "translated_sentences": translated_sentences,
            },
        )


def validate_text_integrity(source: str, translated: str) -> None:
    """Keep values and formatting intact and reject new decoding damage."""
    if translated.count("\ufffd") > source.count("\ufffd"):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The model returned a Unicode replacement character.",
            422,
            details={"replacement_character": True},
        )
    _validate_preserved_numbers(source, translated)
    _validate_rich_tags(source, translated)


def _validate_han_coverage(
    source: str, translated: str, minimum_han: int, field: str, *, layout_label: str | None = None
) -> None:
    # Only inspect the source again if the plain count is insufficient.
    # In particular an identifier-only heading can have a zero minimum.
    han_count = _han_count(translated)
    if han_count >= minimum_han:
        return
    if not han_count:
        plain, _ = protect(source)
        if re.search(r"[A-Za-z]{2,}", MARKER_PATTERN.sub(" ", plain)):
            raise ServiceError(
                "MODEL_LANGUAGE_MISMATCH",
                f"The {field} is not in Simplified Chinese."
                if layout_label is None
                else "The model did not translate the paragraph into Simplified Chinese.",
                422,
                details={"language_mismatch": True} if layout_label is not None else None,
            )
    credit = retained_name_credit(source, translated, minimum_han)
    if han_count + credit >= minimum_han:
        return
    # A complete structural label in a PDF may be a single Han character.
    if layout_label is not None and translated == fixed_label(source.strip(), layout_label):
        return
    raise ServiceError(
        "MODEL_OUTPUT_INCOMPLETE",
        f"The translated {field} appears incomplete.",
        422,
        details={
            "han_characters": han_count,
            "required_han_characters": minimum_han,
            "retained_name_credit": credit,
        },
    )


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
    unexpected_english = _unexpected_english_tokens(source, translated)
    if unexpected_english:
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            f"The translated {field} introduced English prose absent from the source.",
            422,
            details={"unexpected_english_tokens": unexpected_english},
        )
    if (
        field == "title"
        and _TEXT_GRANULARITY.search(source)
        and not _GRANULARITY_CUE.search(translated)
    ):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The translated title appears to omit the text granularity.",
            422,
        )
    validate_text_integrity(source, translated)
    if _looks_like_repeated_placeholder(source, translated):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            f"The model repeated a short phrase instead of translating the {field}.",
            422,
        )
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
    minimum_han = required_han_count(source, field=field)
    _validate_han_coverage(source, translated, minimum_han, field)
    if field in {"paragraph", "abstract"}:
        _validate_sentence_completeness(source, translated, field)
