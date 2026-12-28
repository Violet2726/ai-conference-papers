"""Send one bounded completion and account for every dispatch, including ambiguous failures."""

import asyncio

import httpx
from pydantic import BaseModel, Field

from scisvc.errors import ServiceError, classify_provider_error
from scisvc.json_input import strict_json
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


def make_client(provider: ProviderInput) -> httpx.AsyncClient:
    base = provider.base_url.rstrip("/")
    timeout = httpx.Timeout(provider.timeout_seconds, connect=min(provider.timeout_seconds, 10))
    return httpx.AsyncClient(
        base_url=base + "/",
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
        transport=PinnedTransport(api_base=base, synthetic_dns=provider.synthetic_dns),
    )


async def _request(
    client: httpx.AsyncClient, provider: ProviderInput, options: dict
) -> _Completion:
    key = provider.api_key.get_secret_value()
    headers = {"Authorization": "Bearer " + key} if key else {}
    async with client.stream("POST", "chat/completions", headers=headers, json=options) as response:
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
        async for chunk in response.aiter_bytes(64 * 1024):
            if len(data) + len(chunk) > 1024 * 1024:
                raise ServiceError(
                    "MODEL_OUTPUT_TOO_LARGE", "The model response exceeded its byte limit.", 502
                )
            data.extend(chunk)
        try:
            return _Completion.model_validate(strict_json(data.decode("utf-8")))
        except ValueError:
            raise ServiceError("MODEL_OUTPUT_INVALID", "Invalid response envelope.", 502) from None


class ModelGateway:
    """The single OpenAI-compatible request path used by checks and PDF translation."""

    def __init__(
        self,
        provider: ProviderInput,
        budget: RequestBudget | None = None,
    ):
        self.provider = provider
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
        options = {
            "model": self.provider.model,
            "messages": messages,
            "max_completion_tokens": estimate[1],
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

        reservation = await self._gate.acquire(sum(estimate))
        try:
            self.budget.begin(estimate)
        except BaseException:
            self._gate.cancel(reservation)
            raise
        # No other thread owns the HTTP exchange. Close it and settle the
        # reservation before cancellation or timeout reaches the task owner.
        tokens = None
        try:
            async with asyncio.timeout(self.provider.timeout_seconds):
                response = await _request(self.client, self.provider, options)
            request_usage = _usage(response)
            tokens = request_usage.total_tokens
            self.budget.complete(estimate, request_usage)
        except TimeoutError:
            raise ServiceError("PROVIDER_TIMEOUT", "The provider timed out.", 504) from None
        except httpx.HTTPError as exc:
            raise classify_provider_error(exc) from None
        finally:
            self._gate.finish(reservation, tokens)

        if not response.choices or not isinstance(response.choices[0].message.content, str):
            raise ServiceError("MODEL_OUTPUT_INVALID", "The model returned no text.", 502)
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise ServiceError("MODEL_OUTPUT_TRUNCATED", "The model response was truncated.", 422)
        if getattr(choice.message, "refusal", None):
            raise ServiceError("MODEL_REFUSED", "The model refused this request.", 422)
        content = choice.message.content.strip()
        if not content:
            raise ServiceError("MODEL_OUTPUT_INVALID", "The model returned an empty response.", 502)
        if "<think>" in content.casefold() or "</think>" in content.casefold():
            raise ServiceError(
                "MODEL_OUTPUT_INVALID",
                "The model returned reasoning text instead of the result.",
                422,
            )
        return content, request_usage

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
