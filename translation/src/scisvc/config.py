"""Operator policy. Nothing sent in a translation can change an endpoint or enable a feature."""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MiB = 1024**2
GiB = 1024**3
DEFAULT_ORIGINS = "http://127.0.0.1:8765"
PROVIDER_ID = r"^[a-z][a-z0-9_-]{0,47}$"


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def validate_timeout(base_url: str, seconds: int) -> None:
    # A long, nonstreaming prompt can take several minutes on a local CPU.
    # Remote providers retain their bounded wait for an upstream response.
    if seconds > 300 and not _loopback(urlsplit(base_url).hostname or ""):
        raise ValueError("Only loopback model servers can exceed 300 seconds per request")


def origin(url: str, *, base: bool = False) -> str:
    parts = urlsplit(url)
    host = parts.hostname
    if (
        not host
        or not re.fullmatch(r"[A-Za-z0-9.:-]+", host)
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or "\\" in url
        or "@" in url
        or any(c.isspace() for c in url)
        or (not base and parts.path)
        or (base and (".." in parts.path or not re.fullmatch(r"[A-Za-z0-9_.~/-]*", parts.path)))
    ):
        raise ValueError("Expected a plain origin or registered API base")
    loopback = _loopback(host)
    if parts.scheme != "https" and not (loopback and parts.scheme == "http"):
        raise ValueError("HTTP is limited to explicit loopback endpoints")
    if parts.port == 0 or (base and not loopback and parts.port not in (None, 443)):
        raise ValueError("Unsupported endpoint port")
    return f"{parts.scheme}://{parts.netloc}"


def supports_synthetic_dns(url: str) -> bool:
    parts = urlsplit(url)
    name = parts.hostname or ""
    if parts.scheme != "https" or "." not in name or name.endswith(".localhost"):
        return False
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return True
    return False


class ProviderProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: str = Field(pattern=PROVIDER_ID)
    label: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=8, max_length=512)
    models: list[str] = Field(min_length=1, max_length=32)
    requires_key: bool = False
    supports_reasoning_effort: bool = False
    legacy_max_tokens: bool = False
    json_mode: bool = True
    synthetic_dns: bool = Field(False, strict=True)
    input_usd_per_million_tokens: float | None = Field(None, ge=0, le=100000)
    output_usd_per_million_tokens: float | None = Field(None, ge=0, le=100000)
    timeout_seconds: int = Field(90, ge=5, le=7200)
    max_requests_per_minute: int = Field(120, ge=1, le=6000)
    max_tokens_per_minute: int = Field(500000, ge=128, le=10000000)
    max_parallel_requests: int = Field(2, ge=1, le=8)
    max_output_tokens_per_request: int = Field(8192, ge=128, le=16384)

    @model_validator(mode="after")
    def registered(self):
        origin(self.base_url, base=True)
        validate_timeout(self.base_url, self.timeout_seconds)
        if self.synthetic_dns and not supports_synthetic_dns(self.base_url):
            raise ValueError("Synthetic DNS requires an explicitly registered HTTPS hostname")
        self.base_url = self.base_url.rstrip("/")
        if (
            self.base_url.endswith("/chat/completions")
            or len(set(self.models)) != len(self.models)
            or any(
                not name.strip()
                or name != name.strip()
                or len(name) > 200
                or not name.isprintable()
                for name in self.models
            )
        ):
            raise ValueError("Invalid model or API base")
        if (self.input_usd_per_million_tokens is None) != (
            self.output_usd_per_million_tokens is None
        ):
            raise ValueError("Provide both prices or neither")
        return self

    def public(self) -> dict:
        return dict(
            id=self.id,
            label=self.label,
            origin=origin(self.base_url, base=True),
            models=self.models,
            requires_key=self.requires_key,
            input_usd_per_million_tokens=self.input_usd_per_million_tokens,
            output_usd_per_million_tokens=self.output_usd_per_million_tokens,
        )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", case_sensitive=False, allow_inf_nan=False
    )
    data_dir: Path = Path("var")
    cors_origins: str = DEFAULT_ORIGINS
    providers: list[ProviderProfile] = Field(default_factory=list, max_length=16)
    pdf_enabled: bool = False
    assets_dir: Path | None = None
    bwrap_path: Path | None = None
    catalog_dir: Path | None = None
    snapshot: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    paper_pdf_host_allowlist: str = ""
    max_pdf_bytes: int = Field(50 * MiB, ge=1024, le=200 * MiB)
    max_pdf_pages: int = Field(120, ge=1, le=2_147_483_647)
    max_pending_uploads_per_client: int = Field(3, ge=1, le=20)
    max_pending_upload_bytes_per_client: int = Field(150 * MiB, ge=1024, le=2 * GiB)
    max_pending_upload_bytes_total: int = Field(GiB, ge=1024, le=20 * GiB)
    max_total_storage_bytes: int = Field(20 * GiB, ge=MiB, le=200 * GiB)
    max_task_output_bytes: int = Field(200 * MiB, ge=1024, le=2 * GiB)
    max_task_workspace_bytes: int = Field(2 * GiB, ge=MiB, le=4 * GiB)
    max_worker_memory_bytes: int = Field(4 * GiB, ge=512 * MiB, le=8 * GiB)
    max_client_artifact_bytes: int = Field(GiB, ge=1024, le=20 * GiB)
    max_total_artifact_bytes: int = Field(10 * GiB, ge=1024, le=100 * GiB)
    max_task_seconds: int = Field(1800, ge=5, le=7200)
    max_model_requests: int = Field(1000, ge=1, le=2_147_483_647)
    max_input_tokens: int = Field(2_000_000, ge=128, le=2_147_483_647)
    max_output_tokens: int = Field(1_000_000, ge=128, le=2_147_483_647)
    max_cost_usd: float | None = Field(None, gt=0, le=10000)
    retention_hours: int = Field(24, ge=1, le=168)
    receipt_hours: int = Field(48, ge=48, le=720)
    max_active_jobs: int = Field(4, ge=1, le=32)
    max_text_requests_per_minute: int = Field(20, ge=1, le=300)

    @field_validator("cors_origins")
    @classmethod
    def validate_origins(cls, value: str) -> str:
        for item in value.split(","):
            if item.strip():
                origin(item.strip())
        return value

    @model_validator(mode="after")
    def check_policy(self):
        if len({p.id for p in self.providers}) != len(self.providers):
            raise ValueError("Duplicate provider ID")
        if (self.catalog_dir is None) != (self.snapshot is None):
            raise ValueError("Set CATALOG_DIR and SNAPSHOT together")
        if self.max_task_output_bytes > min(
            self.max_client_artifact_bytes, self.max_total_artifact_bytes
        ):
            raise ValueError("Per-task output exceeds artifact quota")
        if any(not re.fullmatch("[a-z0-9.-]+", host) for host in self.paper_pdf_hosts):
            raise ValueError("Only explicit paper hosts are allowed")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def paper_pdf_hosts(self) -> list[str]:
        return [h.strip().lower() for h in self.paper_pdf_host_allowlist.split(",") if h.strip()]

    @property
    def database_path(self) -> Path:
        return self.data_dir / "service.sqlite3"

    @property
    def task_root(self) -> Path:
        return self.data_dir / "tasks"

    @property
    def upload_root(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def intake_root(self) -> Path:
        return self.data_dir / "intake"

    def limits(self) -> dict:
        return dict(
            requests=self.max_model_requests,
            input_tokens=self.max_input_tokens,
            output_tokens=self.max_output_tokens,
            seconds=self.max_task_seconds,
            max_cost_usd=self.max_cost_usd,
            max_pdf_bytes=self.max_pdf_bytes,
            max_pdf_pages=self.max_pdf_pages,
            preview_pages=self.max_pdf_pages,
            max_active_jobs=self.max_active_jobs,
        )
