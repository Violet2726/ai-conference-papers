"""Paragraph-level translation validation, shared by execution and inspection.

The translator validates each paragraph before returning it to the
engine; output inspection re-validates the tracked paragraphs after
the run. Both must apply exactly the same rules, so the check lives
in one place above content classification and translation quality
instead of inside the engine adapter.
"""

import re
import secrets

from scisvc.content_classification import (
    KEYWORD_LIST_LABEL,
    _has_residual_english_comment,
    plain_text,
)
from scisvc.content_classification import (
    _should_translate as should_translate_row,
)
from scisvc.errors import ServiceError
from scisvc.translation_quality import (
    MARKER_PATTERN,
    _han_count,
    _has_han,
    _is_refusal,
    _looks_like_repeated_placeholder,
    _untranslated_english_fragments,
    _validate_preserved_numbers,
    _validate_rich_tags,
    _validate_sentence_completeness,
    has_unwanted_translation_prefix,
    protect,
    required_han_count,
    retained_name_credit,
    source_was_echoed,
)


def _untranslated_keyword_terms(translated: str) -> list[str]:
    terms = re.split(r"[,，;；]\s*", plain_text(translated))
    return [
        term.strip()
        for term in terms
        if len(re.findall(r"[A-Za-z]{2,}", term)) >= 2 and not _has_han(term)
    ]


def validate_paragraph(
    source: str,
    translated: str,
    *,
    layout_label: str = "",
    required: bool = False,
    minimum_han_source: str | None = None,
) -> None:
    translated = translated.strip()
    if not translated:
        raise ServiceError("MODEL_OUTPUT_INCOMPLETE", "The model returned an empty paragraph.", 422)
    if len(translated) > max(80000, len(source) * 8):
        raise ServiceError(
            "MODEL_OUTPUT_TOO_LARGE", "The translated paragraph exceeded its output limit.", 422
        )
    if has_unwanted_translation_prefix(translated, source):
        raise ServiceError(
            "MODEL_OUTPUT_INVALID", "The model added a translation label to a paragraph.", 422
        )
    if _is_refusal(translated, source):
        raise ServiceError(
            "MODEL_REFUSED", "The model refused to translate a paper paragraph.", 422
        )
    # Numeric, identifier, and tag integrity apply to every row the
    # model touched, including optional name/venue rows: a translated
    # venue line that drops its year is as wrong as a dropped value in
    # prose. Only the language/completeness demands below are limited
    # to rows that must be translated.
    _validate_preserved_numbers(source, translated)
    _validate_rich_tags(source, translated)
    if _looks_like_repeated_placeholder(source, translated):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The model repeated a short phrase instead of translating the paragraph.",
            422,
        )
    if not (required or should_translate_row(source, layout_label)):
        return
    if _has_residual_english_comment(source):
        source_code, source_comment = source.rsplit("//", 1)
        if "//" not in translated:
            raise ServiceError(
                "MODEL_OUTPUT_INCOMPLETE",
                "The model removed an inline pseudocode comment.",
                422,
            )
        translated_code, translated_comment = translated.rsplit("//", 1)
        if re.sub(r"\s+", "", source_code) != re.sub(r"\s+", "", translated_code):
            raise ServiceError(
                "MODEL_OUTPUT_INCOMPLETE",
                "The model changed pseudocode before an inline comment.",
                422,
            )
        if source_was_echoed(source_comment, translated_comment) or not _has_han(
            translated_comment
        ):
            raise ServiceError(
                "MODEL_LANGUAGE_MISMATCH",
                "The model did not translate the inline pseudocode comment.",
                422,
                details={"language_mismatch": True},
            )
        residual_english = _untranslated_english_fragments(source_comment, translated_comment)
    else:
        if source_was_echoed(source, translated):
            raise ServiceError(
                "MODEL_LANGUAGE_MISMATCH",
                "The model returned a paragraph mostly unchanged.",
                422,
                details={"language_mismatch": True},
            )
        residual_english = _untranslated_english_fragments(source, translated)
    if residual_english:
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The translated paragraph contains untranslated English prose.",
            422,
            details={"untranslated_english_fragments": residual_english},
        )
    if layout_label == KEYWORD_LIST_LABEL:
        untranslated_keywords = _untranslated_keyword_terms(translated)
        if untranslated_keywords:
            raise ServiceError(
                "MODEL_OUTPUT_INCOMPLETE",
                "The keyword list retains untranslated English phrases.",
                422,
                details={"untranslated_keyword_terms": untranslated_keywords},
            )
    han_count = _han_count(translated)
    minimum_han = required_han_count(
        source if minimum_han_source is None else minimum_han_source,
        layout_label=layout_label,
    )
    if layout_label == "fallback_line" and re.search(r"\{\s*v\s*\d+\s*\}", source):
        visible_prose = re.sub(r"<[^>]*>|\{\s*v\s*\d+\s*\}", " ", source)
        if len(re.findall(r"[A-Za-z]", visible_prose)) <= 4:
            # A complete mathematical instruction can be one Chinese
            # character ("Let {v1}" -> "令 {v1}"). The Han threshold
            # is normally computed from the prose-only slice, where the
            # formula marker that identifies this case was removed.
            minimum_han = min(minimum_han, 1)
    plain_source, _ = protect(source, secrets.token_hex(8))
    plain_source = MARKER_PATTERN.sub(" ", plain_source)
    # Rows with no Han requirement (identifier-only headings, citation
    # fragments) may faithfully stay in the source language; demanding
    # Han here would contradict the completeness gate below.
    if minimum_han and re.search(r"[A-Za-z]{2,}", plain_source) and not _has_han(translated):
        raise ServiceError(
            "MODEL_LANGUAGE_MISMATCH",
            "The model did not translate the paragraph into Simplified Chinese.",
            422,
            details={"language_mismatch": True},
        )
    credit = retained_name_credit(source, translated, minimum_han)
    if han_count + credit < minimum_han:
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The translated paragraph appears incomplete.",
            422,
            details={
                "han_characters": han_count,
                "required_han_characters": minimum_han,
                "retained_name_credit": credit,
            },
        )
    if layout_label not in {"title", "fallback_line", KEYWORD_LIST_LABEL}:
        _validate_sentence_completeness(source, translated, "paragraph")
