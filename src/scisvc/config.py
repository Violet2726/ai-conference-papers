import json
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DATA_VERSION = json.loads(Path(__file__).with_name("data-version.json").read_text(encoding="utf-8"))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    data_dir: Path = Path("var")
    cors_origins: str = (
        "http://localhost:3000,http://127.0.0.1:3000,"
        "https://ai-conference-papers-web.vercel.app,"
        "https://ai-conference-papers-web-git-d-8dd966-violets-projects-1e3f4f5c.vercel.app"
    )
    allow_private_provider_urls: bool = True
    paper_pdf_host_allowlist: str = (
        "proceedings.neurips.cc,openreview.net,openaccess.thecvf.com,"
        "aclanthology.org,proceedings.mlr.press,raw.githubusercontent.com,"
        "arxiv.org,ojs.aaai.org,dl.acm.org"
    )
    paper_snapshot_ref: str = DATA_VERSION["revision"]
    paper_manifest_sha256: str = DATA_VERSION["manifest_sha256"]
    max_pdf_bytes: int = Field(default=50 * 1024 * 1024, ge=1024, le=200 * 1024 * 1024)
    max_pdf_pages: int = Field(default=120, ge=1, le=500)
    max_pending_uploads_per_client: int = Field(default=3, ge=1, le=20)
    max_pending_upload_bytes_per_client: int = Field(
        default=150 * 1024 * 1024, ge=1024, le=2 * 1024 * 1024 * 1024
    )
    max_pending_upload_bytes_total: int = Field(
        default=1024 * 1024 * 1024, ge=1024, le=20 * 1024 * 1024 * 1024
    )
    max_total_storage_bytes: int = Field(
        default=20 * 1024 * 1024 * 1024,
        ge=2 * 1024 * 1024 * 1024,
        le=200 * 1024 * 1024 * 1024,
    )
    max_task_output_bytes: int = Field(
        default=200 * 1024 * 1024, ge=1024, le=2 * 1024 * 1024 * 1024
    )
    max_task_workspace_bytes: int = Field(
        default=2 * 1024 * 1024 * 1024, ge=1024 * 1024, le=4 * 1024 * 1024 * 1024
    )
    max_worker_memory_bytes: int = Field(
        default=4 * 1024 * 1024 * 1024, ge=512 * 1024 * 1024, le=8 * 1024 * 1024 * 1024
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
    def validate_cors(self):
        if "*" in self.cors_origin_list:
            raise ValueError("CORS origins must be explicit.")
        if self.max_task_output_bytes > min(
            self.max_client_artifact_bytes, self.max_total_artifact_bytes
        ):
            raise ValueError("Per-task output limit cannot exceed artifact storage quotas.")
        return self

    @model_validator(mode="after")
    def validate_snapshot_override_pair(self):
        has_revision = "paper_snapshot_ref" in self.model_fields_set
        has_digest = "paper_manifest_sha256" in self.model_fields_set
        if has_revision != has_digest:
            raise ValueError("PAPER_SNAPSHOT_REF and PAPER_MANIFEST_SHA256 must be set together")
        return self

    @field_validator("paper_snapshot_ref", mode="before")
    @classmethod
    def validate_snapshot_ref(cls, value: object) -> str:
        ref = str(value).strip()
        if len(ref) != 40 or any(c not in "0123456789abcdefABCDEF" for c in ref):
            raise ValueError("PAPER_SNAPSHOT_REF must be an immutable 40-character Git commit SHA")
        return ref.lower()

    @field_validator("paper_manifest_sha256", mode="before")
    @classmethod
    def validate_manifest_hash(cls, value: object) -> str:
        digest = str(value).strip().lower()
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError("PAPER_MANIFEST_SHA256 must be a 64-character SHA-256 digest")
        return digest

    @staticmethod
    def _csv(value: str) -> list[str]:
        return [part.strip().lower().rstrip(".") for part in value.split(",") if part.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [part.strip() for part in self.cors_origins.split(",") if part.strip()]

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

    @property
    def intake_root(self) -> Path:
        return self.data_dir / "intake"

    @property
    def translation_cache_root(self) -> Path:
        return self.data_dir / "translation-cache"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
