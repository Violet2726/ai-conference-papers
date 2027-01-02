"""Retry short lines and balanced sentence pieces with targeted instructions."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import named_slot, restore
from scisvc.quality.claims import assignment_evidence
from scisvc.quality.language import prose_gap
from scisvc.quality.numbers import prose_counts
from scisvc.quality.rich_text import fit_formula_styles
from scisvc.text_shape import MARKER_PATTERN, NUMBER_PATTERN, source_sentences
from scisvc.translation.markers import Prose, model_prose
from scisvc.translation.pieces import (
    _MAX_DECOMPOSITION_PIECES,
    _piece_failure_feedback,
    intact_sentences,
    sentence_frames,
)
from scisvc.translation.prompts import (
    _MARKER_CONTRACT,
    ACADEMIC_TRANSLATION_PROMPT,
)

if TYPE_CHECKING:
    from scisvc.translation.translator import BoundedOpenAITranslator

from scisvc.translation.recovery import marker_feedback, repair_text, restore_model_text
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
    draft = repair_text(response)
    if draft is None:
        session._record_repair_diagnostic(
            {"stage": "short_line_repair_structure_invalid", "source_characters": len(source)}
        )
        return None
    try:
        translated, _candidate = restore_model_text(
            session, prose.wrap(draft), protected_source, markers
        )
        translated = fit_formula_styles(source, translated.strip())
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


def _printable_counts(prose: Prose) -> dict[str, str]:
    # Every digit in the printed sentence must belong to a bare count.
    # A neutral name can accompany it only if ordinary spelling recovery
    # can prove each copy. Keep styles, roles and all other values opaque.
    counts = prose_counts(prose.text, prose.markers)
    if not counts or re.search(r"\d", MARKER_PATTERN.sub("", prose.text)):
        return {}
    for token, value in prose.markers.items():
        if not re.fullmatch(r"\[\[V\d+\]\]", token):
            return {}
        if token not in counts and not (
            named_slot(value) and not value.endswith("-") and not re.search(r"\d", value)
        ):
            return {}
    return counts


def _rebind_counts(candidate: str, counts: dict[str, str]) -> str:
    # Reinsert nothing. Only an exact copy of every printed number, in
    # order, can be returned to the ordinary marker and paragraph checks.
    expected = list(counts.values())
    if (
        MARKER_PATTERN.search(candidate)
        or NUMBER_PATTERN.findall(candidate) != expected
        or re.findall(r"\d+", candidate) != expected
        or re.search(r"[\[@/]\d|\d[\]A-Za-z_/]", candidate)
    ):
        raise ServiceError("PROTECTED_CONTENT_MISMATCH", "The printed quantities changed.", 422)
    tokens = iter(counts)
    return NUMBER_PATTERN.sub(lambda _: next(tokens), candidate)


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
    prose = model_prose(
        piece, piece_markers, layout_label=layout_label, fragment=bool(opening or closing)
    )
    context = session.terminology.context(prose.text, prose.markers, formulas)
    # Batch and layout callbacks can reach the same decomposition.
    # A new context or a new draft still gets a fresh check.
    key = repair_key(
        piece, piece_markers, neighbours, opening, closing, layout_label, formulas, context
    )
    tried, saved = session.translations.piece(key)
    if saved is not None:
        return saved

    masked_context = any("…" in value for value in neighbours.values())

    def checked(candidate: str) -> str:
        text, _ = restore_model_text(session, candidate, piece, piece_markers, formulas=formulas)
        original = restore(piece, piece_markers)
        text = fit_formula_styles(original, text.strip())
        # Neighbours contain gaps in place of protected material. A model
        # can translate those sentences instead of the requested one. Never
        # cache their gaps as an acceptable repair of complete prose.
        if masked_context and prose_gap(original, text):
            raise ServiceError(
                "MODEL_OUTPUT_INCOMPLETE",
                "The sentence contains gaps absent from the source.",
                422,
                details={"context_gap": True},
            )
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
    if tried:
        return None
    feedback = ""
    request = prose
    counts: dict[str, str] = {}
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
                        + ("" if counts else _MARKER_CONTRACT + marker_guidance([prose.markers]))
                        + feedback
                        + " Return a JSON "
                        'object with one string field named "translation".'
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "protected_source": request.text,
                            "paragraph_context": neighbours,
                            "expected_markers": list(request.markers),
                            **context,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            json_mode=True,
            request_kind="paragraph_sentence_repair",
        )
        result = repair_text(response)
        if result is None:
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
            candidate = _rebind_counts(result, counts) if counts else result
            piece_translation = checked(prose.wrap(candidate))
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
                    "piece_output_characters": len(result),
                    "attempt": attempt,
                }
            )
            if attempt == 1:
                # Both completed translations failed content validation.
                # Transport errors and malformed replies never reach here.
                session.translations.remember_piece(key, None)
                return None
            details = piece_error.details or {}
            if details.get("context_gap"):
                neighbours = {}
                feedback = (
                    " Translate protected_source alone, without adding surrounding "
                    "sentences or replacing any words with ellipses."
                )
                continue
            if (
                (details.get("detached_quantity") or details.get("missing_marker_count"))
                and not details.get("duplicated_marker_count")
                and (counts := _printable_counts(prose))
            ):
                # The same opaque request can lose the quantity twice. Use the
                # existing final attempt to translate the intact noun phrase.
                request = Prose(restore(prose.text, prose.markers), {})
                context = session.terminology.context(request.text)
                feedback = (
                    "Keep every printed count as digits with the noun it modifies. "
                    "Preserve the scope of each quantity, including subsets and exceptions."
                )
                if counts != prose.markers:
                    feedback += " Copy each technical identifier exactly as printed."
                continue
            feedback = _piece_failure_feedback(piece_error)
            extras = Counter(MARKER_PATTERN.findall(result)) - Counter(prose.markers.keys())
            if extras:
                context = {**context, "extra_markers": list(extras.elements())}
                feedback += marker_feedback(prose.text, prose.markers, extras)
            omitted = [m for m in prose.markers if m not in result]
            if omitted:
                context = {**context, "omitted_markers": omitted}
                feedback += (
                    " Your draft omitted the slots listed in omitted_markers. "
                    "Keep each exact slot with its own translated referent. "
                    "Notation hints never replace a slot."
                )
    return None


def _in_piece(piece: str, markers: dict[str, str]) -> dict[str, str]:
    return {marker: original for marker, original in markers.items() if marker in piece}


def _neighbours(frames: list[tuple[str, str, str]], index: int) -> dict[str, str]:
    # Context from other slices must not supply copyable marker IDs.
    return {
        role: MARKER_PATTERN.sub("…", frames[i][1])
        for role, i in (("before", index - 1), ("after", index + 1))
        if 0 <= i < len(frames)
    }


def _join(translated_pieces: list[str]) -> str:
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
    return translated.strip()


@dataclass(frozen=True, slots=True)
class SentenceRecovery:
    """Keep the actual correspondence until the whole paragraph passes review."""

    frames: list[tuple[str, str, str]]
    parts: list[str]

    @property
    def text(self) -> str:
        return _join(self.parts)

    def conflict(
        self, source: str, markers: dict[str, str], evidence: dict[str, bool]
    ) -> int | None:
        # A split clause or merged frame can move the comparison outside this slice.
        if [piece for _, piece, _ in self.frames] != list(source_sentences(source)):
            return None
        changed = {key for key, ok in evidence.items() if not ok}
        index = None
        for i, ((opening, piece, closing), text) in enumerate(
            zip(self.frames, self.parts, strict=True)
        ):
            original = restore(piece, _in_piece(piece, markers))
            local = assignment_evidence(opening + original + closing, opening + text + closing)
            if all(local.values()):
                continue
            if index is not None or {key for key, ok in local.items() if not ok} != changed:
                return None
            index = i
        return index

    def scope(
        self, index: int, markers: dict[str, str]
    ) -> tuple[str, dict[str, str], dict[str, str]]:
        piece = self.frames[index][1]
        return piece, _in_piece(piece, markers), _neighbours(self.frames, index)

    def replacing(self, index: int, text: str, markers: dict[str, str], layout_label: str) -> str:
        opening, piece, closing = self.frames[index]
        original = restore(piece, markers)
        text = fit_formula_styles(original, text.strip())
        validate_paragraph(
            opening + original + closing, opening + text + closing, layout_label=layout_label
        )
        return _join([*self.parts[:index], text, *self.parts[index + 1 :]])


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
) -> SentenceRecovery | None:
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
        piece_translation = translate_piece(
            session,
            piece,
            _in_piece(piece, markers),
            neighbours=_neighbours(pieces, piece_index),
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
    recovery = SentenceRecovery(pieces, translated_pieces)
    translated = recovery.text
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
    return recovery
