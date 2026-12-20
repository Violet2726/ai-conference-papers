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


class QualityReviewReason(ApiModel):
    code: Literal[
        "possible_untranslated",
        "alignment_unverified",
        "upstream_fallback_used",
        "no_translatable_content",
        "pdf_links_not_fully_preserved",
        "pdf_text_not_fully_searchable",
    ]
    # One-based pages in the source paper and in the output PDF. Both are
    # named so a reader can find the page in either document; the mapping
    # is resolved here, once, instead of in every client.
    source_pages: list[int] = []
    output_pages: list[int] = []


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
    if metrics.get("alignment_unverified_pages"):
        # Alignment unverified is a limit of the checker (geometry anchors
        # could not prove block correspondence), not evidence of missing
        # translation; it stays its own reason and never downgrades the
        # content-coverage status.
        reasons.append(reason("alignment_unverified", metrics["alignment_unverified_pages"]))
    if metrics.get("pdf_unsearchable_pages"):
        reasons.append(
            reason("pdf_text_not_fully_searchable", metrics["pdf_unsearchable_pages"])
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
