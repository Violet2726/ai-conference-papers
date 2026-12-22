"""Adapt the BabelDOC callbacks to a single private translation session."""

from __future__ import annotations

import json

from babeldoc.translator.translator import BaseTranslator, OpenAITranslator
from babeldoc.utils.atomic_integer import AtomicInteger

from scisvc.channel import Completions
from scisvc.classification.annotations import (
    _has_inline_annotation,
    inline_annotation_parts,
    keyword_row_key,
)
from scisvc.classification.decision import classify_row
from scisvc.classification.figures import (
    FigureTextProvenance,
    figure_retention_applies,
)
from scisvc.classification.provenance import BibliographyProvenance, bibliography_row_key
from scisvc.classification.rows import (
    layout_label,
    paragraph_input,
    preserve_document_label,
)
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
    TITLE_LABELS,
    DocumentVocabulary,
    plain_text,
    rejoin_line_break_hyphens,
)
from scisvc.errors import ServiceError
from scisvc.glossary import _term_extraction_source
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import protect
from scisvc.quality.rich_text import space_rich_boundaries
from scisvc.translation.batch import translate_batch
from scisvc.translation.contents import _translated_fixed_label
from scisvc.translation.continuations import (
    _is_continuation_slice,
)
from scisvc.translation.paragraphs import validate_candidate
from scisvc.translation.prompts import (
    _KEYWORD_LIST_GUIDANCE,
    _MARKER_CONTRACT,
    _ORDINARY_TEXT_DELIMITER,
    ACADEMIC_TRANSLATION_PROMPT,
    _split_babeldoc_prompt,
    _system_with_paper_boundary,
)
from scisvc.translation.recovery import restore_model_text
from scisvc.translation.reuse import DocumentTranslations
from scisvc.translation.source import _restore_source_surface, _retained_source_text
from scisvc.translation.terminology import DocumentGlossary


