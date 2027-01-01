"""Adapt the BabelDOC callbacks to a single private translation session."""

from __future__ import annotations

import json
import threading

from babeldoc.translator.translator import BaseTranslator, OpenAITranslator
from babeldoc.utils.atomic_integer import AtomicInteger

from scisvc.channel import Completions
from scisvc.classification.annotations import (
    inline_annotation_parts,
    keyword_row_key,
)
from scisvc.classification.decision import classify_row
from scisvc.classification.figures import (
    FigureTextProvenance,
    figure_retention_applies,
)
from scisvc.classification.provenance import BibliographyProvenance
from scisvc.classification.rows import (
    layout_label,
    paragraph_input,
    preserve_document_label,
)
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
    DocumentVocabulary,
    plain_text,
    rejoin_line_break_hyphens,
)
from scisvc.errors import ServiceError
from scisvc.glossary import _term_extraction_source
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import protect
from scisvc.quality.measurements import bind_timings
from scisvc.quality.rich_text import space_rich_boundaries
from scisvc.translation.batch import translate_batch
from scisvc.translation.contents import _translated_fixed_label
from scisvc.translation.continuations import (
    _is_continuation_slice,
    reference_display,
)
from scisvc.translation.headings import literal_heading
from scisvc.translation.markers import model_prose
from scisvc.translation.paragraphs import validate_candidate
from scisvc.translation.prompts import (
    _KEYWORD_LIST_GUIDANCE,
    _MARKER_CONTRACT,
    _ORDINARY_TEXT_DELIMITER,
    ACADEMIC_TRANSLATION_PROMPT,
    paper_context,
)
from scisvc.translation.recovery import restore_model_text
from scisvc.translation.references import is_reference_row, retained_by_selection
from scisvc.translation.reuse import DocumentTranslations
from scisvc.translation.roles import label_expressions, marker_guidance
from scisvc.translation.routing import RowContext
from scisvc.translation.source import (
    _restore_source_surface,
    _retained_source_text,
    render_inline_values,
)
from scisvc.translation.terminology import DocumentGlossary

# Local checks of a completed reply. A failed dispatch, cancellation,
# refusal or exhausted budget cannot authorize another completion.
_REPAIRABLE_TEXT_ERRORS = frozenset(
    {
        "MODEL_OUTPUT_INVALID",
        "MODEL_OUTPUT_INCOMPLETE",
        "MODEL_LANGUAGE_MISMATCH",
        "PROTECTED_CONTENT_MISMATCH",
    }
)


