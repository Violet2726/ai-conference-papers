"""Translate the plan, checking identities and reusing only validated row outputs."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from scisvc.classification.rows import (
    layout_label,
    terminal_formula_prose_source,
)
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
)
from scisvc.errors import ServiceError
from scisvc.json_input import model_json
from scisvc.paragraph_validation import validate_paragraph
from scisvc.translation.prompts import (
    _INPUT_ROWS_DELIMITER,
    _KEYWORD_LIST_GUIDANCE,
    _split_babeldoc_prompt,
    _system_with_paper_boundary,
)
from scisvc.translation.roles import marker_guidance

if TYPE_CHECKING:
    from scisvc.translation.translator import BoundedOpenAITranslator

from scisvc.translation.fragments import translate_continuation, translate_title
from scisvc.translation.headings import heading_hint
from scisvc.translation.paragraphs import validate_candidate
from scisvc.translation.recovery import restore_model_text
from scisvc.translation.routing import plan_batch


def _complete_rows(
    session: BoundedOpenAITranslator,
    system_prompt: str,
    user_prefix: str,
    leading_space: str,
    model_rows: list[dict],
    markers: dict[int, dict[str, str]],
) -> list[dict]:
    guidance, notes = heading_hint(session.heading_contexts, model_rows)
    user_prompt = (
        user_prefix
        + notes
        + _INPUT_ROWS_DELIMITER
        + leading_space
        + json.dumps(model_rows, ensure_ascii=False, separators=(",", ":"))
    )
    messages = [
        {
            "role": "system",
            "content": _system_with_paper_boundary(system_prompt, markers=True)
            + marker_guidance(markers[row["id"]] for row in model_rows)
            + (
                "\nThe notation field shows approximate source glyphs for context only. "
                "Use it to distinguish variables, expressions and citations. Return "
                "the original markers, never copy the readings."
                if any("notation" in row for row in model_rows)
                else ""
            )
            + guidance
            + (
                _KEYWORD_LIST_GUIDANCE
                if any(layout_label(row) == KEYWORD_LIST_LABEL for row in model_rows)
                else ""
            )
            + session.terminology.instruction("\n".join(row["input"] for row in model_rows)),
        },
        {"role": "user", "content": user_prompt},
    ]
    response = session._completion(messages, json_mode=False, request_kind="paragraph_batch")
    parsed = model_json(response)
    if not isinstance(parsed, list) or len(parsed) != len(model_rows):
        raise ServiceError(
            "MODEL_OUTPUT_INVALID",
            "The paragraph translator returned the wrong number of rows.",
            422,
        )
    expected_ids = [row["id"] for row in model_rows]
    if (
        any(
            not isinstance(row, dict)
            or set(row) != {"id", "output"}
            or type(row.get("id")) is not int
            or not isinstance(row.get("output"), str)
            for row in parsed
        )
        or [row["id"] for row in parsed] != expected_ids
    ):
        raise ServiceError(
            "MODEL_OUTPUT_INVALID",
            "The paragraph translator changed IDs, order, or output fields.",
            422,
        )

    return parsed


def translate_batch(
    session: BoundedOpenAITranslator, prefix: str, source_rows: list[dict], leading_space: str
) -> str:
    prompt_parts = _split_babeldoc_prompt(prefix)
    if prompt_parts is None:
        raise ServiceError(
            "MODEL_OUTPUT_INVALID", "BabelDOC sent an unknown paragraph prompt.", 422
        )
    system_prompt, user_prefix = prompt_parts
    # The prefix carries paper-derived context (the first
    # and most recent titles) beside the template rules.
    # Titles bypassed the row input path, so a glued title
    # ("6.3 English ConstituencyParsing") reached the model
    # as context in every batch under it. The same
    # document-evidence restore applies: template words
    # split only on a spaced phrase the paper itself
    # proves, which instruction text does not supply.
    vocabulary = getattr(session, "document_vocabulary", None)
    if vocabulary is not None:
        user_prefix = vocabulary.restore_glued_spaces(user_prefix)
    source_rows_by_id = {row["id"]: row for row in source_rows}

    plan = plan_batch(session, source_rows)
    # A failing title context or row must not discard the
    # rest of the batch: every other row is still translated
    # and cached, so BabelDOC's per-row fallback retry only
    # redoes the row that actually failed. The first error
    # is raised after the whole batch has been processed.
    first_error: ServiceError | None = None
    title_translations: dict[int, str] = {}
    for context in plan.title_contexts:
        ids = context["ids_in_reading_order"]
        if any(row_id in title_translations for row_id in ids):
            if first_error is None:
                first_error = ServiceError(
                    "MODEL_OUTPUT_INVALID",
                    "Title fragments overlap between contexts.",
                    422,
                )
            continue
        # A previous attempt already paid for and validated
        # this title as a whole; its fragments are in the
        # title cache. Reuse them only when every fragment
        # is present -- a partial set cannot prove the
        # whole-title validation still holds.
        cached_parts = {
            row_id: session.translations.title(source_rows_by_id[row_id]["input"]) for row_id in ids
        }
        if all(part is not None for part in cached_parts.values()):
            title_translations.update(cached_parts)
            continue
        try:
            title_translations.update(
                translate_title(
                    session, context, source_rows_by_id, plan.protected_inputs, plan.marker_maps
                )
            )
        except ServiceError as error:
            if first_error is None:
                first_error = error

    model_translations: dict[int, str] = dict(plan.cached_translations)
    for group in plan.continuation_groups:
        parts = session.translations.continuation(group)
        if parts is None:
            try:
                parts = translate_continuation(session, group)
            except ServiceError as error:
                if first_error is None:
                    first_error = error
                continue
            session.translations.remember_continuation(group, parts)
        model_translations.update(parts)

    if plan.model_rows:
        parsed = _complete_rows(
            session, system_prompt, user_prefix, leading_space, plan.model_rows, plan.marker_maps
        )
        for model_row in parsed:
            row_id = model_row["id"]
            source_row = source_rows_by_id[row_id]
            source = source_row["input"]
            label = layout_label(source_row)
            try:
                if annotation := plan.annotations.get(row_id):
                    translated_annotation, _candidate = restore_model_text(
                        session,
                        model_row["output"],
                        plan.protected_inputs[row_id],
                        plan.marker_maps[row_id],
                    )
                    translated = session._assemble_inline_annotation(
                        annotation, translated_annotation, label
                    )
                else:
                    translated = validate_candidate(
                        session,
                        source,
                        plan.protected_inputs[row_id],
                        model_row["output"],
                        plan.marker_maps[row_id],
                        layout_label=label,
                    )
            except ServiceError as error:
                if first_error is None:
                    first_error = error
                continue
            model_translations[row_id] = translated
            session.translations.remember(source, label, translated)
    for row_id, representative_id in plan.duplicate_of.items():
        if representative_id not in model_translations:
            continue
        duplicate_row = source_rows_by_id[row_id]
        representative_row = source_rows_by_id[representative_id]
        if layout_label(duplicate_row) != layout_label(representative_row):
            # The representative was validated under its own
            # label; the duplicate must pass its label's gate
            # before inheriting the translation. A failure
            # raises like any row failure: BabelDOC's per-row
            # fallback then redoes this row, whose cross-label
            # cache lookup fails the same gate and sends it.
            try:
                restored_duplicate = session._restore_input_spaces(duplicate_row["input"])
                validate_paragraph(
                    restored_duplicate,
                    model_translations[representative_id],
                    layout_label=layout_label(duplicate_row),
                    minimum_han_source=terminal_formula_prose_source(restored_duplicate),
                )
            except ServiceError as error:
                if first_error is None:
                    first_error = error
                continue
        model_translations[row_id] = model_translations[representative_id]
    if first_error is not None:
        raise first_error

    output_rows = []
    for source_row in source_rows:
        row_id = source_row["id"]
        translated = (
            title_translations[row_id]
            if row_id in title_translations
            else source_row["input"]
            if row_id in plan.exact_preserved_rows
            else model_translations[row_id]
        )
        output_rows.append(
            {"id": row_id, "output": session.layout_text(source_row["input"], translated)}
        )
    return json.dumps(output_rows, ensure_ascii=False, separators=(",", ":"))
