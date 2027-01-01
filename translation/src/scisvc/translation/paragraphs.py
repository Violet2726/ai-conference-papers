"""Validate a candidate, repairing only the damaged row before falling back."""

from __future__ import annotations

from typing import TYPE_CHECKING

from scisvc.classification.decision import classify_row
from scisvc.classification.rows import (
    terminal_formula_prose_source,
)
from scisvc.classification.surface import (
    rejoin_line_break_hyphens,
)
from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import restore
from scisvc.quality.changes import margins_confirmed, misplaced_margin
from scisvc.quality.claims import (
    needs_claim_review,
    reversed_condition,
    reversed_predicate,
)
from scisvc.quality.language import incomplete_clause, unfinished_link
from scisvc.quality.measurements import bind_timings, timing_alignment
from scisvc.quality.results import result_alignment
from scisvc.quality.rich_text import fit_formula_styles, space_rich_boundaries
from scisvc.translation.contents import _render_dotted_leaders
from scisvc.translation.markers import (
    normalize_marker_context,
    restore_marker_labels,
)
from scisvc.translation.pieces import (
    _split_pieces,
)
from scisvc.translation.prompts import (
    _complete_terminal_math_quantifier,
)
from scisvc.translation.source import _restore_source_surface

if TYPE_CHECKING:
    from scisvc.translation.translator import BoundedOpenAITranslator

