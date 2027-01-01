"""Send one bounded completion and account for every dispatch, including ambiguous failures."""

import asyncio
import time
from collections.abc import Callable

import httpx
from pydantic import BaseModel, Field

from scisvc.errors import ServiceError, classify_provider_error
from scisvc.json_input import strict_json
from scisvc.provider.budget import CompletionUsage, RequestBudget
from scisvc.provider.profile import ProviderInput
from scisvc.provider.rate import _ModelRequestGate
from scisvc.retry import backoff, retry_delay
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


def make_client(provider: ProviderInput, *, list_models: bool = False) -> httpx.AsyncClient:
    base = provider.base_url.rstrip("/")
    timeout = httpx.Timeout(provider.timeout_seconds, connect=min(provider.timeout_seconds, 10))
    return httpx.AsyncClient(
        base_url=base + "/",
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
        transport=PinnedTransport(
            api_base=base, synthetic_dns=provider.synthetic_dns, list_models=list_models
        ),
    )


async def _response(
    client: httpx.AsyncClient, provider: ProviderInput, options: dict | None
) -> dict:
    key = provider.api_key.get_secret_value()
    headers = {"Authorization": "Bearer " + key} if key else {}
    method, path = ("GET", "models") if options is None else ("POST", "chat/completions")
    async with client.stream(method, path, headers=headers, json=options) as response:
        if response.status_code != 200:
            code = {
                401: "PROVIDER_AUTHENTICATION_FAILED",
                403: "PROVIDER_AUTHENTICATION_FAILED",
                429: "PROVIDER_RATE_LIMITED",
            }.get(
                response.status_code,
                "PROVIDER_REQUEST_REJECTED" if response.status_code < 500 else "PROVIDER_ERROR",
            )
            raise ServiceError(
                code,
                "The provider did not return a usable response.",
                502,
                details={
                    "http_status": response.status_code,
                    "retry_after": response.headers.get("retry-after"),
                },
            )
        data = bytearray()
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise ServiceError("MODEL_OUTPUT_INVALID", "Expected uncompressed model data.", 502)
        async for chunk in response.aiter_bytes(64 * 1024):
            if len(data) + len(chunk) > 1024 * 1024:
                raise ServiceError(
                    "MODEL_OUTPUT_TOO_LARGE", "The model response exceeded its byte limit.", 502
                )
            data.extend(chunk)
        try:
            parsed = strict_json(data.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError()
            return parsed
        except ValueError:
            raise ServiceError("MODEL_OUTPUT_INVALID", "Invalid response envelope.", 502) from None


async def _exchange(
    client: httpx.AsyncClient,
    provider: ProviderInput,
    options: dict | None,
    budget: RequestBudget | None = None,
    gate: _ModelRequestGate | None = None,
) -> dict:
    # Single logical model request. A connect failure happens before dispatch.
    # A 429 is an explicit refusal. A read/write timeout or a 5xx after a POST
    # might already have incurred charges: never repeat that exchange.
    for attempt in range(1, 4):
        try:
            return await _response(client, provider, options)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            error = classify_provider_error(exc)
        except ServiceError as exc:
            status = (exc.details or {}).get("http_status")
            if status != 429 and not (options is None and status in (500, 502, 503, 504)):
                if exc.details:
                    exc.details = {"http_status": status, "attempts": attempt}
                raise
            error = exc
        details = error.details or {}
        retry = details.pop("retry_after", None)
        error.details = {**details, "attempts": attempt}
        if gate and details.get("http_status") == 429:
            delay = retry_delay(attempt, retry)
            gate.defer(delay)
            if delay is None:
                raise error from None
        elif not await backoff(attempt, retry):
            raise error from None
        if gate:
            await gate.ready()
        if budget:
            budget.retried()
    raise AssertionError("retry bound")


async def list_models(provider: ProviderInput) -> list[str]:
    """Only the fixed discovery route. Never return an upstream body or a credential."""
    try:
        async with asyncio.timeout(15), make_client(provider, list_models=True) as client:
            rows = (await _exchange(client, provider, None)).get("data")
    except TimeoutError:
        raise ServiceError("PROVIDER_TIMEOUT", "Model discovery timed out.", 504) from None
    except httpx.HTTPError as exc:
        raise classify_provider_error(exc) from None
    key = provider.api_key.get_secret_value()
    names = [
        row["id"]
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict)
        and isinstance(row.get("id"), str)
        and 0 < len(row["id"]) <= 200
        and row["id"].isprintable()
        and row["id"].strip() == row["id"]
        and (not key or key not in row["id"])
    ]
    return sorted(set(names))[:1000]


async def _request(
    client: httpx.AsyncClient,
    provider: ProviderInput,
    options: dict,
    budget: RequestBudget,
    gate: _ModelRequestGate,
) -> _Completion:
    try:
        return _Completion.model_validate(await _exchange(client, provider, options, budget, gate))
    except ValueError:
        raise ServiceError("MODEL_OUTPUT_INVALID", "Invalid response envelope.", 502) from None


