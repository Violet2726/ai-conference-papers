"""Reserve request, token and cost budgets and expose usage with missing values intact."""

import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass

from scisvc.errors import ServiceError
from scisvc.models import Usage
from scisvc.provider.profile import ProviderInput


@dataclass(frozen=True, slots=True)
class CompletionUsage:
    prompt_tokens: int | None
    completion_tokens: int | None
    status: str = "unknown"
    model_requests: int = 0
    unreported_requests: int = 0

    @property
    def total_tokens(self) -> int | None:
        if self.prompt_tokens is None or self.completion_tokens is None:
            return None
        return self.prompt_tokens + self.completion_tokens


class RequestBudget:
    """Per-translation request, token, and optional caller-priced cost guard."""

    def __init__(
        self,
        provider: ProviderInput,
        *,
        request_limit: int | None = None,
        output_limit: int | None = None,
        on_update: Callable[[CompletionUsage], None] | None = None,
        rate_limit_database: str | None = None,
        rate_limit_owner: str | None = None,
    ):
        self.provider = provider
        self.request_limit = min(
            request_limit or provider.max_model_requests, provider.max_model_requests
        )
        requested_output_limit = (
            provider.max_output_tokens_per_request if output_limit is None else output_limit
        )
        self.output_limit = min(
            requested_output_limit,
            provider.max_output_tokens_per_request,
            provider.max_completion_tokens,
        )
        self.on_update = on_update
        self.rate_limit_database = rate_limit_database
        self.rate_limit_owner = rate_limit_owner or secrets.token_hex(16)
        self._lock = threading.Lock()
        self._next_id = 0
        self._requests = 0
        self._reported = 0
        self._prompt_reported = 0
        self._completion_reported = 0
        self._prompt_tokens = 0
        self._completion_tokens = 0
        self._prompt_budget_used = 0
        self._completion_budget_used = 0
        self._cost_budget_used = 0.0
        self.cancelled = threading.Event()
        self._tickets: dict[int, tuple[int, int, float, str]] = {}
        self._request_profile: dict[str, dict[str, float | int]] = {}

    @staticmethod
    def estimate_prompt_tokens(messages: list[dict[str, str]]) -> int:
        return sum(
            len(str(message.get("content", "")).encode("utf-8")) + 32 for message in messages
        )

    def output_cap(self, messages: list[dict[str, str]], request_kind: str) -> int:
        """Right-size one request's output ceiling to its input.

        Reserving the full per-request ceiling (16,384 by default) for
        every call made short title/repair requests hold completion
        budget, TPM gate capacity, and cost reservation far beyond any
        plausible output (a full paper reserved 507,904 completion
        tokens for 31 title fragments that produced 4,423). A faithful
        translation's output is bounded by its input scale; the prompt
        byte estimate already overstates English token counts several
        times over, and the floor leaves room for reasoning tokens on
        medium-effort kinds. The configured ceiling always wins.
        """
        floor = (
            4096
            if request_kind
            in {
                "title_abstract",
                "paragraph_batch",
                "paragraph_continuation",
                "paragraph_fallback",
                "paragraph_repair",
                "marker_repair",
                "paragraph_sentence_repair",
                "paragraph_short_line_repair",
            }
            else 1024
        )
        return min(self.output_limit, max(floor, self.estimate_prompt_tokens(messages)))

    def begin(self, messages: list[dict[str, str]], request_kind: str = "translation") -> int:
        if self.cancelled.is_set():
            raise ServiceError("TASK_CANCELLED", "Task closed.", 409)
        prompt_estimate = self.estimate_prompt_tokens(messages)
        output_cap = self.output_cap(messages, request_kind)
        input_rate = self.provider.input_usd_per_million_tokens
        output_rate = self.provider.output_usd_per_million_tokens
        cost_reservation = (
            (prompt_estimate * input_rate + output_cap * output_rate) / 1_000_000
            if input_rate is not None and output_rate is not None
            else 0.0
        )
        with self._lock:
            if self._requests >= self.request_limit:
                raise ServiceError(
                    "MODEL_BUDGET_EXCEEDED",
                    "The model request budget for this translation is exhausted.",
                    422,
                )
            if self._prompt_budget_used + prompt_estimate > self.provider.max_prompt_tokens:
                raise ServiceError(
                    "MODEL_BUDGET_EXCEEDED",
                    "The estimated prompt-token budget for this translation is exhausted.",
                    422,
                )
            if self._completion_budget_used + output_cap > self.provider.max_completion_tokens:
                raise ServiceError(
                    "MODEL_BUDGET_EXCEEDED",
                    "The completion-token budget for this translation is exhausted.",
                    422,
                )
            if (
                self.provider.max_cost_usd is not None
                and self._cost_budget_used + cost_reservation > self.provider.max_cost_usd
            ):
                raise ServiceError(
                    "MODEL_COST_BUDGET_EXCEEDED",
                    "The estimated model-cost budget for this translation is exhausted.",
                    422,
                )
            ticket = self._next_id
            self._next_id += 1
            self._requests += 1
            self._prompt_budget_used += prompt_estimate
            self._completion_budget_used += output_cap
            self._cost_budget_used += cost_reservation
            self._tickets[ticket] = prompt_estimate, output_cap, cost_reservation, request_kind
            profile = self._request_profile.setdefault(request_kind, _empty_request_profile())
            profile["requests"] += 1
            profile["estimated_prompt_tokens"] += prompt_estimate
            profile["reserved_completion_tokens"] += output_cap
        self._notify()
        return ticket

    def complete(
        self,
        ticket: int,
        usage: CompletionUsage,
        *,
        elapsed_seconds: float = 0,
        rate_wait_seconds: float = 0,
    ) -> None:
        with self._lock:
            reservation = self._tickets.pop(ticket, None)
            if reservation is None:
                return
            prompt_estimate, output_cap, cost_reservation, request_kind = reservation
            profile = self._request_profile[request_kind]
            profile["responses"] += 1
            profile["latency_seconds"] += elapsed_seconds
            profile["rate_wait_seconds"] += rate_wait_seconds
            if usage.prompt_tokens is not None:
                self._prompt_reported += 1
                self._prompt_tokens += usage.prompt_tokens
                profile["prompt_tokens"] += usage.prompt_tokens
                self._prompt_budget_used += usage.prompt_tokens - prompt_estimate
            if usage.completion_tokens is not None:
                self._completion_reported += 1
                self._completion_tokens += usage.completion_tokens
                profile["completion_tokens"] += usage.completion_tokens
                self._completion_budget_used += usage.completion_tokens - output_cap
            if usage.prompt_tokens is not None and usage.completion_tokens is not None:
                self._reported += 1
                profile["reported_requests"] += 1
                input_rate = self.provider.input_usd_per_million_tokens
                output_rate = self.provider.output_usd_per_million_tokens
                if input_rate is not None and output_rate is not None:
                    actual_cost = (
                        usage.prompt_tokens * input_rate + usage.completion_tokens * output_rate
                    ) / 1_000_000
                    self._cost_budget_used += actual_cost - cost_reservation
            if (
                self._prompt_budget_used > self.provider.max_prompt_tokens
                or self._completion_budget_used > self.provider.max_completion_tokens
                or (
                    self.provider.max_cost_usd is not None
                    and self._cost_budget_used > self.provider.max_cost_usd
                )
            ):
                self._notify_locked()
                raise ServiceError(
                    "MODEL_BUDGET_EXCEEDED",
                    "Provider-reported usage exceeded the configured model budget.",
                    422,
                )
        self._notify()

    def unresolved(
        self,
        ticket: int,
        *,
        error_code: str,
        elapsed_seconds: float = 0,
        rate_wait_seconds: float = 0,
    ) -> None:
        # Keep the worst-case reservation: the provider may have received the request.
        with self._lock:
            reservation = self._tickets.pop(ticket, None)
            if reservation is None:
                return
            request_kind = reservation[3]
            profile = self._request_profile[request_kind]
            profile["failed_requests"] += 1
            # Store only stable categories, never upstream bodies or exception text.
            category = {
                "PROVIDER_TIMEOUT": "timeouts",
                "PROVIDER_RATE_LIMITED": "rate_limits",
                "PROVIDER_UNREACHABLE": "connection_errors",
                "PROVIDER_AUTHENTICATION_FAILED": "authentication_errors",
                "PROVIDER_REQUEST_REJECTED": "rejected_requests",
            }.get(error_code, "other_errors")
            profile[category] = profile.get(category, 0) + 1
            profile["latency_seconds"] += elapsed_seconds
            profile["rate_wait_seconds"] += rate_wait_seconds
            usage = self._usage_locked()
        if self.on_update:
            self.on_update(usage)

    def request_profile(self) -> dict[str, dict[str, float | int]]:
        with self._lock:
            return {kind: values.copy() for kind, values in self._request_profile.items()}

    def usage(self) -> CompletionUsage:
        with self._lock:
            return self._usage_locked()

    def _usage_locked(self) -> CompletionUsage:
        unreported = self._requests - self._reported
        has_reported_tokens = self._prompt_reported > 0 or self._completion_reported > 0
        status = (
            "complete"
            if self._requests > 0 and unreported == 0
            else "partial"
            if has_reported_tokens
            else "unknown"
        )
        return CompletionUsage(
            self._prompt_tokens if self._prompt_reported else None,
            self._completion_tokens if self._completion_reported else None,
            status,
            self._requests,
            unreported,
        )

    def _notify_locked(self) -> None:
        callback = self.on_update
        if callback:
            callback(self._usage_locked())

    def _notify(self) -> None:
        callback = self.on_update
        if callback:
            callback(self.usage())


def _empty_request_profile() -> dict[str, float | int]:
    return {
        "requests": 0,
        "responses": 0,
        "failed_requests": 0,
        "reported_requests": 0,
        "estimated_prompt_tokens": 0,
        "reserved_completion_tokens": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "latency_seconds": 0.0,
        "rate_wait_seconds": 0.0,
    }


def public_usage(provider: ProviderInput, usage: CompletionUsage) -> Usage:
    total = usage.total_tokens
    input_price = provider.input_usd_per_million_tokens
    output_price = provider.output_usd_per_million_tokens
    estimated = None
    source = None
    if (
        usage.status == "complete"
        and usage.prompt_tokens is not None
        and usage.completion_tokens is not None
        and input_price is not None
        and output_price is not None
    ):
        estimated = round(
            (usage.prompt_tokens * input_price + usage.completion_tokens * output_price)
            / 1_000_000,
            8,
        )
        source = "operator_rates"
    return Usage(
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        total_tokens=total,
        status=usage.status,
        model_requests=usage.model_requests,
        unreported_requests=usage.unreported_requests,
        estimated_cost_usd=estimated,
        cost_estimate_source=source,
    )
