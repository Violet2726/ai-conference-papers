from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    data_dir: Path = Path("var")
    source_code_url: str | None = None
    deployment_mode: Literal["self_hosted", "hosted"] = "self_hosted"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    allow_private_provider_urls: bool = True
    provider_host_allowlist: str = ""
    paper_pdf_host_allowlist: str = (
        "proceedings.neurips.cc,openreview.net,openaccess.thecvf.com,"
        "aclanthology.org,proceedings.mlr.press,raw.githubusercontent.com,"
        "arxiv.org,ojs.aaai.org,dl.acm.org"
    )
    paper_snapshot_ref: str | None = "a54803bba32eff0c5230cb953b3340271b71ea9a"
    max_pdf_bytes: int = Field(default=50 * 1024 * 1024, ge=1024, le=200 * 1024 * 1024)
    max_pdf_pages: int = Field(default=120, ge=1, le=500)
    max_pending_uploads_per_client: int = Field(default=3, ge=1, le=20)
    max_pending_upload_bytes_per_client: int = Field(
        default=150 * 1024 * 1024, ge=1024, le=2 * 1024 * 1024 * 1024
    )
    max_pending_upload_bytes_total: int = Field(
        default=1024 * 1024 * 1024, ge=1024, le=20 * 1024 * 1024 * 1024
    )
    max_task_output_bytes: int = Field(
        default=200 * 1024 * 1024, ge=1024, le=2 * 1024 * 1024 * 1024
    )
    max_client_artifact_bytes: int = Field(
        default=1024 * 1024 * 1024, ge=1024, le=20 * 1024 * 1024 * 1024
    )
    max_total_artifact_bytes: int = Field(
        default=10 * 1024 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024 * 1024
    )
    max_task_seconds: int = Field(default=1800, ge=30, le=7200)
    artifact_retention_hours: int = Field(default=24, ge=1, le=168)
    upload_retention_hours: int = Field(default=24, ge=1, le=168)
    max_active_jobs: int = Field(default=4, ge=1, le=32)
    max_text_requests_per_minute: int = Field(default=20, ge=1, le=300)

    @model_validator(mode="after")
    def validate_hosted_cors(self):
        if self.deployment_mode == "hosted" and "*" in self.cors_origin_list:
            raise ValueError("Hosted mode requires explicit CORS origins.")
        if self.deployment_mode == "hosted" and not self.source_code_url:
            raise ValueError("Hosted mode must expose the corresponding source-code URL.")
        if self.max_task_output_bytes > min(
            self.max_client_artifact_bytes, self.max_total_artifact_bytes
        ):
            raise ValueError("Per-task output limit cannot exceed artifact storage quotas.")
        return self

    @field_validator("source_code_url", mode="before")
    @classmethod
    def validate_source_url(cls, value: object) -> str | None:
        if value in (None, ""):
            return None
        url = str(value).strip()
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "SOURCE_CODE_URL must be HTTPS without credentials, query, or fragment"
            )
        return url

    @field_validator("paper_snapshot_ref", mode="before")
    @classmethod
    def validate_snapshot_ref(cls, value: object) -> str | None:
        if value in (None, ""):
            return None
        ref = str(value).strip()
        if len(ref) != 40 or any(c not in "0123456789abcdefABCDEF" for c in ref):
            raise ValueError("PAPER_SNAPSHOT_REF must be an immutable 40-character Git commit SHA")
        return ref.lower()

    @staticmethod
    def _csv(value: str) -> list[str]:
        return [part.strip().lower().rstrip(".") for part in value.split(",") if part.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [part.strip() for part in self.cors_origins.split(",") if part.strip()]

    @property
    def provider_hosts(self) -> list[str]:
        return self._csv(self.provider_host_allowlist)

    @property
    def paper_pdf_hosts(self) -> list[str]:
        return self._csv(self.paper_pdf_host_allowlist)

    @property
    def database_path(self) -> Path:
        return self.data_dir / "services.sqlite3"

    @property
    def task_root(self) -> Path:
        return self.data_dir / "tasks"

    @property
    def upload_root(self) -> Path:
        return self.data_dir / "uploads"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
