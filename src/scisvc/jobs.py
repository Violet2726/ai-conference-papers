import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from scisvc.config import Settings
from scisvc.database import Database, now_iso
from scisvc.errors import ServiceError
from scisvc.models import ProviderInput, TranslationRequest
from scisvc.providers import public_usage

SAFE_ERRORS = {
    "INVALID_JOB_PATH": ("The job input path was invalid.", 500),
    "INVALID_PDF": ("The file is not a readable, unencrypted PDF.", 422),
    "PDF_PAGE_LIMIT_EXCEEDED": ("The PDF exceeds the configured page limit.", 413),
    "UPLOAD_QUOTA_EXCEEDED": ("The client or service upload-storage quota is full.", 429),
    "ARTIFACT_STORAGE_LIMIT": ("The service or client artifact-storage quota is full.", 507),
    "OUTPUT_TOO_LARGE": ("The requested PDF outputs exceed the configured output limit.", 413),
    "PAGE_RANGE_OUT_OF_BOUNDS": ("The requested page range is outside the document.", 422),
    "PROVIDER_AUTHENTICATION_FAILED": ("The provider rejected the API key.", 422),
    "PROVIDER_RATE_LIMITED": (
        "The provider rate limited this translation. No automatic retry was made.",
        429,
    ),
    "PROVIDER_TIMEOUT": ("The provider did not respond before the request timeout.", 504),
    "PROVIDER_UNREACHABLE": ("The provider could not be reached.", 502),
    "PROVIDER_REQUEST_REJECTED": ("The provider rejected a request or model parameter.", 422),
    "UNSUPPORTED_SCANNED_PDF": (
        "This scanned or image-only PDF is not supported by the current configuration.",
        422,
    ),
    "OUTPUT_MISSING": ("The translation engine did not produce every requested output.", 500),
    "OUTPUT_INVALID": ("The translation engine produced an invalid PDF file.", 500),
    "TASK_TIMEOUT": ("The task exceeded the configured maximum runtime and was stopped.", 504),
    "WORKER_RESTARTED": ("The service restarted before the task completed; submit it again.", 503),
    "WORKER_SHUTDOWN": ("The service stopped before the task completed; submit it again.", 503),
    "TRANSLATION_FAILED": ("The document could not be translated. The output was discarded.", 502),
    "TASK_CANCELLED": ("The task was cancelled by its owner.", 200),
    "ENGINE_WORKER_FAILED": (
        "The document worker exited unexpectedly. The output was discarded.",
        502,
    ),
}


def _canonical_hash(value: dict) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _idempotency_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _provider_host(provider: ProviderInput) -> str:
    return (urlsplit(provider.base_url).hostname or "").lower()


def _provider_public(provider: ProviderInput) -> dict[str, str]:
    return {"model": provider.model, "host": _provider_host(provider)}


def _usage_with_price(provider: ProviderInput, raw: dict) -> dict:
    prompt = raw.get("prompt_tokens")
    completion = raw.get("completion_tokens")
    usage = public_usage(
        provider,
        type(
            "U",
            (),
            {
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": (
                    prompt + completion if prompt is not None and completion is not None else None
                ),
            },
        )(),
    )
    return usage.model_dump(mode="json")