class BoundedOpenAITranslator(OpenAITranslator):
    """The BabelDOC callback adapter, with bounded OpenAI-compatible calls."""

    def __init__(self, model: str, lang_in: str, lang_out: str, gateway: Completions):
        BaseTranslator.__init__(self, lang_in=lang_in, lang_out=lang_out, ignore_cache=True)
        self.model = model
        self.token_count = AtomicInteger()
        self.prompt_token_count = AtomicInteger()
        self.completion_token_count = AtomicInteger()
        self.cache_hit_prompt_token_count = AtomicInteger()
        self.gateway = gateway
        self.translations = DocumentTranslations(self._restore_input_spaces)
        # The engine retries rejected batches through callbacks that have
        # no metadata. Retain the label and page context only for this job.
        self._batch_rows: dict[str, RowContext] = {}
        self.fatal_provider_error: ServiceError | None = None
        self.heading_contexts: dict[str, str] = {}
        self.document_labels: set[str] = set()
        self.repeated_titles: set[str] = set()
        self._title_lock = threading.Lock()
        self.keyword_rows: set[str] = set()
        self.display_breaks: set[str] = set()
        self.document_text = ""
        self.introduced_name = ""
        self.document_vocabulary = DocumentVocabulary()
        self.bibliography_only_selection = False
        self.document_bibliography_rows = BibliographyProvenance(frozenset(), "", ())
        self.figure_rows = FigureTextProvenance()
        # Fallback callbacks carry no neighbours. Bind reference evidence
        # to its layout label so an unrelated body heading cannot inherit it.
        self._retained_reference_fragments: set[tuple[str, str]] = set()
        # These bounded diagnostics stay inside the worker.
        self.repair_diagnostics: list[dict[str, object]] = []
        # Why first-pass batch candidates failed validation, aggregated
        # by error code: repair-request share is only attributable if
        # the failure that triggered each repair is on the record.
        self.batch_validation_failures: dict[str, int] = {}
        self.terminology = DocumentGlossary(self)

    def _is_keyword_row(self, source: str) -> bool:
        return keyword_row_key(source) in self.keyword_rows

    def _record_repair_diagnostic(self, entry: dict[str, object]) -> None:
        if len(self.repair_diagnostics) < 20:
            self.repair_diagnostics.append(entry)

    def translate(self, text, ignore_cache=False, rate_limit_params=None):
        """Route BabelDOC's ordinary callbacks through the same request gate."""
        self.translate_call_count += 1
        return self.do_translate(text, rate_limit_params)

    def llm_translate(self, text, ignore_cache=False, rate_limit_params=None):
        """Route BabelDOC's batch callbacks through the same request gate."""
        self.translate_call_count += 1
        return self.do_llm_translate(text, rate_limit_params)

    def prompt(
        self,
        text: str,
        markers: dict[str, str],
        *,
        preceding_context: str | None = None,
        titles: str = "",
        formulas: dict[str, str] | None = None,
    ):
        context = self.terminology.context(text, markers, formulas)
        system = ACADEMIC_TRANSLATION_PROMPT + " " + _MARKER_CONTRACT
        if preceding_context:
            prefix = (
                "Translate only the target fragment below. Use preceding paper text only "
                "to understand its continuation; do not translate or include that context. "
                "Return only the translated target fragment.\n\n"
            )
            text = json.dumps(
                {"preceding_context": preceding_context, "target_fragment": text},
                ensure_ascii=False,
            )
        else:
            prefix = (
                f"Translate this fragment into {self.lang_out}. "
                "Return only the translated content.\n\n" + _ORDINARY_TEXT_DELIMITER + "\n\n"
            )
        if titles:
            prefix = self._restore_input_spaces(titles) + "\n" + prefix
        reference = json.dumps(context, ensure_ascii=False) + "\n\n" if context else ""
        return [
            {"role": "system", "content": system + marker_guidance([markers])},
            {"role": "user", "content": reference + prefix + text},
        ]

    def _preceding_fragment_context(self, source_rows: list[dict], row_index: int) -> str | None:
        """Recover an unfinished prose fragment's preceding sentence during fallback.

        The batch router merges a qualifying continuation pair into
        one unit; this context is the fallback for pairs merging
        could not take (a preserved, cached, or differently labelled
        neighbour, or a merged unit that failed), so both paths read
        the same _is_continuation_slice shape.
        """
        if row_index == 0:
            return None
        previous = source_rows[row_index - 1].get("input") or ""
        source = source_rows[row_index].get("input") or ""
        if not _is_continuation_slice(
            previous, layout_label(source_rows[row_index - 1]), source, self.display_breaks
        ):
            return None
        # Context is model input too: the same glued clusters the
        # row path restores must not re-enter through the context.
        return plain_text(self._restore_input_spaces(previous))

    def check_repairable(self, error: ServiceError, allowed=_REPAIRABLE_TEXT_ERRORS) -> None:
        """Only local content failures can authorize fallback.

        The broker and the local JSON parser can both report invalid
        output. The origin of a failed dispatch takes priority over a
        matching code or an earlier row's local validation error.
        """
        if self.fatal_provider_error is not None:
            raise self.fatal_provider_error
        if error.code not in allowed:
            raise error

    def _completion(
        self, messages, *, json_mode: bool = False, request_kind: str = "paragraph_batch"
    ):
        if self.fatal_provider_error is not None:
            raise self.fatal_provider_error
        try:
            output, usage = self.gateway.complete(
                messages, request_kind=request_kind, json_mode=json_mode
            )
        except ServiceError as error:
            # The broker owns dispatch retries. Even an unfamiliar failure
            # can already be billable. Only an explicit length stop on the
            # optional glossary is a settled, recoverable dispatch result.
            if not (request_kind == "glossary" and error.code == "MODEL_OUTPUT_TRUNCATED"):
                self.fatal_provider_error = self.fatal_provider_error or error
            raise
        if usage.total_tokens:
            self.token_count.inc(usage.total_tokens)
        if usage.prompt_tokens:
            self.prompt_token_count.inc(usage.prompt_tokens)
        if usage.completion_tokens:
            self.completion_token_count.inc(usage.completion_tokens)
        return output

    def _completion_with_empty_retry(
        self, messages, *, request_kind: str = "paragraph_fallback"
    ) -> str:
        response = self._completion(messages, request_kind=request_kind)
        return (
            response if response.strip() else self._completion(messages, request_kind=request_kind)
        )

    def _assemble_inline_annotation(
        self, parts: tuple[str, str, str, str], translated_annotation: str, label: str
    ) -> str:
        source = "".join(parts)
        prefix, opening, annotation, closing = parts
        translated_annotation = translated_annotation.strip()
        # The annotation reached the model in restored form; the
        # retained prefix/closing stay raw in both texts, so the
        # validation source is raw outside the annotation and
        # restored inside it -- the serialization actually built.
        restored_annotation = self._restore_input_spaces(annotation)
        validate_paragraph(
            restored_annotation, translated_annotation, layout_label=label, required=True
        )
        translated = prefix + opening + translated_annotation + closing
        validate_paragraph(
            prefix + opening + restored_annotation + closing,
            translated,
            layout_label=label,
            required=True,
        )
        return _restore_source_surface(
            source, space_rich_boundaries(translated), self.document_text
        )

    def _translate_inline_annotation(self, parts: tuple[str, str, str, str], label: str) -> str:
        annotation = parts[2]
        protected, markers = self._protect_engine_input(annotation)
        messages = self.prompt(protected, markers)
        candidate = self._completion_with_empty_retry(messages)
        translated_annotation, _candidate = restore_model_text(self, candidate, protected, markers)
        return self._assemble_inline_annotation(parts, translated_annotation, label)

    def _is_figure_row(self, source: str, label: str, pages: frozenset[int] | None = None) -> bool:
        return figure_retention_applies(source, label, self.figure_rows, pages)

    def do_translate(self, text, rate_limit_params=None):
        if text is None:
            return None
        return self._single_row(text)

    def repeated_title(self, text: str) -> str:
        # A fast replay changes the order in which concurrent callbacks fill
        # the cache. Keep a repeated title out of every paragraph batch so it
        # cannot change neighbouring row IDs, markers or checkpoint digests.
        with self._title_lock:
            return self._single_row(text, context=RowContext("title"))

    def _single_row(self, text: str, *, titles: str = "", context: RowContext | None = None) -> str:
        """Apply the same ownership, reuse and validation policy to both callback forms."""
        context = context or self._batch_rows.get(text) or RowContext("")
        label = context.label
        if self._is_keyword_row(text):
            label = KEYWORD_LIST_LABEL
        fixed_label = _translated_fixed_label(text, label)
        if label in {"fallback_line", "table_cell"} and not is_reference_row(self, text, label):
            fixed_label = self.terminology.label(text) or fixed_label
        if fixed_label is not None:
            return fixed_label
        if preserve_document_label(text, label, self.document_labels):
            return _retained_source_text(text)
        if is_reference_row(self, text, label):
            return _retained_source_text(text)
        if self._is_figure_row(text, label, context.pages):
            return _retained_source_text(text)
        title_translation = self.translations.title(text)
        if title_translation is not None:
            return title_translation
        if retained_by_selection(self, label):
            return _retained_source_text(text)
        classification = classify_row(text, label)
        if classification.preserve:
            return _retained_source_text(text)
        translated = self.translations.lookup(text, label, context.formulas)
        if translated is None:
            # A failed sibling can trigger a whole-batch fallback.
            # Keep a validated short translation before deciding that
            # returning its original wording is permissible.
            if classification.allows_unchanged:
                return rejoin_line_break_hyphens(text)
            if parts := context.annotation or inline_annotation_parts(text):
                translated = self._translate_inline_annotation(parts, label)
            else:
                prefix = context.fixed_prefix or literal_heading(text, label)
                body = text.removeprefix(prefix)
                protected, markers = self._protect_engine_input(body, formulas=context.formulas)
                prose = model_prose(protected, markers, layout_label=label)
                messages = self.prompt(
                    prose.text,
                    prose.markers,
                    preceding_context=context.preceding,
                    titles=titles,
                    formulas=context.formulas,
                )
                if label == KEYWORD_LIST_LABEL:
                    messages[0]["content"] += _KEYWORD_LIST_GUIDANCE
                candidate = prose.wrap(self._completion_with_empty_retry(messages))
                translated = prefix + validate_candidate(
                    self,
                    body,
                    protected,
                    candidate,
                    markers,
                    layout_label=label,
                    formulas=context.formulas,
                )
            self.translations.remember(text, label, translated, context.formulas)
            context.preceding = None
        return (
            render_inline_values(text, translated, context.formulas) if translated != text else text
        )

    def _restore_input_spaces(self, value: str, formulas: dict[str, str] | None = None) -> str:
        # Undo line-break hyphenation and restore line-join spaces
        # before anything else reads the row: protection and the
        # model see whole words, never a bare fragment like "ev" or
        # a glued cluster like "Inaddition tostudyingthe". Retained
        # rows never pass through here, so their byte-identical
        # return is untouched.
        value = rejoin_line_break_hyphens(value, self.document_vocabulary)
        return self.document_vocabulary.restore_glued_spaces(value, formulas)

    def _protect_engine_input(
        self, value: str, *, start: int = 1, formulas: dict[str, str] | None = None
    ) -> tuple[str, dict[str, str]]:
        value = reference_display(self._restore_input_spaces(value, formulas), self.display_breaks)
        if formulas:
            value = self.document_vocabulary.bind_overprint(value, formulas)
        # protect() owns engine placeholders as atomic spans and merges
        # notation units fragmented across them into one marker, so a
        # decimal split across font runs -- or an interval split
        # across placeholders -- stays one immutable value.
        text, tokens = protect(
            value,
            start=start,
            translate_counts=True,
            formulas=formulas,
            name=self.introduced_name,
        )
        # Freeze complete parallel measurements before the first dispatch.
        # Sentence recovery and batch fallback then share the same bindings.
        return label_expressions(*(bind_timings(text, tokens, start=start) or (text, tokens)))

    def do_llm_translate(self, text, rate_limit_params=None):
        if text is None:
            return None
        params = rate_limit_params or {}
        json_request = bool(params.get("request_json_mode"))
        parsed_input = paragraph_input(text) if json_request else None

        if parsed_input is not None:
            return translate_batch(self, *parsed_input)

        if json_request:
            # BabelDOC 0.8.1's term extractor asks for a top-level JSON
            # array, one request per text chunk. No model call is made
            # per chunk: the chunk source is collected for the single
            # consolidated glossary (see _ensure_glossary) and BabelDOC
            # is told there are no per-chunk terms to inject itself.
            source_text = _term_extraction_source(text)
            if not source_text:
                raise ServiceError(
                    "MODEL_OUTPUT_INVALID",
                    "BabelDOC's term request did not expose the source text for evidence checks.",
                    422,
                )
            self.terminology.collect(source_text)
            return "[]"

        prefix, delimiter, source = text.partition(_ORDINARY_TEXT_DELIMITER)
        if not delimiter:
            raise ServiceError(
                "MODEL_OUTPUT_INVALID",
                "BabelDOC sent an unsupported translation request shape.",
                422,
            )
        source = source.strip()
        return self._single_row(source, titles=paper_context(prefix))
