from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProviderInput(ApiModel):
    protocol: Literal["openai-chat-completions"] = "openai-chat-completions"
    base_url: str = Field(min_length=8, max_length=512)
    api_key: SecretStr = Field(max_length=8192, json_schema_extra={"writeOnly": True})
    model: str = Field(min_length=1, max_length=200)
    timeout_seconds: int = Field(default=180, ge=5, le=300)
    input_usd_per_million_tokens: float | None = Field(default=None, ge=0, le=100000)
    output_usd_per_million_tokens: float | None = Field(default=None, ge=0, le=100000)
    max_model_requests: int = Field(default=2000, ge=1, le=10000)
    max_requests_per_minute: int = Field(default=6000, ge=1, le=6000)
    max_tokens_per_minute: int | None = Field(default=3000000, ge=128, le=10000000)
    max_parallel_requests: int = Field(default=8, ge=1, le=16)
    max_prompt_tokens: int = Field(default=2000000, ge=128, le=5000000)
    max_completion_tokens: int = Field(default=1000000, ge=128, le=1000000)
    max_output_tokens_per_request: int = Field(default=16384, ge=128, le=16384)
    max_cost_usd: float | None = Field(default=None, gt=0, le=10000)
    # Caller-declared protocol capability, never inferred from the model
    # name: when true the gateway sends a task-adaptive reasoning_effort
    # (medium for translation work, low/none for mechanical repairs and
    # checks); when false the parameter is omitted entirely.
    supports_reasoning_effort: bool = False

    @field_validator("base_url", "model")
    @classmethod
    def strip_nonempty(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value cannot be blank")
        return value

    @model_validator(mode="after")
    def validate_cost_budget(self):
        if self.max_cost_usd is not None and (
            self.input_usd_per_million_tokens is None or self.output_usd_per_million_tokens is None
        ):
            raise ValueError("A cost budget requires both caller-supplied token prices")
        return self


class ProviderCheckRequest(ApiModel):
    provider: ProviderInput
    target_language: Literal["zh-CN"] = "zh-CN"


class TextTranslationRequest(ApiModel):
    provider: ProviderInput
    title: str = Field(min_length=1, max_length=1200)
    abstract: str = Field(default="", max_length=24000)
    target_language: Literal["zh-CN"] = "zh-CN"
    rights_confirmed: Literal[True]

    @field_validator("title", "abstract")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()


PAPER_ID_PATTERN = (
    r"^(neurips|icml|iclr|cvpr|iccv|acl|aaai|kdd|acmmm|www|sigir)"
    r"-[0-9]{4}-[A-Za-z0-9._-]{1,150}$"
)


class UploadSource(ApiModel):
    type: Literal["upload"]
    upload_id: UUID
    # Optional reader context: the catalog paper the researcher was
    # reading when they uploaded this PDF themselves. The service is
    # the authority for task history, so the association lives on the
    # task record instead of in browser-local recovery state. It is
    # display/filter metadata only; it never changes what is translated.
    reader_paper_id: str | None = Field(default=None, pattern=PAPER_ID_PATTERN, max_length=160)
    reader_paper_title: str | None = Field(default=None, max_length=1200)

    @model_validator(mode="after")
    def validate_reader_context(self):
        if self.reader_paper_title is not None and self.reader_paper_id is None:
            raise ValueError("reader_paper_title requires reader_paper_id")
        return self


class PaperSource(ApiModel):
    type: Literal["paper"]
    paper_id: str = Field(pattern=PAPER_ID_PATTERN, max_length=160)
    snapshot_ref: str = Field(pattern=r"^[0-9a-f]{40}$")
    manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


TranslationSource = Annotated[UploadSource | PaperSource, Field(discriminator="type")]


class TranslationRequest(ApiModel):
    source: TranslationSource
    provider: ProviderInput
    idempotency_key: UUID
    source_language: Literal["en"] = "en"
    target_language: Literal["zh-CN"] = "zh-CN"
    start_page: int | None = Field(default=None, ge=1, le=500)
    end_page: int | None = Field(default=None, ge=1, le=500)
    outputs: set[Literal["bilingual", "monolingual"]] = {"bilingual", "monolingual"}
    rights_confirmed: Literal[True]

    @model_validator(mode="after")
    def validate_range_and_outputs(self):
        if (self.start_page is None) != (self.end_page is None):
            raise ValueError("start_page and end_page must be provided together")
        if (
            self.start_page is not None
            and self.end_page is not None
            and self.end_page < self.start_page
        ):
            raise ValueError("end_page must be greater than or equal to start_page")
        if not self.outputs:
            raise ValueError("at least one PDF output is required")
        return self


class UploadResponse(ApiModel):
    upload_id: UUID
    file_name: str
    sha256: str
    bytes: int
    expires_at: str


class Usage(ApiModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    status: Literal["complete", "partial", "unknown"] = "unknown"
    model_requests: int = Field(default=0, ge=0)
    unreported_requests: int = Field(default=0, ge=0)
    estimated_cost_usd: float | None = None
    cost_estimate_source: Literal["caller_supplied_rates"] | None = None


class ProviderCheckResponse(ApiModel):
    ok: Literal[True]
    protocol: str
    model: str
    target_language: str
    usage: Usage
    elapsed_ms: int


class TextTranslationResponse(ApiModel):
    title: str
    abstract: str
    source_language: str
    target_language: str
    usage: Usage
    quality_checks: list[str]


class TaskProgress(ApiModel):
    stage: str | None = None
    percent: float = Field(ge=0, le=100)
    page: int | None = None
    page_count: int | None = None


class TaskError(ApiModel):
    code: str
    message: str


class TerminologyTerm(ApiModel):
    """One glossary term whose rendering the translation mostly ignored."""

    src: str
    tgt: str
    source_rows: int
    rendered_rows: int


class QualityReviewReason(ApiModel):
    code: Literal[
        "possible_untranslated",
        "alignment_unverified",
        "identifier_fidelity",
        "upstream_fallback_used",
        "no_translatable_content",
        "pdf_links_not_fully_preserved",
        "pdf_text_not_fully_searchable",
        "pdf_rule_collision",
        "terminology_inconsistent",
    ]
    # One-based pages in the source paper and in the output PDF. Both are
    # named so a reader can find the page in either document; the mapping
    # is resolved here, once, instead of in every client.
    source_pages: list[int] = []
    output_pages: list[int] = []
    # Magnitude, set only for ``alignment_unverified`` when the worker
    # recorded it: how many text blocks (source plus output, summed over
    # the listed pages) could not be proven to correspond, and the
    # largest share of one listed page's source characters those blocks
    # cover. A heading fragment and a whole page of unproven
    # correspondence must not read as the same event. ``None`` means the
    # magnitude is unknown (metrics recorded before it existed), never
    # that it is small.
    unverified_block_count: int | None = None
    unverified_source_char_share: float | None = None
    # Set only for ``terminology_inconsistent``: how many glossary
    # terms were rendered in a minority of their recurring source
    # rows, and the worst of them (bounded), so a reader can see
    # which terminology drifted instead of a bare adherence ratio.
    # The validated-row corpus carries no page attribution, so this
    # reason names terms, not pages.
    terminology_term_count: int | None = None
    terminology_terms: list[TerminologyTerm] = []


class QualityReview(ApiModel):
    """The single user-facing quality state of a succeeded task.

    Present only when the task succeeded; a queued, running, failed,
    cancelled or expired task carries ``quality_review: null`` rather
    than a level that could be read as a verdict on output that does
    not exist.

    ``ok`` means no automatic check flagged anything; it never claims
    semantic equivalence (see ``quality_status``). ``review`` lists every
    reason a human should look, without one reason hiding another.
    ``retained_only`` means the selection contained only content retained
    by policy, so no Chinese was produced at all.
    """

    level: Literal["ok", "review", "retained_only"] = "ok"
    reasons: list[QualityReviewReason] = []


# When does unproven block correspondence ask a human to look?
#
# The alignment checker judges blocks but used to report pages, so one
# eight-character formula fragment flagged a page exactly like a page
# whose correspondence could not be proven at all. Replaying three real
# papers (Adam, ResNet, DDPM; twelve flagged pages) showed eleven pages
# carrying at most 2.3% of the page's source characters in unverified
# blocks -- numbered headings whose Chinese box shrank below the area
# threshold, formula fragments, a split table header -- every one with
# its translation present in an overlapping output block, and one page
# (DDPM p4, 56% of the page) where correspondence genuinely could not
# be proven across an algorithm box and display formulas. The smallest
# page worth keeping in that sample carried 3.9%.
#
# A page therefore reaches the user only when the unverified magnitude
# is material by any independent measure: at least 2.5% of the page's
# characters on either side (between the sample's noise ceiling and
# its smallest real case, biased toward flagging), one unverified
# source block of at least 40 words (a body paragraph, however dense
# the page), or at least 300 unverified characters on either side.
# Below that the page stays in metrics as a diagnostic record and does
# not turn the task into "needs review". This grades the prompt only:
# alignment proves correspondence, not that translation happened --
# missing translation remains the unchanged-English hard gate's job,
# which this threshold does not touch. Magnitude comes from block and
# character counts, evidence independent of the content classification
# that routed translation.
ALIGNMENT_REVIEW_CHAR_SHARE = 0.025
ALIGNMENT_REVIEW_BLOCK_WORDS = 40
ALIGNMENT_REVIEW_CHARACTERS = 300


def alignment_record_needs_review(record: dict) -> bool | None:
    """Grade one page's alignment record; ``None`` if magnitude unknown.

    Unknown magnitude must fail closed: callers treat ``None`` as
    needing review, so metrics recorded before magnitude existed keep
    flagging exactly as they did.
    """
    if record.get("candidate_scan_truncated"):
        return True
    fields = (
        "unverified_source_characters",
        "unverified_source_char_share",
        "largest_unverified_source_block_words",
        "unverified_output_characters",
        "unverified_output_char_share",
    )
    values = [record.get(field) for field in fields]
    if not all(isinstance(value, (int, float)) for value in values):
        return None
    source_chars, source_share, largest_block_words, output_chars, output_share = values
    return (
        source_share >= ALIGNMENT_REVIEW_CHAR_SHARE
        or output_share >= ALIGNMENT_REVIEW_CHAR_SHARE
        or largest_block_words >= ALIGNMENT_REVIEW_BLOCK_WORDS
        or source_chars >= ALIGNMENT_REVIEW_CHARACTERS
        or output_chars >= ALIGNMENT_REVIEW_CHARACTERS
    )


def _alignment_reason(metrics: dict, reason) -> QualityReviewReason | None:
    pages = sorted(
        {page for page in metrics.get("alignment_unverified_pages") or [] if isinstance(page, int)}
    )
    if not pages:
        return None
    records_by_page: dict[int, list[dict]] = {}
    for record in metrics.get("final_pdf_alignment_unverified") or []:
        if isinstance(record, dict) and isinstance(record.get("output_page"), int):
            records_by_page.setdefault(record["output_page"], []).append(record)
    kept_pages = []
    block_count = 0
    char_share = 0.0
    magnitude_known = True
    for page in pages:
        # Monolingual and bilingual outputs record the same page
        # separately; the page is graded by its largest record so a
        # disagreement between outputs fails closed, and its magnitude
        # is counted once.
        records = records_by_page.get(page) or []
        verdicts = [alignment_record_needs_review(record) for record in records]
        if records and not any(verdict is not False for verdict in verdicts):
            continue
        kept_pages.append(page)
        counts = [
            len(record.get("unverified_source_block_indices") or [])
            + len(record.get("unverified_output_block_indices") or [])
            for record in records
        ]
        shares = [
            record["unverified_source_char_share"]
            for record in records
            if isinstance(record.get("unverified_source_char_share"), (int, float))
        ]
        if not records or len(shares) != len(records):
            magnitude_known = False
        else:
            block_count += max(counts)
            char_share = max(char_share, max(shares))
    if not kept_pages:
        return None
    result = reason("alignment_unverified", kept_pages)
    if magnitude_known:
        result.unverified_block_count = block_count
        result.unverified_source_char_share = round(char_share, 4)
    return result


def quality_review_from_metrics(metrics: dict) -> QualityReview:
    flags = set(metrics.get("quality_flags") or [])
    mapping = {
        entry["output_page"]: entry["source_page"]
        for entry in metrics.get("page_mapping") or []
        if isinstance(entry, dict)
        and isinstance(entry.get("output_page"), int)
        and isinstance(entry.get("source_page"), int)
    }

    def reason(code: str, output_pages: list) -> QualityReviewReason:
        pages = sorted({page for page in output_pages if isinstance(page, int) and page >= 1})
        return QualityReviewReason(
            code=code,
            output_pages=pages,
            source_pages=sorted({mapping.get(page, page) for page in pages}),
        )

    reasons = []
    if metrics.get("possible_untranslated_pages"):
        reasons.append(reason("possible_untranslated", metrics["possible_untranslated_pages"]))
    # Alignment unverified is a limit of the checker (geometry anchors
    # could not prove block correspondence), not evidence of missing
    # translation; it stays its own reason, never downgrades the
    # content-coverage status, and reaches the user only at material
    # magnitude (see alignment_record_needs_review).
    alignment = _alignment_reason(metrics, reason)
    if alignment is not None:
        reasons.append(alignment)
    # An identifier (arXiv number, DOI, URL) present in the source
    # page but missing or deformed in the output page is upstream
    # damage the alignment check cannot see: it proves blocks
    # correspond, not that retained text survived glyph assignment
    # and reflow character for character.
    if metrics.get("identifier_fidelity_pages"):
        reasons.append(reason("identifier_fidelity", metrics["identifier_fidelity_pages"]))
    if metrics.get("pdf_unsearchable_pages"):
        reasons.append(
            reason("pdf_text_not_fully_searchable", metrics["pdf_unsearchable_pages"])
        )
    # A retained rule (algorithm-box border, table rule) striking
    # through reflowed translated text: every glyph is present, so
    # only the geometry check sees it.
    if metrics.get("pdf_rule_collision_pages"):
        reasons.append(reason("pdf_rule_collision", metrics["pdf_rule_collision_pages"]))
    # Glossary adherence used to be measured and then ignored: a term
    # rendered three different ways across the paper left no trace a
    # reader could act on. Terms rendered in a minority of their
    # recurring rows (graded in glossary.py, where the measurement
    # lives) now ask for a look, naming the terms. This is a review
    # prompt, never a gate: a synonym or pronominalised mention is
    # faithful translation, so low adherence must not fail a task or
    # downgrade coverage.
    adherence = metrics.get("glossary_adherence")
    if isinstance(adherence, dict):
        low_terms = [
            TerminologyTerm(
                src=term["src"],
                tgt=term["tgt"],
                source_rows=term["source_rows"],
                rendered_rows=term["rendered_rows"],
            )
            for term in adherence.get("low_adherence_terms") or []
            if isinstance(term, dict)
            and isinstance(term.get("src"), str)
            and isinstance(term.get("tgt"), str)
            and isinstance(term.get("source_rows"), int)
            and isinstance(term.get("rendered_rows"), int)
        ]
        count = adherence.get("low_adherence_term_count")
        if low_terms or (isinstance(count, int) and count > 0):
            reasons.append(
                QualityReviewReason(
                    code="terminology_inconsistent",
                    terminology_term_count=(
                        count if isinstance(count, int) and count > 0 else len(low_terms)
                    ),
                    terminology_terms=low_terms[:10],
                )
            )
    for code in ("upstream_fallback_used", "pdf_links_not_fully_preserved"):
        if code in flags:
            reasons.append(QualityReviewReason(code=code))
    if "no_translatable_content" in flags:
        return QualityReview(
            level="retained_only",
            reasons=[QualityReviewReason(code="no_translatable_content"), *reasons],
        )
    return QualityReview(level="review" if reasons else "ok", reasons=reasons)


class TaskResponse(ApiModel):
    id: UUID
    status: Literal["queued", "running", "succeeded", "failed", "cancelled", "expired"]
    quality_status: Literal["not_semantically_verified"] = "not_semantically_verified"
    pdf_validation_status: Literal["pending", "passed", "failed", "not_run"]
    quality_flags: list[str] = []
    quality_review: QualityReview | None = None
    created_at: str
    updated_at: str
    expires_at: str
    source_sha256: str
    source_pages: int | None = None
    source: dict[str, str | int | None]
    provider: dict[str, str]
    target_language: str
    requested_page_range: dict[str, int] | None = None
    outputs: list[Literal["bilingual", "monolingual"]]
    # Output kinds whose files still exist and can be downloaded now.
    # `outputs` is what was requested; availability is per kind, so a
    # succeeded task may offer only a subset after a file is lost.
    available_outputs: list[Literal["bilingual", "monolingual"]] = []
    progress: TaskProgress
    usage: Usage | None = None
    metrics: dict[str, object] | None = None
    error: TaskError | None = None


class CapabilitiesResponse(ApiModel):
    api_version: str
    authentication_required: Literal[True] = True
    service: dict[str, str | bool]
    translations: dict[str, object]
    source_options: dict[str, object]
    limits: dict[str, int]
    limitations: list[str]
    engine: dict[str, str | bool]


class ErrorBody(ApiModel):
    error: TaskError
    usage: Usage | None = None
