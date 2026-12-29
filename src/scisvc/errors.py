from dataclasses import dataclass

from scisvc.models import Usage

SAFE_ERRORS = {
    "PAPER_SOURCE_DISABLED": ("Publisher retrieval is disabled. Upload an authorized PDF.", 422),
    "PAPER_NOT_FOUND": ("The paper is not in this catalog.", 404),
    "PAPER_FILE_MISMATCH": ("Could not verify the paper title on the first PDF page.", 422),
    "PAPER_SOURCE_UNAVAILABLE": ("No approved publisher copy is available.", 422),
    "SNAPSHOT_MISMATCH": ("The paper catalog version has changed.", 409),
    "CATALOG_INTEGRITY_FAILED": ("The publisher catalog could not be verified.", 503),
    "PUBLISHER_ACCESS_REQUIRED": (
        "The publisher requires browser access. Upload an authorized PDF.",
        422,
    ),
    "PUBLISHER_NOT_FOUND": ("The publisher could not find this PDF.", 422),
    "PUBLISHER_REDIRECT_BLOCKED": ("Publisher redirection was not allowed.", 422),
    "PUBLISHER_NOT_PDF": ("The publisher did not return a PDF.", 422),
    "PUBLISHER_RATE_LIMITED": ("The publisher is limiting requests.", 429),
    "PUBLISHER_UNAVAILABLE": ("The publisher is unavailable.", 502),
    "PUBLISHER_TIMEOUT": ("The publisher download timed out.", 504),
    "PUBLISHER_INTERRUPTED": ("The publisher download was interrupted.", 502),
    "PUBLISHER_EGRESS_DENIED": ("Network policy prevented the publisher connection.", 403),
    "PDF_TOO_LARGE": ("The PDF exceeds the service limit.", 413),
    "PDF_INSPECTION_TIMEOUT": ("The PDF did not finish validation in time.", 504),
    "CLOUD_PUBLICATION_FAILED": ("The outputs could not be stored and verified.", 503),
    "CHECKPOINT_READY": ("A resumable boundary was reached before the next request.", 409),
    "RESUME_MISMATCH": ("The saved translation belongs to a different document or selection.", 409),
    "RESUME_UNAVAILABLE": ("Saved work could not be verified. No new requests were sent.", 410),
    "PROVIDER_ERROR": ("The provider request failed. Review usage before another attempt.", 502),
    "EGRESS_DENIED": ("Outbound policy denied the connection.", 403),
    "ARTIFACT_UNAVAILABLE": ("The artifact is no longer available.", 410),
    "MODEL_CHANNEL_INVALID": ("The model channel closed without a valid response.", 502),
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
        "The provider is limiting requests.",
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
    "WORKER_RESTARTED": (
        "The service restarted before completion. Check usage before another attempt.",
        503,
    ),
    "WORKER_SHUTDOWN": (
        "The service stopped before completion. Check usage before another attempt.",
        503,
    ),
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


def diagnostics(details: dict | None) -> dict:
    """Only small numeric diagnostics may survive the worker. Never bodies, URLs or headers."""
    result = {}
    for key, first, last in (("http_status", 100, 599), ("attempts", 1, 3)):
        n = (details or {}).get(key)
        if type(n) is int and first <= n <= last:
            result[key] = n
    return result


def classify_provider_error(exc: Exception) -> ServiceError:
    import httpx

    if isinstance(exc, ServiceError):
        return exc
    if isinstance(exc, httpx.TimeoutException):
        return ServiceError("PROVIDER_TIMEOUT", "The provider timed out.", 504)
    if isinstance(exc, httpx.HTTPError):
        return ServiceError("PROVIDER_UNREACHABLE", "The provider response was interrupted.", 502)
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