from scisvc.translation.recovery import (
    repair_translation,
    restore_model_text,
    review_predicate,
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
    # One serialization inside this function: the restored form
    # protection and the model saw. Validating against the raw
    # row extracts different identifiers than the protected
    # input carries ("theImageNet-1k" glued by extraction vs
    # the restored "the ImageNet-1k" whose identifier alone was
    # markerised), so every candidate fails deterministically
    # and repair repeats the same mismatch (CLIP gen-0423 BiT
    # paragraph fell back to English). Retained byte-identical
    # rows never enter here; the optional-row return below
    # already rejoined line-break hyphens rather than echoing
    # the raw row.
    source = session._restore_input_spaces(source, formulas)
    minimum_han_source = terminal_formula_prose_source(source)
    classification = classify_row(source, layout_label)
    if classification.allows_unchanged:
        # Optional bibliographic rows never justify a marker-repair
        # request: an empty, echoed, or marker-damaged result simply
        # retains the source row.
        if candidate.strip() in {"", protected_source.strip(), source.strip()}:
            return rejoin_line_break_hyphens(source)
        try:
            translated = restore(
                normalize_marker_context(candidate, protected_source, markers), markers
            ).strip()
        except ServiceError:
            return rejoin_line_break_hyphens(source)
        try:
            validate_paragraph(
                source,
                translated,
                layout_label=layout_label,
                required=classification.should_translate,
                minimum_han_source=minimum_han_source,
            )
        except ServiceError as error:
            if error.code not in {
                "MODEL_LANGUAGE_MISMATCH",
                "MODEL_OUTPUT_INCOMPLETE",
                "PROTECTED_CONTENT_MISMATCH",
            }:
                raise
            return rejoin_line_break_hyphens(source)
        return _restore_source_surface(
            source, space_rich_boundaries(translated), session.document_text
        )
    validation_details: dict[str, object] | None = None
    try:
        translated, candidate = restore_model_text(
            session, candidate, protected_source, markers, formulas=formulas
        )
    except ServiceError as error:
        if error.code not in {"MODEL_OUTPUT_INVALID", "PROTECTED_CONTENT_MISMATCH"}:
            raise
        validation_details = error.details
        translated = ""

    def checked(text: str) -> str:
        text = fit_formula_styles(source, text)
        text = _complete_terminal_math_quantifier(source, text.strip())

        def check(value: str):
            validate_paragraph(
                source,
                value,
                layout_label=layout_label,
                required=classification.should_translate,
                minimum_han_source=minimum_han_source,
            )

        try:
            check(text)
        except ServiceError as error:
            if not (error.details or {}).get("untranslated_english_fragments"):
                raise
            reduced = session.terminology.collapse_glosses(source, text)
            if reduced == text:
                raise
            check(reduced)
            return reduced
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

    if not translated:
        try:
            repaired = repair_translation(
                session, protected_source, candidate, markers, validation_details=validation_details
            )
            # The repair candidate is model output like any other: route
            # it through marker repair instead of failing the paragraph
            # when the model drops or duplicates a protected marker.
            translated, candidate = restore_model_text(
                session, repaired, protected_source, markers, formulas=formulas
            )
            translated = checked(translated)
        except ServiceError as repair_error:
            if repair_error.code not in {
                "MODEL_OUTPUT_INVALID",
                "MODEL_OUTPUT_INCOMPLETE",
                "MODEL_LANGUAGE_MISMATCH",
                "PROTECTED_CONTENT_MISMATCH",
            }:
                raise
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
            translated = translate_by_sentence(
                session,
                source,
                protected_source,
                markers,
                layout_label=layout_label,
                formulas=formulas,
                minimum_han_source=minimum_han_source,
            )
            if translated is None:
                # A single-sentence short line cannot be decomposed,
                # so an echoed repair leaves it with no fallback at
                # all: one 21-character heading once failed a whole
                # 30-page paper at the coverage gate. One bounded
                # second repair, without feeding the echoed candidate
                # back, is the final stage for this class only. Any
                # failure still raises the original repair error.
                # The same untranslated short line surfaces as
                # MODEL_LANGUAGE_MISMATCH when the model expands the
                # English, as MODEL_OUTPUT_INCOMPLETE with
                # untranslated fragments when it echoes verbatim, and
                # as a bare MODEL_OUTPUT_INCOMPLETE when the model
                # returns nothing at all (a docstring fragment inside
                # a code listing, DPO p.20). All three are the same
                # class: no usable translation of one short line.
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
    # A marker or structural repair can preserve every literal while
    # assigning it to the wrong subject. Review the accepted candidate.
    # An ellipsis alone is reviewable, not proof of an omission. In
    # quoted model answers the source itself may end mid-sentence.
    unfinished = candidate and unfinished_link(source, translated)
    conflict = candidate and not unfinished and reversed_predicate(protected_source, candidate)
    # Sentence recovery discards the bad whole-paragraph candidate. Its
    # restored output still has measurable rates and the fresh translation
    # below needs only the source. Never send the rejected text for review.
    timing = timing_alignment(source, translated) is False
    results = result_alignment(source, translated) is False
    margin = misplaced_margin(source, translated)
    if (
        unfinished
        or timing
        or results
        or margin
        or (conflict and needs_claim_review(source, translated))
    ):
        # The first candidate passed every structural check. Try once,
        # keeping it for review if the edit loses content or introduces
        # a new warning. Never start a cascade of speculative repairs.
        try:
            grouped = bind_timings(protected_source, markers) if timing else None
            prompt, slots = grouped or (protected_source, markers)
            if conflict and not timing and not results and not margin:
                revision = review_predicate(session, candidate, conflict)
            else:
                revision = repair_translation(
                    session,
                    prompt,
                    # Do not prime a new translation with the wrong assignments.
                    "" if timing or results or margin else candidate,
                    slots,
                    validation_details={
                        "incomplete_clause": bool(unfinished),
                        "changed_timing": bool(timing),
                        "changed_results": results,
                        "changed_margin": margin,
                        "bound_rates": bool(grouped),
                    },
                )
            revision = restore_marker_labels(revision, slots)
            revised = restore(normalize_marker_context(revision, prompt, slots), slots)
            revised = fit_formula_styles(source, revised)
            validate_paragraph(
                source,
                revised,
                layout_label=layout_label,
                required=classification.should_translate,
                minimum_han_source=minimum_han_source,
            )
            if (
                not incomplete_clause(source, revised)
                and (not timing or timing_alignment(source, revised) is True)
                and (not results or result_alignment(source, revised) is True)
                and (not margin or margins_confirmed(source, revised))
                and not needs_claim_review(source, revised)
                and not reversed_condition(source, revised)
            ):
                translated = revised
        except ServiceError as error:
            if error.code not in {
                "MODEL_OUTPUT_INVALID",
                "MODEL_OUTPUT_INCOMPLETE",
                "MODEL_LANGUAGE_MISMATCH",
                "PROTECTED_CONTENT_MISMATCH",
            }:
                raise
    return _restore_source_surface(
        source,
        _render_dotted_leaders(source, space_rich_boundaries(translated)),
        session.document_text,
    )
