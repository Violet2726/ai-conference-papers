"""Paragraph-level translation validation, shared by execution and inspection.

The translator validates each paragraph before returning it to the
engine; output inspection re-validates the tracked paragraphs after
the run. Both must apply exactly the same rules, so the check lives
in one place above content classification and translation quality
instead of inside the engine adapter.
"""

import re

from scisvc.classification.annotations import inline_annotation_parts
from scisvc.classification.decision import _is_section_heading, classify_row
from scisvc.classification.people import is_author_line
from scisvc.classification.rows import fixed_label
from scisvc.classification.surface import KEYWORD_LIST_LABEL, plain_text
from scisvc.errors import ServiceError
from scisvc.protection import protect
from scisvc.quality.fields import (
    _is_refusal,
    _validate_sentence_completeness,
    has_unwanted_translation_prefix,
    validate_text_integrity,
)
from scisvc.quality.language import (
    _han_count,
    _has_han,
    _is_identifier_word,
    _looks_like_repeated_placeholder,
    required_han_count,
    retained_name_credit,
    source_was_echoed,
)
from scisvc.quality.residual import (
    _repeated_cjk_term_before_enumeration,
    _untranslated_english_fragments,
)
from scisvc.text_shape import (
    ENGINE_PLACEHOLDER_PATTERN,
    LAYOUT_TOKEN_PATTERN,
    MARKER_PATTERN,
    is_uppercase_heading,
    uppercase_styled_ranges,
)
from scisvc.vocabulary import FUNCTION_WORDS, HEADING_WORDS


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
        for token in re.findall(r"[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*", plain_text(value)):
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
        word for word, identifier in source_pairs if word not in FUNCTION_WORDS and not identifier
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
    required: bool | None = None,
    minimum_han_source: str | None = None,
    integrity_only: bool = False,
    literal_values: list[str] | None = None,
) -> None:
    # ``literal_values`` carries the quoted-literal judgement made on
    # a serialization that still shows its evidence (template slots,
    # style runs) when ``source`` itself has had that apparatus
    # stripped, as the coverage gate strips engine placeholders.
    # None derives the judgement from ``source`` directly, which is
    # the form every execution path validates in.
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
    validate_text_integrity(source, translated)
    if integrity_only:
        return
    if _looks_like_repeated_placeholder(source, translated):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The model repeated a short phrase instead of translating the paragraph.",
            422,
        )
    if required is None:
        required = classify_row(source, layout_label).should_translate
    if not required:
        return
    if _repeated_cjk_term_before_enumeration(source, translated):
        raise ServiceError(
            "MODEL_OUTPUT_INCOMPLETE",
            "The model duplicated a translated term before an enumeration.",
            422,
        )
    annotation_parts = inline_annotation_parts(source)
    if annotation_parts is not None:
        # The expression before the annotation is notation and must
        # survive verbatim; the annotation is prose and must
        # translate. The same split routed the row, so validation
        # cannot demand a different ownership than translation used.
        source_prefix, opening, source_annotation, _closing = annotation_parts
        if opening == "(":
            match = re.search(r"[(\uFF08]([^()\uFF08\uFF09]*)[)\uFF09]\s*$", translated)
            if match is None:
                raise ServiceError(
                    "MODEL_OUTPUT_INCOMPLETE",
                    "The model removed an inline annotation.",
                    422,
                )
            translated_prefix = translated[: match.start()]
            translated_annotation = match.group(1)
        else:
            if "//" not in translated:
                raise ServiceError(
                    "MODEL_OUTPUT_INCOMPLETE",
                    "The model removed an inline annotation.",
                    422,
                )
            translated_prefix, translated_annotation = translated.rsplit("//", 1)
            source_prefix = source_prefix.removesuffix("//")
        if re.sub(r"\s+", "", source_prefix) != re.sub(r"\s+", "", translated_prefix):
            raise ServiceError(
                "MODEL_OUTPUT_INCOMPLETE",
                "The model changed the expression before an inline annotation.",
                422,
            )
        if source_was_echoed(source_annotation, translated_annotation) or not _has_han(
            translated_annotation
        ):
            raise ServiceError(
                "MODEL_LANGUAGE_MISMATCH",
                "The model did not translate the inline annotation.",
                422,
                details={"language_mismatch": True},
            )
        residual_english = _untranslated_english_fragments(
            source_annotation, translated_annotation, literal_values
        )
    else:
        # A name-only capital heading ("7.1 ADAMAX") has no Han
        # requirement and may faithfully stay in the source
        # language; the echo gate must not contradict that floor.
        # Title-case headings keep the gate even at a zero floor.
        name_only_heading = is_uppercase_heading(source) and not uppercase_styled_ranges(
            plain_text(source)
        )
        if (
            layout_label != KEYWORD_LIST_LABEL
            and not name_only_heading
            and (
                source_was_echoed(source, translated)
                or _section_heading_span_echoed(source, translated)
                or (layout_label == "title" and _paper_title_echoed(source, translated))
            )
        ):
            raise ServiceError(
                "MODEL_LANGUAGE_MISMATCH",
                "The model returned a paragraph mostly unchanged.",
                422,
                details={"language_mismatch": True},
            )
        residual_english = _untranslated_english_fragments(source, translated, literal_values)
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
    if layout_label == "fallback_line" and ENGINE_PLACEHOLDER_PATTERN.search(source):
        visible_prose = LAYOUT_TOKEN_PATTERN.sub(" ", source)
        if len(re.findall(r"[A-Za-z]", visible_prose)) <= 4:
            # A complete mathematical instruction can be one Chinese
            # character ("Let {v1}" -> "令 {v1}"). The Han threshold
            # is normally computed from the prose-only slice, where the
            # formula marker that identifies this case was removed.
            minimum_han = min(minimum_han, 1)
    plain_source, _ = protect(source)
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
    # A complete structural label can be just one Han character. Require
    # the exact rendering and still enforce all integrity checks above.
    if han_count + credit < minimum_han and translated != fixed_label(source.strip(), layout_label):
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
