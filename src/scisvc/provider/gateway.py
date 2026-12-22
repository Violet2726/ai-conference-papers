"""Send one bounded completion and account for every dispatch, including ambiguous failures."""

import time

import httpx
from pydantic import BaseModel, Field, ValidationError

from scisvc.errors import ServiceError, classify_provider_error
from scisvc.provider.budget import CompletionUsage, RequestBudget
from scisvc.provider.profile import ProviderInput
from scisvc.provider.rate import _ModelRequestGate
from scisvc.security import PinnedTransport


class _Message(BaseModel):
    content: str | None = None
    refusal: str | None = None


class _Choice(BaseModel):
    message: _Message
    finish_reason: str | None = None


class _Count(BaseModel):
    prompt_tokens: int | None = Field(None, ge=0, strict=True)
    completion_tokens: int | None = Field(None, ge=0, strict=True)


class _Completion(BaseModel):
    choices: list[_Choice]
    usage: _Count | None = None


def make_client(provider: ProviderInput, base_url: str | None = None) -> httpx.Client:
    base = (base_url or provider.base_url).rstrip("/")
    timeout = httpx.Timeout(provider.timeout_seconds, connect=min(provider.timeout_seconds, 10))
    return httpx.Client(
        base_url=base + "/",
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
        transport=PinnedTransport(api_base=base),
    )


def _request(client: httpx.Client, provider: ProviderInput, options: dict) -> _Completion:
    key = provider.api_key.get_secret_value()
    headers = {"Authorization": "Bearer " + key} if key else {}
    with client.stream("POST", "chat/completions", headers=headers, json=options) as response:
        if response.status_code != 200:
            code = {
                401: "PROVIDER_AUTHENTICATION_FAILED",
                403: "PROVIDER_AUTHENTICATION_FAILED",
                429: "PROVIDER_RATE_LIMITED",
            }.get(
                response.status_code,
                "PROVIDER_REQUEST_REJECTED" if response.status_code < 500 else "PROVIDER_ERROR",
            )
            raise ServiceError(code, "The provider did not return a usable response.", 502)
        data = bytearray()
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise ServiceError("MODEL_OUTPUT_INVALID", "Expected uncompressed model data.", 502)
        for chunk in response.iter_bytes(64 * 1024):
            if len(data) + len(chunk) > 1024 * 1024:
                raise ServiceError(
                    "MODEL_OUTPUT_TOO_LARGE", "The model response exceeded its byte limit.", 502
                )
            data.extend(chunk)
        try:
            return _Completion.model_validate_json(data)
        except ValidationError:
            raise ServiceError("MODEL_OUTPUT_INVALID", "Invalid response envelope.", 502) from None


class ModelGateway:
    """The single OpenAI-compatible request path used by checks and PDF translation."""

    def __init__(
        self,
        provider: ProviderInput,
        budget: RequestBudget | None = None,
        base_url: str | None = None,
    ):
        self.provider = provider
        self.budget = budget or RequestBudget(provider)
        self.client = make_client(provider, base_url)
        self._gate = _ModelRequestGate(
            provider,
            base_url or provider.base_url,
            self.budget.rate_limit_database,
            self.budget.rate_limit_owner,
        )

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        request_kind: str,
        json_mode: bool = False,
    ) -> tuple[str, CompletionUsage]:
        prompt_estimate = self.budget.estimate_prompt_tokens(messages)
        output_cap = self.budget.output_cap(messages, request_kind)
        reserved_tokens = prompt_estimate + output_cap
        reservation, wait_seconds = self._gate.acquire(reserved_tokens, self.budget.cancelled)
        ticket: int | None = None
        gate_finished = False
        started_at = time.perf_counter()
        try:
            ticket = self.budget.begin(messages, request_kind)
            options = {
                "model": self.provider.model,
                "messages": messages,
                "max_completion_tokens": output_cap,
            }
            if self.provider.supports_reasoning_effort:
                # Full-paragraph translation and glossary tgt review keep
                # medium effort -- both are semantic judgements. Term
                # extraction (deterministically validated downstream) and
                # short title fragments measured completion tokens well
                # above prompt tokens at medium on a full paper, so they
                # run at low; marker repair is mechanical, also low.
                options["reasoning_effort"] = (
                    "medium"
                    if request_kind
                    in {
                        "glossary_review",
                        "title_abstract",
                        "paragraph_batch",
                        "paragraph_fallback",
                        "paragraph_repair",
                        "paragraph_sentence_repair",
                        "paragraph_short_line_repair",
                    }
                    else "low"
                    if request_kind in {"marker_repair", "glossary", "title_fragment"}
                    else "none"
                )
            if json_mode:
                options["response_format"] = {"type": "json_object"}
            if self.budget.cancelled.is_set():
                raise ServiceError("TASK_CANCELLED", "Task closed.", 409)
            response = _request(self.client, self.provider, options)
            request_usage = _usage(response)
            self._gate.finish(reservation, request_usage.total_tokens)
            gate_finished = True
            self.budget.complete(
                ticket,
                request_usage,
                elapsed_seconds=time.perf_counter() - started_at,
                rate_wait_seconds=wait_seconds,
            )
            if not response.choices or not isinstance(response.choices[0].message.content, str):
                raise ServiceError("MODEL_OUTPUT_INVALID", "The model returned no text.", 502)
            choice = response.choices[0]
            if choice.finish_reason == "length":
                raise ServiceError(
                    "MODEL_OUTPUT_TRUNCATED", "The model response was truncated.", 422
                )
            if getattr(choice.message, "refusal", None):
                raise ServiceError("MODEL_REFUSED", "The model refused this request.", 422)
            content = choice.message.content.strip()
            if not content:
                raise ServiceError(
                    "MODEL_OUTPUT_INVALID", "The model returned an empty response.", 502
                )
            if "<think>" in content.casefold() or "</think>" in content.casefold():
                raise ServiceError(
                    "MODEL_OUTPUT_INVALID",
                    "The model returned reasoning text instead of the result.",
                    422,
                )
            return content, request_usage
        except BaseException as exc:
            error = classify_provider_error(exc) if isinstance(exc, Exception) else None
            if ticket is not None:
                self.budget.unresolved(
                    ticket,
                    error_code=error.code if error else "INTERRUPTED",
                    elapsed_seconds=time.perf_counter() - started_at,
                    rate_wait_seconds=wait_seconds,
                )
            if not gate_finished:
                try:
                    if ticket is None:
                        self._gate.cancel(reservation)
                    else:
                        self._gate.finish(reservation, None)
                except Exception:
                    pass
            if error is None or error is exc:
                raise
            raise error from None

    def close(self) -> None:
        try:
            self.client.close()
        finally:
            self._gate.close()

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


def _usage(response) -> CompletionUsage:
    usage = getattr(response, "usage", None)
    if not usage:
        return CompletionUsage(None, None, "unknown", 1, 1)
    prompt_tokens = getattr(usage, "prompt_tokens", None)
    completion_tokens = getattr(usage, "completion_tokens", None)
    complete = prompt_tokens is not None and completion_tokens is not None
    partial = prompt_tokens is not None or completion_tokens is not None
    return CompletionUsage(
        prompt_tokens,
        completion_tokens,
        "complete" if complete else "partial" if partial else "unknown",
        1,
        0 if complete else 1,
    )