class TaskManager:
    def __init__(self, settings: Settings, database: Database):
        self.settings = settings
        self.database = database
        self.queue: asyncio.Queue[str] = asyncio.Queue(maxsize=settings.max_active_jobs)
        self.runtime: dict[str, ProviderInput] = {}
        self.processes: dict[str, asyncio.subprocess.Process] = {}
        self.runner: asyncio.Task | None = None
        self.cleanup_runner: asyncio.Task | None = None
        self.lock = asyncio.Lock()

    def _retained_artifact_bytes(self, client_id: str | None = None) -> int:
        total = 0
        for task in self.database.succeeded_jobs(client_id):
            task_dir = (self.settings.task_root / task["id"]).resolve()
            for relative in (task.get("artifacts") or {}).values():
                path = (task_dir / relative).resolve()
                try:
                    path.relative_to(task_dir)
                except ValueError:
                    continue
                if path.is_file():
                    total += path.stat().st_size
        return total

    def start(self) -> None:
        self.settings.task_root.mkdir(parents=True, exist_ok=True)
        self.settings.upload_root.mkdir(parents=True, exist_ok=True)
        for job_id in self.database.recover_interrupted():
            shutil.rmtree(self.settings.task_root / job_id, ignore_errors=True)
        for row in self.database.job_storage_rows():
            task_dir = self.settings.task_root / row["id"]
            if row["status"] in {"failed", "cancelled", "expired"}:
                shutil.rmtree(task_dir, ignore_errors=True)
            elif row["status"] == "succeeded":
                (task_dir / "source.pdf").unlink(missing_ok=True)
                shutil.rmtree(task_dir / "work", ignore_errors=True)
        known_uploads = self.database.upload_ids()
        for child in self.settings.upload_root.iterdir():
            if child.is_dir() and child.name not in known_uploads:
                shutil.rmtree(child, ignore_errors=True)
        for child in self.settings.task_root.iterdir():
            if child.is_dir() and child.name.startswith("staging-"):
                shutil.rmtree(child, ignore_errors=True)
        self.runner = asyncio.create_task(self._run_queue(), name="translation-queue")
        self.cleanup_runner = asyncio.create_task(self._run_cleanup(), name="translation-cleanup")

    @staticmethod
    def worker_environment() -> dict[str, str]:
        allowed = {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "LANG",
            "LC_ALL",
            "TZ",
        }
        env = {key: value for key, value in os.environ.items() if key in allowed}
        env["PYTHONUTF8"] = "1"
        return env

    async def stop(self) -> None:
        async with self.lock:
            active = self.database.queued_jobs()
            for task in active:
                self.database.set_terminal(
                    task["id"],
                    "failed",
                    "WORKER_SHUTDOWN",
                    SAFE_ERRORS["WORKER_SHUTDOWN"][0],
                )
            self.runtime.clear()
            processes = list(self.processes.values())
        for process in processes:
            await self._terminate(process)
        if self.runner:
            self.runner.cancel()
            try:
                await self.runner
            except asyncio.CancelledError:
                pass
        if self.cleanup_runner:
            self.cleanup_runner.cancel()
            try:
                await self.cleanup_runner
            except asyncio.CancelledError:
                pass
        for task in active:
            latest = self._get_job_any_owner(task["id"])
            task_dir = self.settings.task_root / task["id"]
            if latest and latest["status"] == "succeeded":
                (task_dir / "source.pdf").unlink(missing_ok=True)
                shutil.rmtree(task_dir / "work", ignore_errors=True)
            else:
                shutil.rmtree(task_dir, ignore_errors=True)

    def check_idempotent(
        self, client_id: str, request: TranslationRequest, source_identity: str
    ) -> dict | None:
        key_hash = _idempotency_hash(str(request.idempotency_key))
        base_url = request.provider.base_url.rstrip("/")
        fingerprint = {
            "source": source_identity,
            "base_url": base_url,
            "model": request.provider.model,
            "source_language": request.source_language,
            "target_language": request.target_language,
            "start_page": request.start_page,
            "end_page": request.end_page,
            "outputs": sorted(request.outputs),
            "engine": "babeldoc-0.8.1",
        }
        request_hash = _canonical_hash(fingerprint)
        existing = self.database.get_job_by_idempotency(client_id, key_hash)
        if existing:
            if existing["request_hash"] != request_hash:
                raise ServiceError(
                    "IDEMPOTENCY_KEY_REUSED",
                    "This idempotency key was already used for a different request.",
                    409,
                )
            return existing
        return None

    async def submit(
        self,
        client: dict[str, str],
        request: TranslationRequest,
        source_path: Path,
        source_sha256: str,
        source_info: dict[str, str | int | None],
        source_identity: str,
    ) -> dict:
        await self.cleanup_once()
        client_id = client["id"]
        key_hash = _idempotency_hash(str(request.idempotency_key))
        fingerprint = {
            "source": source_identity,
            "base_url": request.provider.base_url.rstrip("/"),
            "model": request.provider.model,
            "source_language": request.source_language,
            "target_language": request.target_language,
            "start_page": request.start_page,
            "end_page": request.end_page,
            "outputs": sorted(request.outputs),
            "engine": "babeldoc-0.8.1",
        }
        request_hash = _canonical_hash(fingerprint)
        async with self.lock:
            existing = self.database.get_job_by_idempotency(client_id, key_hash)
            if existing:
                if existing["request_hash"] != request_hash:
                    raise ServiceError(
                        "IDEMPOTENCY_KEY_REUSED",
                        "This idempotency key was already used for a different request.",
                        409,
                    )
                return existing
            if self.database.active_jobs_for_client(client_id) >= 1:
                raise ServiceError(
                    "CLIENT_JOB_LIMIT", "This client already has a queued or running PDF task.", 429
                )
            if self.database.active_jobs() >= self.settings.max_active_jobs:
                raise ServiceError("QUEUE_FULL", "The PDF translation queue is full.", 503)
            global_reserved = (
                self.database.active_jobs() + 1
            ) * self.settings.max_task_output_bytes
            if (
                self._retained_artifact_bytes() + global_reserved
                > self.settings.max_total_artifact_bytes
            ):
                raise ServiceError(
                    "ARTIFACT_STORAGE_LIMIT",
                    "Service artifact storage is full; delete old tasks or wait for expiry.",
                    507,
                )
            if (
                self._retained_artifact_bytes(client_id) + self.settings.max_task_output_bytes
                > self.settings.max_client_artifact_bytes
            ):
                raise ServiceError(
                    "ARTIFACT_STORAGE_LIMIT",
                    "Client artifact storage is full; delete old tasks or wait for expiry.",
                    507,
                )
            if self.queue.full():
                raise ServiceError("QUEUE_FULL", "The PDF translation queue is full.", 503)
            if not source_path.is_file():
                raise ServiceError(
                    "SOURCE_NOT_FOUND", "The selected PDF is no longer available.", 404
                )

            job_id = str(uuid4())
            task_dir = self.settings.task_root / job_id
            task_dir.mkdir(parents=True, exist_ok=False)
            try:
                shutil.copyfile(source_path, task_dir / "source.pdf")
                created = datetime.now(UTC)
                values = {
                    "id": job_id,
                    "client_id": client_id,
                    "idempotency_hash": key_hash,
                    "request_hash": request_hash,
                    "created_at": created.isoformat(timespec="seconds"),
                    "updated_at": created.isoformat(timespec="seconds"),
                    "expires_at": (
                        created + timedelta(hours=self.settings.artifact_retention_hours)
                    ).isoformat(timespec="seconds"),
                    "source_type": str(source_info["type"]),
                    "source_ref": str(
                        source_info.get("paper_id") or source_info.get("upload_id") or ""
                    ),
                    "source_sha256": source_sha256,
                    "source_info": source_info,
                    "provider_model": request.provider.model,
                    "provider_host": _provider_host(request.provider),
                    "target_language": request.target_language,
                    "start_page": request.start_page,
                    "end_page": request.end_page,
                    "outputs": sorted(request.outputs),
                }
                task = self.database.insert_job(values)
            except sqlite3.IntegrityError:
                shutil.rmtree(task_dir, ignore_errors=True)
                existing = self.database.get_job_by_idempotency(client_id, key_hash)
                if existing and existing["request_hash"] == request_hash:
                    return existing
                raise ServiceError(
                    "IDEMPOTENCY_KEY_REUSED",
                    "This idempotency key was already used for a different request.",
                    409,
                ) from None
            except BaseException:
                shutil.rmtree(task_dir, ignore_errors=True)
                raise
            self.runtime[job_id] = request.provider
            self.queue.put_nowait(job_id)
            return task

    async def get(self, client_id: str, job_id: str) -> dict | None:
        await self.cleanup_once()
        return self.database.get_job(client_id, job_id)

    async def cancel(self, client_id: str, job_id: str) -> dict:
        async with self.lock:
            task = self.database.get_job(client_id, job_id)
            if not task:
                raise ServiceError("TASK_NOT_FOUND", "The translation task does not exist.", 404)
            if task["status"] in {"succeeded", "failed", "cancelled", "expired"}:
                return task
            self.database.set_terminal(
                job_id, "cancelled", "TASK_CANCELLED", SAFE_ERRORS["TASK_CANCELLED"][0]
            )
            self.runtime.pop(job_id, None)
            process = self.processes.get(job_id)
        if process is not None:
            await self._terminate(process)
        shutil.rmtree(self.settings.task_root / job_id, ignore_errors=True)
        return self.database.get_job(client_id, job_id)

    async def delete(self, client_id: str, job_id: str) -> None:
        task = self.database.get_job(client_id, job_id)
        if not task:
            raise ServiceError("TASK_NOT_FOUND", "The translation task does not exist.", 404)
        if task["status"] in {"queued", "running"}:
            await self.cancel(client_id, job_id)
        self.runtime.pop(job_id, None)
        shutil.rmtree(self.settings.task_root / job_id, ignore_errors=True)
        self.database.delete_job(client_id, job_id)

    def artifact(self, client_id: str, job_id: str, kind: str) -> tuple[dict, Path]:
        task = self.database.get_job(client_id, job_id)
        if not task:
            raise ServiceError("TASK_NOT_FOUND", "The translation task does not exist.", 404)
        if task["status"] == "succeeded" and task["expires_at"] <= now_iso():
            self.database.expired_jobs(now_iso())
            shutil.rmtree(self.settings.task_root / job_id, ignore_errors=True)
            raise ServiceError("ARTIFACT_EXPIRED", "The translation artifact has expired.", 410)
        if task["status"] == "expired":
            raise ServiceError("ARTIFACT_EXPIRED", "The translation artifact has expired.", 410)
        if (
            task["status"] != "succeeded"
            or not task.get("artifacts")
            or kind not in task["artifacts"]
        ):
            raise ServiceError(
                "ARTIFACT_NOT_READY", "The requested PDF artifact is not available.", 409
            )
        task_dir = (self.settings.task_root / job_id).resolve()
        path = (task_dir / task["artifacts"][kind]).resolve()
        try:
            path.relative_to(task_dir)
        except ValueError:
            raise ServiceError(
                "ARTIFACT_NOT_FOUND", "The requested artifact is not available.", 404
            ) from None
        if not path.is_file():
            self.database.mark_artifact_missing(job_id)
            shutil.rmtree(task_dir, ignore_errors=True)
            raise ServiceError(
                "ARTIFACT_EXPIRED", "The stored artifact is no longer available.", 410
            )
        return task, path

    async def _run_queue(self) -> None:
        while True:
            job_id = await self.queue.get()
            provider = None
            try:
                task = self._get_job_any_owner(job_id)
                if not task or task["status"] != "queued":
                    self.runtime.pop(job_id, None)
                    continue
                provider = self.runtime.pop(job_id, None)
                if provider is None:
                    self.database.set_terminal(
                        job_id, "failed", "WORKER_RESTARTED", SAFE_ERRORS["WORKER_RESTARTED"][0]
                    )
                    shutil.rmtree(self.settings.task_root / job_id, ignore_errors=True)
                    continue
                self.database.set_running(job_id)
                try:
                    async with asyncio.timeout(self.settings.max_task_seconds):
                        result = await self._run_worker(job_id, provider)
                except TimeoutError:
                    self.database.set_terminal(
                        job_id, "failed", "TASK_TIMEOUT", SAFE_ERRORS["TASK_TIMEOUT"][0]
                    )
                    shutil.rmtree(self.settings.task_root / job_id, ignore_errors=True)
                    continue
                except asyncio.CancelledError:
                    raise
                except Exception:
                    self.database.set_terminal(
                        job_id,
                        "failed",
                        "ENGINE_WORKER_FAILED",
                        SAFE_ERRORS["ENGINE_WORKER_FAILED"][0],
                    )
                    shutil.rmtree(self.settings.task_root / job_id, ignore_errors=True)
                    continue
                latest = self._get_job_any_owner(job_id)
                if latest is None or latest["status"] != "running":
                    shutil.rmtree(self.settings.task_root / job_id, ignore_errors=True)
                    continue
                if result.get("type") == "failed":
                    code = result.get("code", "TRANSLATION_FAILED")
                    message, _ = SAFE_ERRORS.get(code, SAFE_ERRORS["TRANSLATION_FAILED"])
                    self.database.set_terminal(job_id, "failed", code, message)
                    shutil.rmtree(self.settings.task_root / job_id, ignore_errors=True)
                    continue
                usage = result["usage"]
                priced = _usage_with_price(provider, usage)
                expires = (
                    datetime.now(UTC) + timedelta(hours=self.settings.artifact_retention_hours)
                ).isoformat(timespec="seconds")
                self.database.set_succeeded(
                    job_id,
                    priced,
                    result.get("metrics", {}),
                    result["artifacts"],
                    int(result["source_pages"]),
                    expires,
                )
                source = self.settings.task_root / job_id / "source.pdf"
                source.unlink(missing_ok=True)
                shutil.rmtree(self.settings.task_root / job_id / "work", ignore_errors=True)
            finally:
                provider = None
                self.queue.task_done()

    async def _run_worker(self, job_id: str, provider: ProviderInput) -> dict:
        job_dir = (self.settings.task_root / job_id).resolve()
        payload = {
            "job_dir": str(job_dir),
            "source_path": str(job_dir / "source.pdf"),
            "output_dir": str(job_dir / "output"),
            "work_dir": str(job_dir / "work"),
            "max_pdf_bytes": self.settings.max_pdf_bytes,
            "max_pdf_pages": self.settings.max_pdf_pages,
            "max_output_bytes": self.settings.max_task_output_bytes,
            "source_language": "en",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": [],
            "provider": {
                "base_url": provider.base_url.rstrip("/"),
                "api_key": provider.api_key.get_secret_value(),
                "model": provider.model,
                "timeout_seconds": provider.timeout_seconds,
            },
        }
        # Look up the job without changing tenant scope for worker metadata.
        job = next((row for row in self.database.queued_jobs() if row["id"] == job_id), None)
        if job is None:
            job = self._get_job_any_owner(job_id)
        payload["start_page"] = job["start_page"]
        payload["end_page"] = job["end_page"]
        payload["outputs"] = job["outputs"]

        async with self.lock:
            current = self._get_job_any_owner(job_id)
            if current is None or current["status"] != "running":
                return {"type": "failed", "code": "TASK_CANCELLED"}
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "scisvc.worker",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=Path(__file__).resolve().parents[2],
                env=self.worker_environment(),
            )
            self.processes[job_id] = process
        assert process.stdin and process.stdout and process.stderr
        process.stdin.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
        await process.stdin.drain()
        process.stdin.close()
        payload["provider"]["api_key"] = ""
        del payload
        stderr_task = asyncio.create_task(self._drain(process.stderr))
        result: dict | None = None
        try:
            while line := await process.stdout.readline():
                if len(line) > 65536:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("type") == "preflight":
                    self.database.set_progress(
                        job_id, "Inspecting PDF", 1, int(event.get("source_pages", 0)) or None
                    )
                elif event.get("type") == "progress":
                    self.database.set_progress(
                        job_id,
                        str(event.get("stage") or "Processing"),
                        float(event.get("percent", 0)),
                    )
                elif event.get("type") in {"complete", "failed"}:
                    result = event
                    break
            await process.wait()
        finally:
            if process.returncode is None:
                await self._terminate(process)
            self.processes.pop(job_id, None)
            stderr_task.cancel()
            try:
                await stderr_task
            except asyncio.CancelledError:
                pass
        if process.returncode != 0 and not result:
            return {"type": "failed", "code": "ENGINE_WORKER_FAILED"}
        if result is None:
            return {"type": "failed", "code": "ENGINE_WORKER_FAILED"}
        if result.get("type") == "complete":
            total_output_bytes = 0
            for relative in result.get("artifacts", {}).values():
                path = (job_dir / relative).resolve()
                try:
                    path.relative_to(job_dir)
                except ValueError:
                    return {"type": "failed", "code": "OUTPUT_INVALID"}
                if not path.is_file() or path.suffix.lower() != ".pdf" or path.stat().st_size < 8:
                    return {"type": "failed", "code": "OUTPUT_INVALID"}
                total_output_bytes += path.stat().st_size
            if total_output_bytes > self.settings.max_task_output_bytes:
                return {"type": "failed", "code": "OUTPUT_TOO_LARGE"}
        return result

    def _get_job_any_owner(self, job_id: str) -> dict | None:
        for row in self.database.queued_jobs():
            if row["id"] == job_id:
                return row
        # Also returns a task that has just transitioned to a terminal state.
        with self.database.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            return None
        raw = dict(row)
        for key in (
            "outputs_json",
            "source_info_json",
            "usage_json",
            "metrics_json",
            "artifacts_json",
        ):
            value = raw.pop(key, None)
            raw[key.removesuffix("_json")] = json.loads(value) if value else None
        return raw

    async def _drain(self, stream: asyncio.StreamReader) -> None:
        while await stream.read(65536):
            pass

    async def _terminate(self, process: asyncio.subprocess.Process) -> None:
        if process.returncode is not None:
            return
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=3)
        except TimeoutError:
            process.kill()
            await process.wait()

    async def _run_cleanup(self) -> None:
        while True:
            await asyncio.sleep(60)
            await self.cleanup_once()

    async def cleanup_once(self) -> None:
        self.settings.task_root.mkdir(parents=True, exist_ok=True)
        self.settings.upload_root.mkdir(parents=True, exist_ok=True)
        now = datetime.now(UTC)
        for upload in self.database.expired_uploads(now.isoformat(timespec="seconds")):
            (self.settings.upload_root / upload["id"] / "source.pdf").unlink(missing_ok=True)
            shutil.rmtree(self.settings.upload_root / upload["id"], ignore_errors=True)
            self.database.delete_upload(upload["client_id"], upload["id"])
        for job_id in self.database.expired_jobs(now.isoformat(timespec="seconds")):
            shutil.rmtree(self.settings.task_root / job_id, ignore_errors=True)
        for task in self.database.succeeded_jobs():
            task_dir = (self.settings.task_root / task["id"]).resolve()
            for relative in (task.get("artifacts") or {}).values():
                path = (task_dir / relative).resolve()
                try:
                    path.relative_to(task_dir)
                except ValueError:
                    self.database.mark_artifact_missing(task["id"])
                    shutil.rmtree(task_dir, ignore_errors=True)
                    break
                if not path.is_file():
                    self.database.mark_artifact_missing(task["id"])
                    shutil.rmtree(task_dir, ignore_errors=True)
                    break
        job_rows = self.database.job_storage_rows()
        known_jobs = {row["id"] for row in job_rows}
        for row in job_rows:
            if row["status"] in {"failed", "cancelled", "expired"}:
                shutil.rmtree(self.settings.task_root / row["id"], ignore_errors=True)
        for child in self.settings.task_root.iterdir():
            if child.is_dir() and (
                child.name.startswith("staging-") or child.name not in known_jobs
            ):
                shutil.rmtree(child, ignore_errors=True)
        self.database.delete_old_job_rows((now - timedelta(days=30)).isoformat(timespec="seconds"))