class BoundedOpenAITranslator(OpenAITranslator):
    """The BabelDOC callback adapter, with bounded OpenAI-compatible calls."""

    SYSTEM = ACADEMIC_TRANSLATION_PROMPT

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
        self._batch_row_labels: dict[str, str] = {}
        self._batch_row_pages: dict[str, frozenset[int]] = {}
        self._batch_row_preceding_context: dict[tuple[str, str], str] = {}
        self.fatal_provider_error: ServiceError | None = None
        self.heading_contexts: dict[str, str] = {}
        self.document_labels: set[str] = set()
        self.keyword_rows: set[str] = set()
        self.document_text = ""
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

    def prompt(self, text, *, preceding_context: str | None = None):
        if preceding_context:
            user_content = (
                "Translate only the target fragment below. Use preceding paper text only "
                "to understand its continuation; do not translate or include that context. "
                "Return only the translated target fragment.\n\n"
                + json.dumps(
                    {"preceding_context": preceding_context, "target_fragment": text},
                    ensure_ascii=False,
                )
            )
            glossary_source = f"{preceding_context}\n{text}"
        else:
            user_content = (
                f"Translate this academic text from {self.lang_in} into {self.lang_out}. "
                "Translate prose and headings only. Keep names and identifiers unchanged. "
                "Return only the translated content.\n\n" + text
            )
            glossary_source = text
        return [
            {
                "role": "system",
                "content": (
                    self.SYSTEM
                    + " "
                    + _MARKER_CONTRACT
                    + self.terminology.instruction(glossary_source)
                ),
            },
            {"role": "user", "content": user_content},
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
        if not _is_continuation_slice(previous, layout_label(source_rows[row_index - 1]), source):
            return None
        # Context is model input too: the same glued clusters the
        # row path restores must not re-enter through the context.
        return plain_text(self._restore_input_spaces(previous))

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
            # The broker owns retries. A transport failure may already be billable.
            if error.code.startswith(
                ("PROVIDER_", "MODEL_BUDGET", "MODEL_COST", "MODEL_CHANNEL")
            ) or error.code in {"EGRESS_DENIED", "TASK_CANCELLED"}:
                self.fatal_provider_error = error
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

    def _retained_by_bibliography_selection(self, label: str) -> bool:
        # Headings and captions are prose wherever they sit; every
        # other row of a bibliography-only selection is a reference
        # row. Mirrors bibliography_region membership.
        return (
            self.bibliography_only_selection
            and label not in TITLE_LABELS
            and not label.endswith("_caption")
        )

    def _is_document_bibliography_row(self, source: str, label: str) -> bool:
        if (source, label) in getattr(self, "_retained_reference_fragments", ()):
            # The registry is context-free: a slice retained inside a
            # proven reference batch must not retain the same text
            # elsewhere when classification requires it translated.
            # A reference line's "Model" slice registered this way
            # retained the body table header "Model" (same label),
            # which echoed untranslated and failed coverage on a
            # real paper. Mid-word slices classify as not requiring
            # translation and keep their retry protection.
            return not classify_row(source, label).should_translate
        if (
            not self.document_bibliography_rows
            or label == KEYWORD_LIST_LABEL
            or label in TITLE_LABELS
            or label.endswith("_caption")
        ):
            return False
        key = bibliography_row_key(source)
        if self.document_bibliography_rows.proves_reference_row(source):
            return True
        # Mid-word slices of a reference line arrive as
        # fallback_line rows too short for the span proof; the
        # fragment proof (in the region, nowhere outside it) is
        # scoped to that label so ordinary short body rows keep
        # failing open to translation. A row classification
        # requires translated is retained on this direct proof
        # only when its shape is a slice of a larger line -- it
        # starts lowercase mid-sentence ("lossy compression
        # rates of", "aron van", "flow-based") or carries the
        # internal punctuation of a cut author list ("Ke, Sur").
        # Those slices reached the model and rendered
        # half-translated inside retained entries on a real
        # paper. A standalone residual word ("Model") has
        # neither shape: occurring only inside references in the
        # extracted text, it can still be a body table header
        # the extraction missed, and retaining it failed
        # coverage. Neighbour proofs (registry, batch voting)
        # keep the stricter guard; this is direct evidence about
        # the row itself. The exact-line and span proofs above
        # are whole-line evidence and keep retaining reference
        # prose. A long fragment needs no slice shape: at 16+
        # alphanumeric characters occurring only inside the
        # region ("Going deeper with convolu", cut mid-word at
        # a column edge on a real CVPR paper) it cannot be a
        # generic body label extraction missed, and sending it
        # rendered a half-translated title inside the entry.
        if label != "fallback_line" or not (
            self.document_bibliography_rows.proves_reference_fragment(key)
        ):
            return False
        if not classify_row(source, label).should_translate:
            return True
        if len(key) >= 16:
            return True
        plain = plain_text(source)
        first_letter = next((character for character in plain if character.isalpha()), "")
        return len(key) >= 5 and (first_letter.islower() or "," in plain or ";" in plain)

    def _assemble_inline_annotation(
        self, source: str, translated_annotation: str, label: str
    ) -> str:
        parts = inline_annotation_parts(source)
        if parts is None:
            raise ServiceError(
                "MODEL_OUTPUT_INVALID", "The inline annotation could not be isolated.", 422
            )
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

    def _translate_inline_annotation(self, source: str, label: str) -> str:
        parts = inline_annotation_parts(source)
        if parts is None:
            raise ServiceError(
                "MODEL_OUTPUT_INVALID", "The inline annotation could not be isolated.", 422
            )
        annotation = parts[2]

        protected, markers = self._protect_engine_input(annotation)
        candidate = self._completion_with_empty_retry(self.prompt(protected))
        translated_annotation, _candidate = restore_model_text(self, candidate, protected, markers)
        return self._assemble_inline_annotation(source, translated_annotation, label)

    def _is_figure_row(self, source: str, label: str, pages: frozenset[int] | None = None) -> bool:
        if pages is None:
            pages = getattr(self, "_batch_row_pages", {}).get(source)
        return figure_retention_applies(source, label, getattr(self, "figure_rows", None), pages)

    def do_translate(self, text, rate_limit_params=None):
        if text is None:
            return None
        return self._single_row(text)

    def _single_row(self, text: str, *, engine_prompt: tuple[str, str] | None = None) -> str:
        """Apply the same ownership, reuse and validation policy to both callback forms."""
        label = self._batch_row_labels.get(text, "")
        if self._is_keyword_row(text):
            label = KEYWORD_LIST_LABEL
        fixed_label = _translated_fixed_label(text)
        if fixed_label is not None:
            return fixed_label
        if preserve_document_label(text, label, self.document_labels):
            return _retained_source_text(text)
        if self._is_document_bibliography_row(text, label):
            return _retained_source_text(text)
        if self._is_figure_row(text, label):
            return _retained_source_text(text)
        title_translation = self.translations.title(text)
        if title_translation is not None:
            return title_translation
        if self._retained_by_bibliography_selection(label):
            return _retained_source_text(text)
        classification = classify_row(text, label)
        if classification.preserve:
            return _retained_source_text(text)
        if classification.evidence and not classification.should_translate:
            # BabelDOC retries unchanged batch rows one by one. A
            # bibliographic row already offered to the model in the
            # batch and retained on positive evidence must not cost a
            # redundant fallback request.
            return rejoin_line_break_hyphens(text)
        cached = self.translations.lookup(text, label)
        if cached is not None:
            return cached
        if _has_inline_annotation(text):
            translated = self._translate_inline_annotation(text, label)
            self.translations.remember(text, label, translated)
            return translated
        protected, markers = self._protect_engine_input(text)
        context_key = (text, label)
        preceding_context = self._batch_row_preceding_context.get(context_key)
        if engine_prompt:
            system, prefix = engine_prompt
            messages = [
                {
                    "role": "system",
                    "content": _system_with_paper_boundary(system, markers=True)
                    + self.terminology.instruction(text),
                },
                {"role": "user", "content": prefix + protected},
            ]
        else:
            messages = self.prompt(protected, preceding_context=preceding_context)
        if label == KEYWORD_LIST_LABEL:
            messages[0]["content"] += _KEYWORD_LIST_GUIDANCE
        candidate = self._completion_with_empty_retry(messages)
        translated = validate_candidate(
            self, text, protected, candidate, markers, layout_label=label
        )
        self.translations.remember(text, label, translated)
        self._batch_row_preceding_context.pop(context_key, None)
        return translated

    def _restore_input_spaces(self, value: str) -> str:
        # Undo line-break hyphenation and restore line-join spaces
        # before anything else reads the row: protection and the
        # model see whole words, never a bare fragment like "ev" or
        # a glued cluster like "Inaddition tostudyingthe". Retained
        # rows never pass through here, so their byte-identical
        # return is untouched.
        vocabulary = getattr(self, "document_vocabulary", None)
        value = rejoin_line_break_hyphens(value, vocabulary)
        if vocabulary is not None:
            value = vocabulary.restore_glued_spaces(value)
        return value

    def _protect_engine_input(self, value: str, *, start: int = 1) -> tuple[str, dict[str, str]]:
        value = self._restore_input_spaces(value)
        # protect() owns engine placeholders as atomic spans and merges
        # notation units fragmented across them into one marker, so a
        # decimal split across font runs -- or an interval split
        # across placeholders -- stays one immutable value.
        return protect(value, start=start)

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
            prompt_parts = _split_babeldoc_prompt(text)
            if prompt_parts is None:
                raise ServiceError(
                    "MODEL_OUTPUT_INVALID", "BabelDOC sent an unknown term-extraction prompt.", 422
                )
            _system_prompt, user_prompt = prompt_parts
            source_text = _term_extraction_source(user_prompt)
            if not source_text:
                raise ServiceError(
                    "MODEL_OUTPUT_INVALID",
                    "BabelDOC's term request did not expose the source text for evidence checks.",
                    422,
                )
            self.terminology.collect(source_text)
            return "[]"

        prompt_parts = _split_babeldoc_prompt(text)
        if prompt_parts is None:
            raise ServiceError(
                "MODEL_OUTPUT_INVALID", "BabelDOC sent an unknown translation prompt.", 422
            )
        system_prompt, user_content = prompt_parts
        marker_position = user_content.find(_ORDINARY_TEXT_DELIMITER)
        if marker_position < 0:
            raise ServiceError(
                "MODEL_OUTPUT_INVALID",
                "BabelDOC sent an unsupported translation request shape.",
                422,
            )
        source_start = marker_position + len(_ORDINARY_TEXT_DELIMITER)
        newline_end = source_start
        while newline_end < len(user_content) and user_content[newline_end] in "\r\n":
            newline_end += 1
        source = user_content[newline_end:].strip()
        return self._single_row(source, engine_prompt=(system_prompt, user_content[:newline_end]))
