from dataclasses import dataclass

from scisvc.models import Usage

SAFE_ERRORS = {
    "INVALID_JOB_PATH": ("The job input path was invalid.", 500),
    "SOURCE_RECOVERY_FAILED": (
        "The service could not restore the source after task admission failed.",
        500,
    ),
    "INVALID_PDF": ("The file is not a readable, unencrypted PDF.", 422),
    "PDF_PAGE_LIMIT_EXCEEDED": ("The PDF exceeds the configured page limit.", 413),
    "UPLOAD_QUOTA_EXCEEDED": ("The client or service upload-storage quota is full.", 429),
    "ARTIFACT_STORAGE_LIMIT": ("The service or client artifact-storage quota is full.", 507),
    "INPUT_STORAGE_LIMIT": ("The service or client input-storage quota is full.", 429),
    "TOTAL_STORAGE_LIMIT": ("The service storage budget is full.", 507),
    "INSUFFICIENT_DISK_SPACE": (
        "The service does not have enough free disk space to translate this PDF.",
        507,
    ),
    "SERVICE_NOT_READY": ("The translation service is not ready to accept PDF tasks.", 503),
    "OUTPUT_TOO_LARGE": ("The requested PDF outputs exceed the configured output limit.", 413),
    "PAGE_RANGE_OUT_OF_BOUNDS": ("The requested page range is outside the document.", 422),
    "PROVIDER_AUTHENTICATION_FAILED": ("The provider rejected the API key.", 422),
    "PROVIDER_RATE_LIMITED": (
        "The provider rate limited this translation. No automatic retry was made.",
        429,
    ),
    "PROVIDER_TIMEOUT": ("The provider did not respond before the request timeout.", 504),
    "PROVIDER_UNREACHABLE": ("The provider could not be reached.", 502),
    "PROVIDER_REQUEST_REJECTED": ("The provider rejected a request or model parameter.", 422),
    "MODEL_BUDGET_EXCEEDED": ("The configured model request or token budget was exhausted.", 422),
    "MODEL_COST_BUDGET_EXCEEDED": (
        "The configured estimated model-cost budget was exhausted.",
        422,
    ),
    "MODEL_OUTPUT_INVALID": ("The model returned an invalid translation response.", 422),
    "MODEL_OUTPUT_TRUNCATED": ("The model response was truncated by its output limit.", 422),
    "MODEL_OUTPUT_TOO_LARGE": ("The model response exceeded the output limit.", 422),
    "MODEL_OUTPUT_INCOMPLETE": ("The translated text appears incomplete.", 422),
    "MODEL_LANGUAGE_MISMATCH": ("The model did not return Simplified Chinese.", 422),
    "MODEL_REFUSED": ("The model refused to translate this text.", 422),
    "MODEL_CAPABILITY_CHECK_FAILED": (
        "The model did not pass the translation capability check.",
        422,
    ),
    "PROTECTED_CONTENT_MISMATCH": (
        "The model changed protected formulas, values, or citations.",
        422,
    ),
    "UNSUPPORTED_SCANNED_PDF": (
        "This scanned or image-only PDF is not supported by the current configuration.",
        422,
    ),
    "OUTPUT_MISSING": ("The translation engine did not produce every requested output.", 500),
    "OUTPUT_INVALID": ("The translation engine produced an invalid or incomplete PDF.", 500),
    "OUTPUT_COVERAGE_FAILED": ("The generated PDF did not cover the requested pages.", 500),
    "OUTPUT_TRANSLATION_MISSING": (
        "The generated PDF contains no detectable Chinese translation.",
        500,
    ),
    "TRANSLATION_OUTPUT_FAILED": (
        "The engine reported a translation or placeholder failure.",
        502,
    ),
    "TRANSLATION_COVERAGE_FAILED": (
        "One or more readable paper paragraphs were not translated completely.",
        502,
    ),
    "TRANSLATION_TRACKING_MISSING": (
        "The engine did not return the expected paragraph-validation record.",
        502,
    ),
    "TRANSLATION_TRACKING_INCOMPLETE": (
        "The engine did not return paragraph-validation records for every requested page.",
        502,
    ),
    "TRANSLATION_TRACKING_INVALID": (
        "The engine returned an invalid paragraph-validation record.",
        502,
    ),
    "WORKER_RESOURCE_LIMIT": (
        "The document worker exceeded its memory or temporary-storage budget.",
        413,
    ),
    "TASK_TIMEOUT": ("The task exceeded the configured maximum runtime and was stopped.", 504),
    "WORKER_RESTARTED": ("The service restarted before the task completed; submit it again.", 503),
    "WORKER_SHUTDOWN": ("The service stopped before the task completed; submit it again.", 503),
    "TRANSLATION_FAILED": ("The document could not be translated. The output was discarded.", 502),
    "TASK_CANCELLED": ("The task was cancelled by its owner.", 200),
    "ENGINE_WORKER_FAILED": (
        "The document worker exited unexpectedly. The output was discarded.",
        502,
    ),
}


@dataclass(slots=True)
class ServiceError(Exception):
    code: str
    message: str
    status_code: int = 400
    usage: Usage | None = None
    details: dict[str, object] | None = None

    def __str__(self) -> str:
        return self.message


def classify_provider_error(exc: Exception) -> ServiceError:
    import openai

    if isinstance(exc, ServiceError):
        return exc
    current: BaseException | None = exc
    while current is not None:
        if isinstance(current, openai.AuthenticationError):
            return ServiceError(
                "PROVIDER_AUTHENTICATION_FAILED", "The provider rejected the API key.", 422
            )
        if isinstance(current, openai.RateLimitError):
            return ServiceError(
                "PROVIDER_RATE_LIMITED", "The provider rate limited this request.", 429
            )
        if isinstance(current, openai.APITimeoutError):
            return ServiceError(
                "PROVIDER_TIMEOUT", "The provider did not respond before the timeout.", 504
            )
        if isinstance(current, openai.APIConnectionError):
            return ServiceError("PROVIDER_UNREACHABLE", "The provider could not be reached.", 502)
        if isinstance(current, openai.BadRequestError):
            return ServiceError(
                "PROVIDER_REQUEST_REJECTED", "The provider rejected the request or model.", 422
            )
        if isinstance(current, openai.APIStatusError):
            return ServiceError(
                "PROVIDER_ERROR",
                "The provider returned an error response.",
                502,
                details={"provider_status_code": int(current.status_code)},
            )
        current = current.__cause__ or current.__context__
    return ServiceError("PROVIDER_ERROR", "The provider request failed.", 502)


def classify_engine_error(exc: Exception | str) -> str:
    if isinstance(exc, Exception):
        classified = classify_provider_error(exc)
        if classified.code != "PROVIDER_ERROR":
            return classified.code
        text = str(exc).lower()
    else:
        text = exc.lower()
    if "no space left" in text:
        return "INSUFFICIENT_DISK_SPACE"
    if "scanned" in text or "ocr" in text:
        return "UNSUPPORTED_SCANNED_PDF"
    if "rate limit" in text or "ratelimit" in text or "429" in text:
        return "PROVIDER_RATE_LIMITED"
    if "timeout" in text:
        return "PROVIDER_TIMEOUT"
    if "auth" in text or "401" in text or "403" in text:
        return "PROVIDER_AUTHENTICATION_FAILED"
    if "budget" in text:
        return "MODEL_BUDGET_EXCEEDED"
    return "TRANSLATION_FAILED"
