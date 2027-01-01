"""Translate the plan, checking identities and reusing only validated row outputs."""

from __future__ import annotations

import json
from itertools import pairwise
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
from scisvc.text_shape import BRACKET_PIECES, MARKER_PATTERN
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
from scisvc.translation.markers import Prose, resolve_acronym_copies
from scisvc.translation.paragraphs import validate_candidate
from scisvc.translation.recovery import restore_model_text
from scisvc.translation.routing import plan_batch

_MATRIX = "[[MATH]]"


def _complete_rows(
    session: BoundedOpenAITranslator,
    prefix: str,
    model_rows: list[dict],
    prose: dict[int, Prose],
) -> dict[int, str]:
    guidance, notes = heading_hint(session.heading_contexts, model_rows)
    titles = session._restore_input_spaces(paper_context(prefix))
    # Keep the shape to be translated independent of optional reference
    # data. All layout and formula metadata stay outside the output schema.
    inputs = {str(r["id"]): r["input"] for r in model_rows}
    markers = {key: value.markers for key, value in prose.items()}
    references = {
        str(row["id"]): {k: v for k, v in row.items() if k not in {"id", "input"}}
        for row in model_rows
    }
    # A native matrix is not a text slot. Let the noun phrase straddle
    # it, then split on a temporary marker and check each side against
    # its own original glyphs. It never reaches the renderer or row cache.
    seams = {}
    for a, b in pairwise(model_rows):
        i, j = str(a["id"]), str(b["id"])
        if (
            i not in inputs
            or b["id"] != a["id"] + 1
            or layout_label(a) != "plain text"
            or layout_label(b) != "plain text"
            or not session.document_vocabulary.matrix_between(inputs[i], inputs[j])
        ):
            continue
        if _MATRIX in inputs[i] or _MATRIX in inputs[j]:
            continue
        seams[i] = j
        inputs[i] += f" {_MATRIX} " + inputs.pop(j)
        other = references.pop(j)
        for key in ("notation", "glossary"):
            if key in other:
                references[i][key] = references[i].get(key, {}) | other[key]
    # A repeated bullet can end the previous batch. Where the closing
    # bracket is the first owned marker, supply the missing subject as
    # context and discard it at that exact marker on the way back.
    leading = {}
    for key, row in inputs.items():
        head = MARKER_PATTERN.match(row)
        if not head or key in seams:
            continue
        literal = references[key].get("notation", {}).get(head[0][2:-2], "")
        if literal.translate(BRACKET_PIECES) != "⎦":
            continue
        if lead := session.document_vocabulary.matrix_lead(row[head.end() :].strip()):
            leading[key] = head[0]
            inputs[key] = lead + " " + row
    if seams:
        guidance += " [[MATH]] is a fixed matrix and must remain exactly once in its row."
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
    for key, marker in leading.items():
        lead, boundary, body = parsed[key].partition(marker)
        if not boundary or MARKER_PATTERN.search(lead) or marker in body or not body.strip():
            del parsed[key]
        else:
            parsed[key] = marker + body
    for i, j in seams.items():
        parts = [s.strip() for s in parsed.pop(i).split(_MATRIX)]
        if (
            len(parts) == 2
            and all(parts)
            and all(
                sorted(MARKER_PATTERN.findall(piece)) == sorted(markers[int(key)])
                for key, piece in zip((i, j), parts, strict=True)
            )
        ):
            parsed[i], parsed[j] = parts
    if seams:
        for key in list(parsed):
            if _MATRIX in parsed[key] and _MATRIX not in inputs.get(key, ""):
                del parsed[key]
    literals = {
        k: v
        for row in model_rows
        for k, v in markers[row["id"]].items()
        if v.isascii() and v.isalpha() and v.isupper() and len(v) > 1
    }
    return {
        key: span.wrap(resolve_acronym_copies(parsed[str(key)], span.text, span.markers, literals))
        for key, span in prose.items()
        if str(key) in parsed
    }


def translate_batch(session: BoundedOpenAITranslator, prefix: str, source_rows: list[dict]) -> str:
    source_rows_by_id = {row["id"]: row for row in source_rows}

    plan = plan_batch(session, source_rows)
    # Preserve valid rows after a local content failure so that fallback
    # only translates the failed rows. Stop immediately on a broker error,
    # even if an earlier row already failed a content check.
    first_error: ServiceError | None = None

    def remember_failure(error: ServiceError):
        nonlocal first_error
        session.check_repairable(error)
        if first_error is None:
            first_error = error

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
            remember_failure(error)

    model_translations: dict[int, str] = dict(plan.cached_translations)
    for group in plan.continuation_groups:
        parts = session.translations.continuation(group)
        if parts is None:
            # Leave the margin on its original page even if Chinese word
            # order moves the subject of the sentence across the break.
            head = group[0]
            margin = plan.contexts[head["id"]].fixed_prefix
            body = group
            if margin:
                body = [{**head, "input": head["input"].removeprefix(margin)}, *group[1:]]
            try:
                parts = translate_continuation(session, body)
            except ServiceError as error:
                remember_failure(error)
                continue
            if margin:
                parts[head["id"]] = margin + parts[head["id"]]
            session.translations.remember_continuation(group, parts)
        model_translations.update(parts)

    if plan.model_rows:
        parsed = _complete_rows(session, prefix, plan.model_rows, plan.prose)
        if len(parsed) != len(plan.model_rows) and first_error is None:
            first_error = ServiceError(
                "PROTECTED_CONTENT_MISMATCH",
                "A matrix boundary or its adjoining values moved.",
                422,
            )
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
                    translated = context.fixed_prefix + validate_candidate(
                        session,
                        source.removeprefix(context.fixed_prefix),
                        plan.protected_inputs[row_id],
                        candidate,
                        plan.marker_maps[row_id],
                        layout_label=label,
                        formulas=context.formulas,
                    )
            except ServiceError as error:
                remember_failure(error)
                continue
            model_translations[row_id] = translated
            session.translations.remember(source, label, translated, context.formulas)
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
                remember_failure(error)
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
