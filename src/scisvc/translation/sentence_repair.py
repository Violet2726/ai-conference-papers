"""Retry short lines and balanced sentence pieces with targeted instructions."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from scisvc.errors import ServiceError
from scisvc.json_input import model_json
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import restore
from scisvc.translation.pieces import (
    _MAX_DECOMPOSITION_PIECES,
    _clause_pieces,
    _merge_tag_unbalanced_pieces,
    _piece_failure_feedback,
    _split_pieces,
)
from scisvc.translation.prompts import (
    _MARKER_CONTRACT,
    ACADEMIC_TRANSLATION_PROMPT,
    _complete_terminal_math_quantifier,
    _system_with_paper_boundary,
)

if TYPE_CHECKING:
    from scisvc.translation.translator import BoundedOpenAITranslator

from scisvc.translation.recovery import restore_model_text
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
    response = session._completion(
        [
            {
                "role": "system",
                "content": _system_with_paper_boundary(
                    f"Translate academic writing faithfully from {session.lang_in} "
                    f"to {session.lang_out}. " + ACADEMIC_TRANSLATION_PROMPT + " "
                    "Translate only this one short line, such as a heading or "
                    "label. The output must be Simplified Chinese and must "
                    "contain Han characters; never return the English source "
                    "unchanged. "
                    + _MARKER_CONTRACT
                    + marker_guidance([markers])
                    + " Return a JSON "
                    'object with one string field named "translation".'
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "protected_source": protected_source,
                        "expected_markers": list(markers),
                        **session.terminology.context(protected_source, markers),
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
            session, parsed["translation"], protected_source, markers
        )
        translated = _complete_terminal_math_quantifier(source, translated.strip())
        validate_paragraph(
            source,
            translated,
            layout_label=layout_label,
            minimum_han_source=minimum_han_source,
        )
    except ServiceError as error:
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
    protected_source: str,
    layout_label: str,
    piece_index: int,
    piece_count: int,
) -> str | None:
    # One bounded second attempt for a failed piece, carrying the
    # deterministic check's verdict back to the model. A dense
    # paragraph once failed a whole paper because one sentence
    # piece repeated the same protected-content mismatch twice
    # (batch row, then engine fallback row) with no feedback ever
    # reaching the model; discarding every already-translated
    # piece for that is waste, and re-asking the whole paragraph
    # is the deterministic failure decomposition exists to avoid.
    feedback = ""
    for attempt in range(2):
        response = session._completion(
            [
                {
                    "role": "system",
                    "content": _system_with_paper_boundary(
                        f"Translate academic writing faithfully from {session.lang_in} "
                        f"to {session.lang_out}. " + ACADEMIC_TRANSLATION_PROMPT + " "
                        "Translate only the part in protected_source, one part of a longer "
                        "paragraph given in paragraph_context for terminology and "
                        "reference only; do not translate the context. "
                        + _MARKER_CONTRACT
                        + marker_guidance([piece_markers])
                        + feedback
                        + " Return a JSON "
                        'object with one string field named "translation".'
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "protected_source": piece,
                            "paragraph_context": protected_source,
                            "expected_markers": list(piece_markers),
                            **session.terminology.context(piece, piece_markers),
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
            piece_translation, _piece_candidate = restore_model_text(
                session, parsed["translation"], piece, piece_markers
            )
            piece_translation = piece_translation.strip()
            validate_paragraph(
                restore(piece, piece_markers),
                piece_translation,
                layout_label=layout_label,
            )
            return piece_translation
        except ServiceError as piece_error:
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
    return None


def translate_by_sentence(
    session: BoundedOpenAITranslator,
    source: str,
    protected_source: str,
    markers: dict[str, str],
    *,
    layout_label: str = "",
    minimum_han_source: str | None = None,
) -> str | None:
    pieces = _merge_tag_unbalanced_pieces(_split_pieces(protected_source), markers)
    if len(pieces) < 2 and len(protected_source) > 80:
        pieces = _clause_pieces(protected_source.strip(), markers)
    if len(pieces) < 2 or len(pieces) > _MAX_DECOMPOSITION_PIECES:
        session._record_repair_diagnostic(
            {
                "stage": "sentence_decomposition_unavailable",
                "source_characters": len(source),
                "piece_count": len(pieces),
            }
        )
        return None
    translated_pieces: list[str] = []
    for piece_index, piece in enumerate(pieces):
        piece_markers = {
            marker: original for marker, original in markers.items() if marker in piece
        }
        piece_translation = translate_piece(
            session,
            piece,
            piece_markers,
            protected_source=protected_source,
            layout_label=layout_label,
            piece_index=piece_index,
            piece_count=len(pieces),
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
