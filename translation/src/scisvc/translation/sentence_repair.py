"""Retry short lines and balanced sentence pieces with targeted instructions."""

from __future__ import annotations

import json
from collections import Counter
from typing import TYPE_CHECKING

from scisvc.errors import ServiceError
from scisvc.json_input import model_json
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import restore
from scisvc.quality.rich_text import fit_formula_styles
from scisvc.text_shape import MARKER_PATTERN
from scisvc.translation.markers import model_prose
from scisvc.translation.pieces import (
    _MAX_DECOMPOSITION_PIECES,
    _piece_failure_feedback,
    intact_sentences,
    sentence_frames,
)
from scisvc.translation.prompts import (
    _MARKER_CONTRACT,
    ACADEMIC_TRANSLATION_PROMPT,
    _complete_terminal_math_quantifier,
)

if TYPE_CHECKING:
    from scisvc.translation.translator import BoundedOpenAITranslator

from scisvc.translation.recovery import marker_feedback, restore_model_text
from scisvc.translation.reuse import repair_key
from scisvc.translation.roles import marker_guidance


def repair_short_line(
    session: BoundedOpenAITranslator,
    source: str,
    protected_source: str,
    markers: dict[str, str],
    *,
    layout_label: str = "",
    minimum_han_source: str | None = None,
) -> str | None:
    # The echoed candidate is deliberately not sent: anchoring on it
    # is what made the first repair echo again. The request carries
    # only the protected source and an explicit Han requirement.
    prose = model_prose(protected_source, markers, layout_label=layout_label)
    response = session._completion(
        [
            {
                "role": "system",
                "content": (
                    f"Translate academic writing faithfully from {session.lang_in} "
                    f"to {session.lang_out}. " + ACADEMIC_TRANSLATION_PROMPT + " "
                    "Translate only this one short line, such as a heading or "
                    "label. The output must be Simplified Chinese and must "
                    "contain Han characters; never return the English source "
                    "unchanged. "
                    + _MARKER_CONTRACT
                    + marker_guidance([prose.markers])
                    + " Return a JSON "
                    'object with one string field named "translation".'
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "protected_source": prose.text,
                        "expected_markers": list(prose.markers),
                        **session.terminology.context(prose.text, prose.markers),
                    },
                    ensure_ascii=False,
                ),
            },
        ],
        json_mode=True,
        request_kind="paragraph_short_line_repair",
    )
    parsed = model_json(response)
    if (
        not isinstance(parsed, dict)
        or set(parsed) != {"translation"}
        or not isinstance(parsed["translation"], str)
    ):
        session._record_repair_diagnostic(
            {"stage": "short_line_repair_structure_invalid", "source_characters": len(source)}
        )
        return None
    try:
        translated, _candidate = restore_model_text(
            session, prose.wrap(parsed["translation"]), protected_source, markers
        )
        translated = fit_formula_styles(source, translated.strip())
        translated = _complete_terminal_math_quantifier(source, translated)
        validate_paragraph(
            source,
            translated,
            layout_label=layout_label,
            minimum_han_source=minimum_han_source,
        )
    except ServiceError as error:
        session.check_repairable(error)
        session._record_repair_diagnostic(
            {
                "stage": "short_line_repair_failed",
                "error_code": error.code,
                "error_details": error.details,
                "source_characters": len(source),
            }
        )
        return None
    session._record_repair_diagnostic(
        {"stage": "short_line_repair_succeeded", "source_characters": len(source)}
    )
    return translated


