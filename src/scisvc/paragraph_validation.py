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
    _is_section_heading,
    is_author_line,
    plain_text,
)
from scisvc.content_classification import (
    _should_translate as should_translate_row,
)
from scisvc.errors import ServiceError
from scisvc.protection import protect
from scisvc.text_shape import FUNCTION_WORDS, HEADING_WORDS, MARKER_PATTERN
from scisvc.translation_quality import (
    _han_count,
    _has_han,
    _is_identifier_word,
    _is_refusal,
    _looks_like_repeated_placeholder,
    _repeated_cjk_term_before_enumeration,
    _untranslated_english_fragments,
    _validate_preserved_numbers,
    _validate_rich_tags,
    _validate_sentence_completeness,
    has_unwanted_translation_prefix,
    required_han_count,
    retained_name_credit,
    source_was_echoed,
)


def _section_heading_span_echoed(source: str, translated: str) -> bool:
    source_text = plain_text(source)
    if not _is_section_heading(source_text):
        return False
    source_words = tuple(word.casefold() for word in re.findall(r"[A-Za-z][A-Za-z-]*", source_text))
    output_words = tuple(
        word.casefold() for word in re.findall(r"[A-Za-z][A-Za-z-]*", plain_text(translated))
    )
    return bool(source_words) and any(
        output_words[start : start + len(source_words)] == source_words
        for start in range(len(output_words) - len(source_words) + 1)
    )


def _paper_title_echoed(source: str, translated: str) -> bool:
    def title_words(value: str) -> tuple[tuple[str, bool], ...]:
        # Keep identifiers such as SQuAD v1.1 intact rather than turning
        # their numeric suffix into a false two-word title fragment.
        # Each word also carries whether it is an identifier (internal
        # capital, acronym, short abbreviation): a retained dataset or
        # method name in a translated heading ("4.3. ImageNet-LT上的结果")
        # is faithful output, not copied prose, so identifier words do
        # not count toward the copied-content evidence below.
        words = []
        for token in re.findall(
            r"[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*", plain_text(value)
        ):
            if any(char.isdigit() for char in token):
                continue
            for part in re.split(r"[.-]", token):
                if part:
                    words.append((part.casefold(), _is_identifier_word(part)))
        return tuple(words)

    source_pairs = title_words(source)
    if len(source_pairs) < 2:
        return False
    source_words = tuple(word for word, _identifier in source_pairs)
    output_words = tuple(word for word, _identifier in title_words(translated))
    source_content = [
        word
        for word, identifier in source_pairs
        if word not in FUNCTION_WORDS and not identifier
    ]
    display_words = re.findall(r"[A-Za-z]+", plain_text(source))
    retained_entity_suffix_length = 0
    for start, word in enumerate(display_words):
        suffix = display_words[start:]
        if (
            word.casefold() == "the"
            and len(suffix) == 4
            and all(token.istitle() or token.isupper() for token in suffix[1:])
            and all(token.casefold() not in FUNCTION_WORDS for token in suffix[1:])
        ):
            retained_entity_suffix_length = len(suffix)
            break
    if not source_content:
        return False

    def appears(phrase: tuple[str, ...]) -> bool:
        return any(
            output_words[index : index + len(phrase)] == phrase
            for index in range(len(output_words) - len(phrase) + 1)
        )

    # A complete echoed title is always a failure. In a longer title,
    # only meaningful copied suffixes are evidence: a short named entity
    # embedded in the translated title is allowed to remain unchanged.
    if appears(source_words):
        return True
    for source_start in range(1, len(source_words)):
        suffix = source_words[source_start:]
        content_suffix = [
            word
            for word, identifier in source_pairs[source_start:]
            if word not in FUNCTION_WORDS and not identifier
        ]
        if len(content_suffix) < 2:
            continue
        # A terminal "The <proper name>" entity is allowed to remain in
        # English. Also exempt its shorter nested suffixes, not just the
        # complete entity phrase.
        if retained_entity_suffix_length and source_start >= (
            len(source_words) - retained_entity_suffix_length
        ):
            continue
        coverage = len(content_suffix) / len(source_content)
        if len(content_suffix) == 2:
            meaningful = coverage >= 0.4 and len(source_content) <= 5
        else:
            meaningful = coverage > 0.5
        if meaningful and appears(suffix):
            return True
    return False


def _untranslated_keyword_terms(source: str, translated: str) -> list[str]:
    source_terms = re.split(r"[,，;；]\s*", plain_text(source))
    output_terms = re.split(r"[,，;；]\s*", plain_text(translated))
    source_by_folded = {term.strip().casefold(): term.strip() for term in source_terms}
    untranslated = []
    for output_term in output_terms:
        term = output_term.strip()
        words = re.findall(r"[A-Za-z0-9]+", term)
        if not words:
            continue
        source_term = source_by_folded.get(term.casefold())
        untranslated_words = [
            word
            for word in words
            if not (
                (word.isalpha() and word.isupper())
                or any(character.isdigit() for character in word)
            )
        ]
        if not untranslated_words:
            continue
        unchanged_person_name = (
            source_term == term
            and is_author_line(source_term, allow_single=True)
            and not any(
                word.casefold() in HEADING_WORDS
                or word.casefold().removesuffix("s") in HEADING_WORDS
                for word in words
            )
        )
        if not unchanged_person_name:
            untranslated.append(term)
    return untranslated


def validate_paragraph(
    source: str,
    translated: str,
    *,
    layout_label: str = "",
    required: bool = False,
    minimum_han_source: str | None = None,
    integrity_only: bool = False,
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
    if integrity_only:
        return
    if _looks_like_repeated_placeholder(source, translated):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The model repeated a short phrase instead of translating the paragraph.",
            422,
        )
    if not (required or should_translate_row(source, layout_label)):
        return
    if _repeated_cjk_term_before_enumeration(source, translated):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The model duplicated a translated term before an enumeration.",
            422,
        )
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
        if layout_label != KEYWORD_LIST_LABEL and (
            source_was_echoed(source, translated)
            or _section_heading_span_echoed(source, translated)
            or (layout_label == "title" and _paper_title_echoed(source, translated))
        ):
            raise ServiceError(
                "MODEL_LANGUAGE_MISMATCH",
                "The model returned a paragraph mostly unchanged.",
                422,
                details={"language_mismatch": True},
            )
        residual_english = _untranslated_english_fragments(source, translated)
    if layout_label == KEYWORD_LIST_LABEL:
        untranslated_keywords = _untranslated_keyword_terms(source, translated)
        if untranslated_keywords:
            raise ServiceError(
                "MODEL_OUTPUT_INCOMPLETE",
                "The keyword list retains untranslated English phrases.",
                422,
                details={"untranslated_keyword_terms": untranslated_keywords},
            )
        # Keyword rows have a term-aware completeness check above. The
        # generic prose residual checker has no comma-term context and
        # can mistake a retained proper name (for example "New York")
        # for an untranslated common word.
        residual_english = []
    if residual_english:
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The translated paragraph contains untranslated English prose.",
            422,
            details={"untranslated_english_fragments": residual_english},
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
