"""Reserve request, token and cost budgets and expose usage with missing values intact."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass

from scisvc.channel import GLOSSARY_OUTPUT_LIMIT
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
    retries: int = 0
    reused: int = 0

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
        on_update: Callable[[CompletionUsage], None] | None = None,
        rate_limit_database: str | None = None,
        rate_limit_owner: str | None = None,
    ):
        self.provider = provider
        self.output_limit = min(
            provider.max_output_tokens_per_request, provider.max_completion_tokens
        )
        self.on_update = on_update
        self.rate_limit_database = rate_limit_database
        self.rate_limit_owner = rate_limit_owner or secrets.token_hex(16)
        self._requests = 0
        self._retries = 0
        self._reused = 0
        self._reported = 0
        self._prompt_reported = 0
        self._completion_reported = 0
        self._prompt_tokens = 0
        self._completion_tokens = 0
        self._prompt_budget_used = 0
        self._completion_budget_used = 0
        self._cost_budget_used = 0.0

    def estimate(self, messages: list[dict[str, str]], request_kind: str) -> tuple[int, int]:
        """Reserve the same input estimate and output cap for rate and job limits."""
        prompt = sum(len(m["content"].encode("utf-8")) + 32 for m in messages)
        if request_kind == "glossary":
            return prompt, min(self.output_limit, GLOSSARY_OUTPUT_LIMIT, max(1024, prompt))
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
        return prompt, min(self.output_limit, max(floor, prompt))

    def after_truncation(
        self, estimate: tuple[int, int], usage: CompletionUsage
    ) -> tuple[int, int] | None:
        """Only an acknowledged hit on our smaller estimate can use spare capacity."""
        prompt, cap = estimate
        p = self.provider
        if (
            usage.status != "complete"
            or usage.completion_tokens != cap
            or self._requests >= p.max_model_requests
            or self._prompt_budget_used + prompt > p.max_prompt_tokens
        ):
            return None
        larger = min(
            2 * cap, self.output_limit, p.max_completion_tokens - self._completion_budget_used
        )
        if p.max_tokens_per_minute is not None:
            larger = min(larger, p.max_tokens_per_minute - prompt)
        if larger <= cap or (
            p.max_cost_usd is not None
            and self._cost_budget_used + self._price(prompt, larger) > p.max_cost_usd
        ):
            return None
        return prompt, larger

    def _price(self, prompt: int, completion: int) -> float:
        return (
            prompt * (self.provider.input_usd_per_million_tokens or 0)
            + completion * (self.provider.output_usd_per_million_tokens or 0)
        ) / 1_000_000

    def begin(self, estimate: tuple[int, int]) -> None:
        """Record a dispatch before sending it. Without a reply the reservation stands."""
        prompt_estimate, output_cap = estimate
        cost_reservation = self._price(*estimate)
        if self._requests >= self.provider.max_model_requests:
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
        self._requests += 1
        self._prompt_budget_used += prompt_estimate
        self._completion_budget_used += output_cap
        self._cost_budget_used += cost_reservation
        self._notify()

    def complete(self, estimate: tuple[int, int], usage: CompletionUsage) -> None:
        prompt, completion = estimate
        if usage.prompt_tokens is not None:
            self._prompt_reported += 1
            self._prompt_tokens += usage.prompt_tokens
            self._prompt_budget_used += usage.prompt_tokens - prompt
        if usage.completion_tokens is not None:
            self._completion_reported += 1
            self._completion_tokens += usage.completion_tokens
            self._completion_budget_used += usage.completion_tokens - completion
        if usage.prompt_tokens is not None and usage.completion_tokens is not None:
            self._reported += 1
            self._cost_budget_used += self._price(
                usage.prompt_tokens, usage.completion_tokens
            ) - self._price(*estimate)
        self._notify()
        if (
            self._prompt_budget_used > self.provider.max_prompt_tokens
            or self._completion_budget_used > self.provider.max_completion_tokens
            or (
                self.provider.max_cost_usd is not None
                and self._cost_budget_used > self.provider.max_cost_usd
            )
        ):
            raise ServiceError(
                "MODEL_BUDGET_EXCEEDED",
                "Provider-reported usage exceeded the configured model budget.",
                422,
            )

    def retried(self):
        self._retries += 1
        self._notify()

    @property
    def reserved_tokens(self) -> tuple[int, int]:
        """Actual reported counts, or conservative reservations when absent."""
        return self._prompt_budget_used, self._completion_budget_used

    def reused(self):
        self._reused += 1
        self._notify()

    def usage(self) -> CompletionUsage:
        unreported = self._requests - self._reported
        has_reported_tokens = self._prompt_reported > 0 or self._completion_reported > 0
        status = "complete" if unreported == 0 else "partial" if has_reported_tokens else "unknown"
        return CompletionUsage(
            self._prompt_tokens if self._prompt_reported else None,
            self._completion_tokens if self._completion_reported else None,
            status,
            self._requests,
            unreported,
            self._retries,
            self._reused,
        )

    def _notify(self) -> None:
        callback = self.on_update
        if callback:
            callback(self.usage())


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
        retries=usage.retries,
        reused=usage.reused,
        estimated_cost_usd=estimated,
        cost_estimate_source=source,
    )
