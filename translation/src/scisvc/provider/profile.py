"""Internal per-job provider profile assembled from operator policy and the active request."""

from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator

from scisvc.config import validate_timeout
from scisvc.models import ApiModel


class ProviderInput(ApiModel):
    protocol: Literal["openai-chat-completions"] = "openai-chat-completions"
    base_url: str = Field(min_length=8, max_length=512)
    api_key: SecretStr = Field(max_length=8192, json_schema_extra={"writeOnly": True})
    model: str = Field(min_length=1, max_length=200)
    timeout_seconds: int = Field(default=180, ge=5, le=7200)
    input_usd_per_million_tokens: float | None = Field(default=None, ge=0, le=100000)
    output_usd_per_million_tokens: float | None = Field(default=None, ge=0, le=100000)
    max_model_requests: int = Field(default=2000, ge=1, le=2_147_483_647)
    max_requests_per_minute: int = Field(default=6000, ge=1, le=6000)
    max_tokens_per_minute: int | None = Field(default=3000000, ge=128, le=10000000)
    max_parallel_requests: int = Field(default=8, ge=1, le=16)
    max_prompt_tokens: int = Field(default=2000000, ge=128, le=2_147_483_647)
    max_completion_tokens: int = Field(default=1000000, ge=128, le=2_147_483_647)
    max_output_tokens_per_request: int = Field(default=16384, ge=128, le=16384)
    max_cost_usd: float | None = Field(default=None, gt=0, le=10000)
    # Operator-declared protocol capability, never inferred from the model
    # name: when true the gateway sends a task-adaptive reasoning_effort
    # (medium for translation work, low/none for mechanical repairs and
    # checks); when false the parameter is omitted entirely.
    supports_reasoning_effort: bool = False
    legacy_max_tokens: bool = False
    json_mode: bool = True
    synthetic_dns: bool = Field(False, strict=True)

    @field_validator("base_url", "model")
    @classmethod
    def strip_nonempty(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value cannot be blank")
        return value

    @model_validator(mode="after")
    def validate_limits(self):
        validate_timeout(self.base_url, self.timeout_seconds)
        if self.max_cost_usd is not None and (
            self.input_usd_per_million_tokens is None or self.output_usd_per_million_tokens is None
        ):
            raise ValueError("A cost budget requires both operator prices")
        return self
