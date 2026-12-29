"""Translate the plan, checking identities and reusing only validated row outputs."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from scisvc.classification.rows import (
    INPUT_ROWS_DELIMITER,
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
    _KEYWORD_LIST_GUIDANCE,
    PARAGRAPH_PROMPT,
    paper_context,
)
from scisvc.translation.roles import marker_guidance
from scisvc.translation.source import (
    close_caption_references,
    fold_style_echo,
    render_inline_values,
)

if TYPE_CHECKING:
    from scisvc.translation.translator import BoundedOpenAITranslator

from scisvc.translation.fragments import translate_continuation, translate_title
from scisvc.translation.headings import heading_hint
from scisvc.translation.paragraphs import validate_candidate
from scisvc.translation.recovery import restore_model_text
from scisvc.translation.routing import plan_batch


def _complete_rows(
    session: BoundedOpenAITranslator,
    prefix: str,
    model_rows: list[dict],
    markers: dict[int, dict[str, str]],
) -> dict[int, str]:
    guidance, notes = heading_hint(session.heading_contexts, model_rows)
    titles = session._restore_input_spaces(paper_context(prefix))
    # Keep the shape to be translated independent of optional reference
    # data. All layout and formula metadata stay outside the output schema.
    inputs = {str(row["id"]): row["input"] for row in model_rows}
    references = {
        str(row["id"]): {k: v for k, v in row.items() if k not in {"id", "input"}}
        for row in model_rows
    }
    user_prompt = (
        (titles + "\n" if titles else "")
        + notes
        + "Reference only, by row ID:\n"
        + json.dumps(references, ensure_ascii=False, separators=(",", ":"))
        + "\n"
        + INPUT_ROWS_DELIMITER
        + "\n"
        + json.dumps(inputs, ensure_ascii=False, separators=(",", ":"))
    )
    messages = [
        {
            "role": "system",
            "content": PARAGRAPH_PROMPT
            + marker_guidance(markers[row["id"]] for row in model_rows)
            + guidance
            + (
                _KEYWORD_LIST_GUIDANCE
                if any(layout_label(row) == KEYWORD_LIST_LABEL for row in model_rows)
                else ""
            ),
        },
        {"role": "user", "content": user_prompt},
    ]
    response = session._completion(messages, json_mode=False, request_kind="paragraph_batch")
    parsed = model_json(response)
    if (
        not isinstance(parsed, dict)
        or parsed.keys() != inputs.keys()
        or any(not isinstance(text, str) for text in parsed.values())
    ):
        raise ServiceError(
            "MODEL_OUTPUT_INVALID",
            "The paragraph translator must return a string for every input ID and no other fields.",
            422,
        )
    return {row["id"]: parsed[str(row["id"])] for row in model_rows}


def translate_batch(session: BoundedOpenAITranslator, prefix: str, source_rows: list[dict]) -> str:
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
        parsed = _complete_rows(session, prefix, plan.model_rows, plan.marker_maps)
        for row_id, candidate in parsed.items():
            source_row = source_rows_by_id[row_id]
            source = source_row["input"]
            context = plan.contexts[row_id]
            label = context.label
            try:
                if annotation := context.annotation:
                    translated_annotation, _candidate = restore_model_text(
                        session,
                        candidate,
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
                        candidate,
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
        label = plan.contexts[row_id].label
        if label != plan.contexts[representative_id].label:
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
                    layout_label=label,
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
    terms = session.terminology.entries
    for source_row in source_rows:
        row_id = source_row["id"]
        translated = (
            title_translations[row_id]
            if row_id in title_translations
            else source_row["input"]
            if row_id in plan.exact_preserved_rows
            else model_translations[row_id]
        )
        if translated != source_row["input"]:
            translated = fold_style_echo(source_row["input"], translated, terms)
            translated = render_inline_values(
                source_row["input"], translated, plan.contexts[row_id].formulas
            )
        output_rows.append({"id": row_id, "output": translated})
    close_caption_references(source_rows, output_rows, plan.contexts)
    return json.dumps(output_rows, ensure_ascii=False, separators=(",", ":"))
