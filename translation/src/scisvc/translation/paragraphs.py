"""Validate a candidate, repairing only the damaged row before falling back."""

from __future__ import annotations

from typing import TYPE_CHECKING

from scisvc.classification.decision import classify_row
from scisvc.classification.rows import (
    terminal_formula_prose_source,
)
from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import restore
from scisvc.quality.claims import (
    assignment_evidence,
    needs_claim_review,
    neutral_improvement,
    reversed_condition,
)
from scisvc.quality.language import incomplete_clause, unfinished_link
from scisvc.quality.rich_text import fit_formula_styles, space_rich_boundaries
from scisvc.translation.contents import _render_dotted_leaders
from scisvc.translation.markers import (
    normalize_marker_context,
    restore_marker_labels,
)
from scisvc.translation.pieces import (
    _split_pieces,
)
from scisvc.translation.source import _restore_source_surface

if TYPE_CHECKING:
    from scisvc.translation.translator import BoundedOpenAITranslator

from scisvc.translation.recovery import (
    repair_translation,
    restore_model_text,
)
from scisvc.translation.sentence_repair import repair_short_line, translate_by_sentence


def validate_candidate(
    session: BoundedOpenAITranslator,
    source: str,
    protected_source: str,
    candidate: str,
    markers: dict[str, str],
    *,
    layout_label: str = "",
    formulas: dict[str, str] | None = None,
) -> str:
    # Validate the same identifiers that protection and the model saw.
    # Keep the original layout string separately for an unchanged row.
    original = source
    source = session._restore_input_spaces(source, formulas)
    minimum_han_source = terminal_formula_prose_source(source)
    classification = classify_row(source, layout_label)
    if classification.allows_unchanged:
        if candidate.strip() not in {"", protected_source.strip(), source.strip()}:
            try:
                translated = restore(
                    normalize_marker_context(candidate, protected_source, markers), markers
                ).strip()
                validate_paragraph(
                    source,
                    translated,
                    layout_label=layout_label,
                    required=False,
                    minimum_han_source=minimum_han_source,
                )
            except ServiceError as error:
                session.check_repairable(
                    error,
                    {
                        "MODEL_LANGUAGE_MISMATCH",
                        "MODEL_OUTPUT_INCOMPLETE",
                        "PROTECTED_CONTENT_MISMATCH",
                    },
                )
            else:
                return _restore_source_surface(
                    source, space_rich_boundaries(translated), session.document_text
                )
        return session.retained_optional(original, formulas)
    validation_details: dict[str, object] | None = None
    try:
        translated, candidate = restore_model_text(
            session, candidate, protected_source, markers, formulas=formulas
        )
    except ServiceError as error:
        session.check_repairable(error, {"MODEL_OUTPUT_INVALID", "PROTECTED_CONTENT_MISMATCH"})
        validation_details = error.details
        translated = ""

    def checked(text: str) -> str:
        text = fit_formula_styles(source, text)
        # Only exposed prose can justify removing a gloss. A quoted
        # literal or an attribution behind a marker is never evidence.
        text = session.terminology.collapse_glosses(protected_source, text.strip())
        validate_paragraph(
            source,
            text,
            layout_label=layout_label,
            required=classification.should_translate,
            minimum_han_source=minimum_han_source,
        )
        return text

    if translated:
        try:
            translated = checked(translated)
        except ServiceError as error:
            if error.code not in {
                "MODEL_LANGUAGE_MISMATCH",
                "MODEL_OUTPUT_INCOMPLETE",
                "PROTECTED_CONTENT_MISMATCH",
            }:
                raise
            validation_details = error.details
            session.batch_validation_failures[error.code] = (
                session.batch_validation_failures.get(error.code, 0) + 1
            )
            translated = ""

    recovery = None
    if not translated:
        draft = candidate
        try:
            repaired = repair_translation(
                session,
                protected_source,
                candidate,
                markers,
                layout_label=layout_label,
                validation_details=validation_details,
            )
            translated, candidate = restore_model_text(
                session, repaired, protected_source, markers, formulas=formulas
            )
            translated = checked(translated)
        except ServiceError as repair_error:
            session.check_repairable(repair_error)
            # A whole-paragraph repair can fail deterministically on a
            # dense paragraph (many protected values in one request)
            # while each sentence translates cleanly on its own. One
            # bounded decomposition pass is the final stage; it is not
            # a retry loop, and any sentence failure re-raises the
            # original repair error so the paragraph still fails closed.
            session._record_repair_diagnostic(
                {
                    "stage": "paragraph_repair_failed",
                    "error_code": repair_error.code,
                    "error_details": repair_error.details,
                    "source_characters": len(source),
                    "marker_count": len(markers),
                    "layout_label": layout_label or "unknown",
                }
            )
            # Sentence recovery supplies restored text, not one protected
            # candidate. A model must not review the rejected paragraph.
            candidate = ""
            recovery = translate_by_sentence(
                session,
                source,
                protected_source,
                markers,
                draft=draft,
                layout_label=layout_label,
                formulas=formulas,
                minimum_han_source=minimum_han_source,
            )
            translated = recovery.text if recovery else None
            if translated is None:
                # An empty or echoed short line cannot be split. Translate
                # from the source once without anchoring on the bad draft.
                still_untranslated = repair_error.code in {
                    "MODEL_LANGUAGE_MISMATCH",
                    "MODEL_OUTPUT_INCOMPLETE",
                }
                if (
                    still_untranslated
                    and len(source) <= 80
                    and len(_split_pieces(protected_source)) < 2
                ):
                    translated = repair_short_line(
                        session,
                        source,
                        protected_source,
                        markers,
                        layout_label=layout_label,
                        minimum_han_source=minimum_han_source,
                    )
                if translated is None:
                    raise repair_error from None
            session._record_repair_diagnostic(
                {
                    "stage": "sentence_decomposition_succeeded",
                    "source_characters": len(source),
                    "marker_count": len(markers),
                }
            )
    # A structural repair can preserve every literal while
    # assigning it to the wrong subject. Review the accepted candidate.
    # An ellipsis alone is reviewable, not proof of an omission. In
    # quoted model answers the source itself may end mid-sentence.
    unfinished = candidate and unfinished_link(source, translated)
    # Sentence recovery discards the bad whole-paragraph candidate. Its
    # restored output still has measurable rates and the fresh translation
    # below needs only the source. Never send the rejected text for review.
    evidence = assignment_evidence(source, translated)
    conflicts = {f"changed_{name}": True for name, matched in evidence.items() if not matched}
    # Opposite verbs can express the same fact using reciprocal metrics.
    # Only restore a literal improvement here, never guess a sign.
    revision = None
    if candidate and not (unfinished or conflicts):
        revision = neutral_improvement(protected_source, candidate)
    if unfinished or conflicts or (revision and needs_claim_review(source, translated)):
        # The first candidate passed every structural check. Try once,
        # keeping it for review if the edit loses content or introduces
        # a new warning. Never start a cascade of speculative repairs.
        try:
            # A single, independently localised conflict gets the existing
            # review call. Do not regenerate other accepted sentences.
            index = recovery.conflict(protected_source, markers, evidence) if recovery else None
            request, slots, context = protected_source, markers, None
            if recovery and index is not None:
                request, slots, context = recovery.scope(index, markers)
            if revision is None:
                revision = repair_translation(
                    session,
                    request,
                    # Do not prime a new translation with the wrong assignments.
                    "" if conflicts else candidate,
                    slots,
                    paragraph_context=context,
                    layout_label=layout_label,
                    validation_details={"incomplete_clause": bool(unfinished), **conflicts},
                )
            revision = restore_marker_labels(revision, slots)
            revised = restore(normalize_marker_context(revision, request, slots), slots)
            if recovery and index is not None:
                revised = recovery.replacing(index, revised, slots, layout_label)
            revised = checked(revised)
            # A revision must also preserve the other assignments we
            # could verify before the edit. Losing evidence is not a fix.
            if (
                not incomplete_clause(source, revised)
                and not needs_claim_review(source, revised, require_assignments=evidence)
                and not reversed_condition(source, revised)
            ):
                translated = revised
        except ServiceError as error:
            session.check_repairable(error)
    return _restore_source_surface(
        source,
        _render_dotted_leaders(source, space_rich_boundaries(translated)),
        session.document_text,
    )