DispatchObserver = Callable[[str, float, CompletionUsage | None, bool], None]


class ModelGateway:
    """The single OpenAI-compatible request path used by checks and PDF translation."""

    def __init__(
        self,
        provider: ProviderInput,
        budget: RequestBudget | None = None,
        *,
        observe_dispatch: DispatchObserver | None = None,
    ):
        self.provider = provider
        self.observe_dispatch = observe_dispatch
        self.budget = budget or RequestBudget(provider)
        self.client = make_client(provider)
        self._gate = _ModelRequestGate(
            provider,
            self.budget.rate_limit_database,
            self.budget.rate_limit_owner,
        )

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        request_kind: str,
        json_mode: bool = False,
    ) -> tuple[str, CompletionUsage]:
        estimate = self.budget.estimate(messages, request_kind)
        field = "max_tokens" if self.provider.legacy_max_tokens else "max_completion_tokens"
        options = {"model": self.provider.model, "messages": messages, field: estimate[1]}
        if self.provider.supports_reasoning_effort:
            # Reserve medium effort for prose. Structure-only work and
            # glossary selection use the smaller reasoning setting.
            options["reasoning_effort"] = (
                "medium"
                if request_kind
                in {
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
        if json_mode and self.provider.json_mode:
            options["response_format"] = {"type": "json_object"}

        choice, request_usage = await self._dispatch(request_kind, options, estimate)
        if choice.finish_reason == "length" and request_kind != "glossary":
            # This is a completed, metered request. Never put its partial
            # text in a checkpoint. One larger request goes through the
            # normal rate and cost gates and is charged independently.
            larger = self.budget.after_truncation(estimate, request_usage)
            if larger is not None:
                choice, extra = await self._dispatch(
                    request_kind, {**options, field: larger[1]}, larger, retry=True
                )
                request_usage = _combined_usage(request_usage, extra)
        if choice.finish_reason == "length":
            raise ServiceError("MODEL_OUTPUT_TRUNCATED", "The model response was truncated.", 422)
        if not isinstance(choice.message.content, str):
            raise ServiceError("MODEL_OUTPUT_INVALID", "The model returned no text.", 502)
        content = choice.message.content.strip()
        key = self.provider.api_key.get_secret_value()
        if len(key) >= 8 and key in content:
            raise ServiceError("MODEL_OUTPUT_INVALID", "Invalid provider response.", 502)
        if not content:
            raise ServiceError("MODEL_OUTPUT_INVALID", "The model returned an empty response.", 502)
        if "<think>" in content.casefold() or "</think>" in content.casefold():
            raise ServiceError(
                "MODEL_OUTPUT_INVALID",
                "The model returned reasoning text instead of the result.",
                422,
            )
        return content, request_usage

    async def _dispatch(
        self, purpose: str, options: dict, estimate: tuple[int, int], *, retry: bool = False
    ) -> tuple[_Choice, CompletionUsage]:
        reservation = await self._gate.acquire(sum(estimate))
        try:
            self.budget.begin(estimate)
            if retry:
                self.budget.retried()
        except BaseException:
            self._gate.cancel(reservation)
            raise
        # No other thread owns the HTTP exchange. Close it and settle the
        # reservation before cancellation or timeout reaches the task owner.
        started = time.monotonic()
        request_usage = None
        length_stop = False
        try:
            async with asyncio.timeout(self.provider.timeout_seconds):
                response = await _request(
                    self.client, self.provider, options, self.budget, self._gate
                )
            request_usage = _usage(response)
            length_stop = bool(response.choices and response.choices[0].finish_reason == "length")
            self.budget.complete(estimate, request_usage)
        except TimeoutError:
            raise ServiceError("PROVIDER_TIMEOUT", "The provider timed out.", 504) from None
        except httpx.HTTPError as exc:
            raise classify_provider_error(exc) from None
        finally:
            self._gate.finish(reservation, request_usage.total_tokens if request_usage else None)
            if self.observe_dispatch:
                self.observe_dispatch(
                    purpose, time.monotonic() - started, request_usage, length_stop
                )

        if not response.choices:
            raise ServiceError("MODEL_OUTPUT_INVALID", "The model returned no text.", 502)
        choice = response.choices[0]
        if choice.message.refusal:
            raise ServiceError("MODEL_REFUSED", "The model refused this request.", 422)
        return choice, request_usage

    async def aclose(self) -> None:
        try:
            await self.client.aclose()
        finally:
            self._gate.close()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc) -> None:
        await self.aclose()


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


def _combined_usage(first: CompletionUsage, last: CompletionUsage) -> CompletionUsage:
    # The first bill is complete. Preserve any uncertainty in the second.
    def add(a, b):
        return None if a is None or b is None else a + b

    return CompletionUsage(
        add(first.prompt_tokens, last.prompt_tokens),
        add(first.completion_tokens, last.completion_tokens),
        "partial" if last.unreported_requests else "complete",
        2,
        last.unreported_requests,
        1,
    )