def translate_piece(
    session: BoundedOpenAITranslator,
    piece: str,
    piece_markers: dict[str, str],
    *,
    neighbours: dict[str, str],
    opening: str,
    closing: str,
    layout_label: str,
    piece_index: int,
    piece_count: int,
    formulas: dict[str, str] | None = None,
    draft: str = "",
) -> str | None:
    # One bounded second attempt for a failed piece, carrying the
    # deterministic check's verdict back to the model. A dense
    # paragraph once failed a whole paper because one sentence
    # piece repeated the same protected-content mismatch twice
    # (batch row, then engine fallback row) with no feedback ever
    # reaching the model; discarding every already-translated
    # piece for that is waste, and re-asking the whole paragraph
    # is the deterministic failure decomposition exists to avoid.
    prose = model_prose(
        piece, piece_markers, layout_label=layout_label, fragment=bool(opening or closing)
    )
    context = session.terminology.context(prose.text, prose.markers, formulas)
    # A failed paragraph can reach the same decomposition again via
    # the layout engine's fallback. Reuse only validated pieces with
    # identical instructions, layout, glyphs, neighbours and vocabulary.
    # The assembled paragraph still passes the complete validation below.
    key = repair_key(
        piece, piece_markers, neighbours, opening, closing, layout_label, formulas, context
    )
    if saved := session.translations.piece(key):
        return saved

    def checked(candidate: str) -> str:
        text, _ = restore_model_text(session, candidate, piece, piece_markers, formulas=formulas)
        original = restore(piece, piece_markers)
        text = fit_formula_styles(original, text.strip())
        validate_paragraph(
            opening + original + closing,
            opening + text + closing,
            layout_label=layout_label,
            # A clause may end inside a caption. Measure only its prose here.
            # The complete label and description are checked after reassembly.
            minimum_han_source=(
                restore(prose.text, prose.markers) if prose.left or prose.right else None
            ),
        )
        return text

    if draft:
        # The original batch may have supplied additional context. Do not
        # publish this local draft as a reusable sentence in another batch.
        try:
            return checked(draft)
        except ServiceError as error:
            session.check_repairable(error)
    feedback = ""
    for attempt in range(2):
        response = session._completion(
            [
                {
                    "role": "system",
                    "content": (
                        f"Translate academic writing faithfully from {session.lang_in} "
                        f"to {session.lang_out}. " + ACADEMIC_TRANSLATION_PROMPT + " "
                        "Translate only the part in protected_source, one part of a longer "
                        "paragraph given in paragraph_context for terminology and "
                        "reference only; do not translate the context. "
                        + _MARKER_CONTRACT
                        + marker_guidance([prose.markers])
                        + feedback
                        + " Return a JSON "
                        'object with one string field named "translation".'
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "protected_source": prose.text,
                            "paragraph_context": neighbours,
                            "expected_markers": list(prose.markers),
                            **context,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            json_mode=True,
            request_kind="paragraph_sentence_repair",
        )
        parsed = model_json(response)
        if (
            not isinstance(parsed, dict)
            or set(parsed) != {"translation"}
            or not isinstance(parsed["translation"], str)
        ):
            session._record_repair_diagnostic(
                {
                    "stage": "sentence_structure_invalid",
                    "piece_index": piece_index,
                    "piece_count": piece_count,
                    "piece_characters": len(piece),
                    "attempt": attempt,
                }
            )
            return None
        try:
            piece_translation = checked(prose.wrap(parsed["translation"]))
            session.translations.remember_piece(key, piece_translation)
            return piece_translation
        except ServiceError as piece_error:
            session.check_repairable(piece_error)
            session._record_repair_diagnostic(
                {
                    "stage": "sentence_piece_failed",
                    "error_code": piece_error.code,
                    "error_details": piece_error.details,
                    "piece_index": piece_index,
                    "piece_count": piece_count,
                    "piece_characters": len(piece),
                    "piece_marker_count": len(piece_markers),
                    "piece_output_characters": len(parsed["translation"]),
                    "attempt": attempt,
                }
            )
            if attempt == 1:
                return None
            feedback = _piece_failure_feedback(piece_error)
            extras = Counter(MARKER_PATTERN.findall(parsed["translation"])) - Counter(
                prose.markers.keys()
            )
            if extras:
                context = {**context, "extra_markers": list(extras.elements())}
                feedback += marker_feedback(prose.text, prose.markers, extras)
            omitted = [m for m in prose.markers if m not in parsed["translation"]]
            if omitted:
                context = {**context, "omitted_markers": omitted}
                feedback += (
                    " Your draft omitted the slots listed in omitted_markers. "
                    "Keep each exact slot with its own translated referent. "
                    "Notation hints never replace a slot."
                )
    return None


def translate_by_sentence(
    session: BoundedOpenAITranslator,
    source: str,
    protected_source: str,
    markers: dict[str, str],
    *,
    draft: str = "",
    layout_label: str = "",
    minimum_han_source: str | None = None,
    formulas: dict[str, str] | None = None,
) -> str | None:
    pieces = sentence_frames(protected_source, markers)
    if len(pieces) < 2 or len(pieces) > _MAX_DECOMPOSITION_PIECES:
        session._record_repair_diagnostic(
            {
                "stage": "sentence_decomposition_unavailable",
                "source_characters": len(source),
                "piece_count": len(pieces),
            }
        )
        return None
    drafts = intact_sentences(pieces, protected_source, markers, draft)
    translated_pieces: list[str] = []
    for piece_index, (opening, piece, closing) in enumerate(pieces):
        # Context from other slices must not supply copyable marker IDs.
        neighbours = {
            role: MARKER_PATTERN.sub("…", pieces[index][1])
            for role, index in (("before", piece_index - 1), ("after", piece_index + 1))
            if 0 <= index < len(pieces)
        }
        piece_markers = {
            marker: original for marker, original in markers.items() if marker in piece
        }
        piece_translation = translate_piece(
            session,
            piece,
            piece_markers,
            neighbours=neighbours,
            opening=opening,
            closing=closing,
            layout_label=layout_label,
            piece_index=piece_index,
            piece_count=len(pieces),
            formulas=formulas,
            draft=drafts.get(piece_index, ""),
        )
        if piece_translation is None:
            return None
        translated_pieces.append(piece_translation)
    translated = translated_pieces[0]
    for piece_translation in translated_pieces[1:]:
        if (
            translated
            and piece_translation
            and translated[-1].isascii()
            and translated[-1].isalnum()
            and piece_translation[0].isascii()
            and piece_translation[0].isalnum()
        ):
            translated += " "
        translated += piece_translation
    translated = _complete_terminal_math_quantifier(source, translated.strip())
    try:
        validate_paragraph(
            source,
            translated,
            layout_label=layout_label,
            minimum_han_source=minimum_han_source,
        )
    except ServiceError as whole_error:
        session._record_repair_diagnostic(
            {
                "stage": "sentence_whole_validation_failed",
                "error_code": whole_error.code,
                "piece_count": len(pieces),
                "source_characters": len(source),
            }
        )
        return None
    return translated
