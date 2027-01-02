"""Public request, task, operation and session schemas."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


PAPER_ID_PATTERN = (
    r"^(neurips|icml|iclr|cvpr|iccv|acl|aaai|kdd|acmmm|www|sigir)"
    r"-[0-9]{4}-[A-Za-z0-9._-]{1,150}$"
)


class Usage(ApiModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    status: Literal["complete", "partial", "unknown"] = "unknown"
    model_requests: int = Field(default=0, ge=0)
    unreported_requests: int = Field(default=0, ge=0)
    retries: int = Field(default=0, ge=0)
    reused: int = Field(default=0, ge=0)
    estimated_cost_usd: float | None = None
    cost_estimate_source: Literal["operator_rates"] | None = None


class TaskProgress(ApiModel):
    stage: str | None = None
    percent: float = Field(ge=0, le=100)
    page: int | None = None
    page_count: int | None = None
    part_first: int | None = None
    part_last: int | None = None
    blocks_done: int | None = None
    blocks_total: int | None = None


class TaskError(ApiModel):
    code: str
    message: str
    stage: str | None = None
    http_status: int | None = Field(None, ge=100, le=599)
    attempts: int | None = Field(None, ge=1, le=3)


class TerminologyTerm(ApiModel):
    """One glossary term whose rendering the translation mostly ignored."""

    src: str
    tgt: str
    source_rows: int
    rendered_rows: int


class QualityReviewReason(ApiModel):
    code: Literal[
        "incomplete_clause",
        "claim_direction",
        "result_assignment",
        "possible_untranslated",
        "alignment_unverified",
        "identifier_fidelity",
        "upstream_fallback_used",
        "no_translatable_content",
        "pdf_links_not_fully_preserved",
        "pdf_text_not_fully_searchable",
        "pdf_rule_collision",
        "pdf_variable_accents",
        "pdf_math_symbols",
        "pdf_math_delimiters",
        "pdf_listing_fidelity",
        "pdf_figure_overlay",
        "pdf_template_preserved",
        "terminology_inconsistent",
        "terminology_incomplete",
    ]
    # One-based pages in the source paper and in the output PDF. Both are
    # named so a reader can find the page in either document; the mapping
    # is resolved here, once, instead of in every client.
    fields: list[Literal["title", "abstract"]] = []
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
    # Pages identify exact disagreeing row pairs located in the final
    # tracking records. Unlocated mentions still contribute to the counts.
    terminology_term_count: int | None = None
    terminology_terms: list[TerminologyTerm] = []


class QualityReview(ApiModel):
    """Automatic findings for a completed result.

    Only deliverable output has a report. Checked means automatic checks raised
    no flags. Review locates evidence to inspect. Retained-only selections contain
    no translatable rows. Semantic equivalence always requires human review.
    """

    level: Literal["checked", "review", "retained_only"] = "checked"
    semantic_review: Literal["not_performed"] = "not_performed"
    coverage: dict[str, int | None] = {}
    page_mapping: list[dict[str, int]] = []
    reasons: list[QualityReviewReason] = []


class TextSource(ApiModel):
    type: Literal["text"]
    title: str = Field(min_length=1, max_length=1200)
    abstract: str = Field(default="", max_length=24000)
    reader_paper_id: str | None = Field(None, pattern=PAPER_ID_PATTERN, max_length=160)

    @field_validator("title", "abstract")
    @classmethod
    def clean_text(cls, value: str) -> str:
        if any(ord(c) < 32 and c not in "\n\t\r" for c in value):
            raise ValueError("Control characters in text")
        return value.strip()

    @model_validator(mode="after")
    def require_title(self):
        if not self.title:
            raise ValueError("Title is required")
        return self


class UploadSource(ApiModel):
    type: Literal["upload"]
    snapshot: str | None = Field(None, pattern="^[a-f0-9]{64}$")
    upload_id: UUID
    reader_paper_id: str | None = Field(None, pattern=PAPER_ID_PATTERN, max_length=160)


class PaperSource(ApiModel):
    type: Literal["paper"]
    paper_id: str = Field(pattern=PAPER_ID_PATTERN, max_length=160)
    snapshot: str = Field(pattern="^[a-f0-9]{64}$")


class PageRange(ApiModel):
    first: int = Field(ge=1, le=2_147_483_647, strict=True)
    last: int = Field(ge=1, le=2_147_483_647, strict=True)

    @model_validator(mode="after")
    def ordered(self):
        if self.last < self.first:
            raise ValueError("The end page must not precede the first page")
        return self


class Limits(ApiModel):
    requests: int = Field(ge=1, le=2_147_483_647, strict=True)
    input_tokens: int = Field(ge=128, le=2_147_483_647, strict=True)
    output_tokens: int = Field(ge=128, le=2_147_483_647, strict=True)
    seconds: int = Field(ge=1, le=7200, strict=True)
    max_cost_usd: float | None = Field(None, gt=0, le=10000, strict=True)


class TranslationOptions(ApiModel):
    target_language: Literal["zh-CN"]
    provider_id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")
    model: str = Field(min_length=1, max_length=200)
    limits: Limits
    rights_confirmed: Literal[True]

    @field_validator("rights_confirmed", mode="before")
    @classmethod
    def explicit_consent(cls, value):
        if value is not True:
            raise ValueError("Explicit confirmation required")
        return value


class SummaryRequest(TranslationOptions):
    kind: Literal["summary"]
    source: TextSource
    outputs: list[Literal["text"]] = Field(min_length=1, max_length=1)


class PdfRequest(TranslationOptions):
    kind: Literal["pdf"]
    source: Annotated[UploadSource | PaperSource, Field(discriminator="type")]
    outputs: list[Literal["bilingual", "monolingual"]] = Field(min_length=1, max_length=2)
    pages: PageRange | Literal["all"]

    @field_validator("outputs")
    @classmethod
    def unique_artifacts(cls, outputs):
        if len(set(outputs)) != len(outputs):
            raise ValueError("Duplicate artifact")
        return sorted(outputs)


TranslationRequest = Annotated[SummaryRequest | PdfRequest, Field(discriminator="kind")]


class UploadResponse(ApiModel):
    upload_id: UUID
    sha256: str
    bytes: int
    pages: int
    expires_at: str


class TaskResponse(ApiModel):
    id: UUID
    kind: Literal["summary", "pdf"]
    status: Literal["queued", "running", "cancelling", "succeeded", "failed", "cancelled"]
    artifact_state: Literal["none", "available", "expired", "deleted", "unavailable"]
    usage_state: Literal["known", "partial", "unknown"]
    usage: Usage
    progress: TaskProgress
    quality: QualityReview | None
    source: dict[str, str]
    source_sha256: str
    source_pages: int | None
    pages: PageRange | Literal["all"] | None
    outputs: list[Literal["text", "monolingual", "bilingual"]]
    available_outputs: list[Literal["text", "monolingual", "bilingual"]]
    provider_id: str
    model: str
    target_language: str
    limits: Limits
    created_at: str
    updated_at: str
    expires_at: str
    error: TaskError | None


class History(ApiModel):
    items: list[TaskResponse]
    next_cursor: str | None


class Operation(ApiModel):
    kind: Literal["upload", "translation"]
    id: UUID
    task: TaskResponse | None = None
    upload: UploadResponse | None = None


class ServiceLimits(Limits):
    max_pdf_bytes: int
    max_pdf_pages: int
    preview_pages: int
    max_active_jobs: int


class Capabilities(ApiModel):
    api_version: Literal["1"] = "1"
    instance_id: UUID
    ready: bool
    summary: bool
    pdf: bool
    paper_source: bool
    snapshot: str | None
    target_languages: list[Literal["zh-CN"]] = ["zh-CN"]
    limits: ServiceLimits


class ProviderView(ApiModel):
    id: str
    label: str
    origin: str
    models: list[str]
    requires_key: bool
    input_usd_per_million_tokens: float | None
    output_usd_per_million_tokens: float | None


class Session(ApiModel):
    client_id: str
    label: str
    providers: list[ProviderView]
    limits: ServiceLimits
    retention_hours: int
    receipt_hours: int


class Problem(ApiModel):
    type: str = "about:blank"
    status: int
    title: str
    code: str
    retryable: bool
    action: str
    request_id: str
