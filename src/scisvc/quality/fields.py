"""Check refusal, meaning-bearing title qualifiers and sentence coverage for each field."""

import re

from scisvc.errors import ServiceError
from scisvc.protection import protect
from scisvc.quality.language import (
    _han_count,
    _has_han,
    _looks_like_repeated_placeholder,
    required_han_count,
    retained_name_credit,
    source_was_echoed,
)
from scisvc.quality.numbers import _validate_preserved_numbers
from scisvc.quality.residual import _unexpected_english_tokens
from scisvc.quality.rich_text import _validate_rich_tags
from scisvc.text_shape import CODE_PATTERN, MARKER_PATTERN

ACADEMIC_CHINESE_GUIDANCE = (
    "请按中文学术论文的行文习惯表达。先理清每个动作的主体、对象和条件，再组织句子。"
    "长定语可拆成短句，列举时先交代共同的主干，再让各项与编号对应。"
    "比较要明确谁在什么条件下优于谁，严守原文的肯定程度、适用范围、否定和不确定性。"
    "保留限制、可能性和程度的差别，勿把相对结论绝对化，也勿把改善幅度当成统计显著性。"
    "英文拼写的数量也要译出准确数值，保留计数对象、范围与单位。"
    "采用该领域通行的译法，同一概念前后一致。区分概率分布与分布式计算。"
    "避免照搬英语语序、叠加最高级或补充评价。中文与英文、阿拉伯数字或网址之间留一个空格。"
)


TITLE_COMPLETENESS_GUIDANCE = (
    "Preserve the full scope, task, method, granularity and comparison in the title. "
    "Express the relationship between the task and method in natural Chinese. Keep "
    "every symbol with the property it qualifies. Use established Chinese method "
    "names and Chinese punctuation, without copying English modifier hyphens."
)


_TOKEN_LEVEL_TITLE = re.compile(r"\btoken[-\s]level\b", re.IGNORECASE)


_TOKEN_LEVEL_TITLE_TRANSLATION = re.compile(r"(?:词元(?:级|层级)|token[-\s]level)", re.IGNORECASE)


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


_PROSE_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“'(])")


_PROSE_SENTENCE_ABBREVIATIONS = frozenset(
    {"al", "approx", "cf", "dr", "eq", "fig", "figs", "i.e", "e.g", "no", "sec", "tab", "vs"}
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
    plain = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", plain)
    plain = CODE_PATTERN.sub(" ", plain)
    pieces = [piece.strip() for piece in _PROSE_SENTENCE_BOUNDARY.split(plain.strip())]
    merged: list[str] = []
    for piece in pieces:
        if not piece:
            continue
        previous_word = ""
        if merged:
            words = re.findall(r"[A-Za-z]+(?:\.[A-Za-z]+)?", merged[-1])
            previous_word = words[-1].casefold() if words else ""
        if merged and previous_word in _PROSE_SENTENCE_ABBREVIATIONS:
            merged[-1] = f"{merged[-1]} {piece}"
        else:
            merged.append(piece)
    return sum(
        1
        for piece in merged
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
    the remaining signal, applied only to egregious deficits: at
    least three source prose sentences and fewer than half as many
    translated units. Legitimate merging stays well above that
    line, and a false positive costs one bounded repair that
    retranslates the whole paragraph rather than failing the task.
    """
    source_sentences = _source_prose_sentence_count(source)
    if source_sentences < 3:
        return
    translated_sentences = _translated_sentence_count(translated)
    if translated_sentences * 2 < source_sentences:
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
        and _TOKEN_LEVEL_TITLE.search(source)
        and not _TOKEN_LEVEL_TITLE_TRANSLATION.search(translated)
    ):
        error = ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The translated title omitted the Token-Level qualifier.",
            422,
        )
        error.details = {"missing_title_qualifiers": ["Token-Level"]}
        raise error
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
    unprotected, _ = protect(source)
    source_words = re.findall(r"[A-Za-z]{2,}", MARKER_PATTERN.sub(" ", unprotected))
    if minimum_han and source_words and not _has_han(translated):
        raise ServiceError(
            "MODEL_LANGUAGE_MISMATCH", f"The {field} is not in Simplified Chinese.", 422
        )
    han_count = _han_count(translated)
    credit = retained_name_credit(source, translated, minimum_han)
    if han_count + credit < minimum_han:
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
    if field in {"paragraph", "abstract"}:
        _validate_sentence_completeness(source, translated, field)
