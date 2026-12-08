import asyncio
import hashlib
import json
import stat
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import psutil
import pydantic
import pymupdf
import pytest
from fastapi.testclient import TestClient

from scisvc.app import create_app
from scisvc.config import Settings
from scisvc.database import Database
from scisvc.errors import ServiceError
from scisvc.jobs import TaskManager
from scisvc.models import ProviderInput
from scisvc.providers import (
    CompletionUsage,
    RequestBudget,
    _json_object,
    check_provider,
    protect,
    restore,
    source_was_echoed,
)
from scisvc.security import validate_download_url, validate_provider_url

TOKEN_ONE = "client-token-one-not-a-provider-key"
TOKEN_TWO = "client-token-two-not-a-provider-key"


def _pdf_bytes() -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "A real PDF file for upload-contract verification.")
    data = document.tobytes()
    document.close()
    return data


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "private")


@pytest.fixture
def clients(settings):
    database = Database(settings.database_path)
    database.initialize()
    database.create_client(
        "researcher-one", "Researcher One", hashlib.sha256(TOKEN_ONE.encode()).hexdigest()
    )
    database.create_client(
        "researcher-two", "Researcher Two", hashlib.sha256(TOKEN_TWO.encode()).hexdigest()
    )
    return database


def test_formula_number_identifier_and_citation_markers_restore_exactly():
    source = "GPT-4 improves $x_1$ by 95% at 1e-5 and 3 ms, 1.25 J [12, 14]."
    protected, markers = protect(source, "a1b2c3")
    assert markers
    assert "$x_1$" not in protected
    assert "95%" not in protected
    assert "[12, 14]" not in protected
    assert "3 ms" not in protected
    assert "1.25 J" not in protected
    assert restore(protected, markers) == source


def test_marker_mismatch_is_reported_as_a_quality_error():
    protected, markers = protect("Loss fell to 0.05.", "a1b2c3")
    with pytest.raises(ServiceError) as error:
        restore(protected.replace(next(iter(markers)), ""), markers)
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"


def test_provider_secret_is_write_only_and_hidden_from_repr():
    secret = "provider-secret-do-not-print"
    provider = ProviderInput(
        base_url="https://api.example.test/v1",
        api_key=secret,
        model="translator-model",
    )
    assert secret not in repr(provider)
    assert provider.api_key.get_secret_value() == secret
    assert provider.model_dump(mode="json")["api_key"] == "**********"


@pytest.mark.asyncio
async def test_private_model_urls_can_be_disabled(settings):
    url = await validate_provider_url("http://127.0.0.1:11434/v1", settings)
    assert url == "http://127.0.0.1:11434/v1"
    restricted = settings.model_copy(update={"allow_private_provider_urls": False})
    with pytest.raises(ServiceError) as error:
        await validate_provider_url("https://127.0.0.1/v1", restricted)
    assert error.value.code == "PROVIDER_URL_NOT_ALLOWED"


def test_openreview_query_urls_are_allowed_but_nonstandard_ports_are_not():
    url = "https://openreview.net/pdf?id=paper-id&download=1"
    assert validate_download_url(url, ["openreview.net"]) == url
    with pytest.raises(ServiceError) as error:
        validate_download_url("https://openreview.net:8443/pdf?id=paper-id", ["openreview.net"])
    assert error.value.code == "PAPER_SOURCE_UNAVAILABLE"
    with pytest.raises(ServiceError):
        validate_download_url(
            "https://openreview.net.attacker.test/pdf?id=paper-id", ["openreview.net"]
        )
    with pytest.raises(ServiceError):
        validate_download_url("https://cdn.openreview.net/pdf?id=paper-id", ["openreview.net"])


def test_provider_request_budgets_record_unknown_and_partial_usage():
    provider = ProviderInput(
        base_url="http://127.0.0.1:11434/v1",
        api_key="local-model",
        model="lab-model",
        max_model_requests=2,
        max_prompt_tokens=4000,
        max_completion_tokens=512,
        max_output_tokens_per_request=128,
    )
    budget = RequestBudget(provider)
    first = budget.begin([{"role": "user", "content": "Translate this sentence."}])
    budget.complete(first, CompletionUsage(11, 7))
    second = budget.begin([{"role": "user", "content": "A request that may time out."}])
    budget.unresolved(second)
    usage = budget.usage()
    assert usage.status == "partial"
    assert usage.model_requests == 2
    assert usage.unreported_requests == 1
    assert usage.prompt_tokens == 11
    assert usage.completion_tokens == 7
    with pytest.raises(ServiceError) as error:
        budget.begin([{"role": "user", "content": "This must not be sent."}])
    assert error.value.code == "MODEL_BUDGET_EXCEEDED"


def test_title_abstract_parser_rejects_json_embedded_in_extra_text():
    with pytest.raises(ServiceError) as error:
        _json_object('Result: {"title":"译文","abstract":"译文"}')
    assert error.value.code == "MODEL_OUTPUT_INVALID"


def test_source_echo_detector_rejects_chinese_prefix_plus_unchanged_academic_text():
    source = (
        "We study uncertainty in image classification and compare a calibrated neural network "
        "with a standard Bayesian model across multiple datasets."
    )
    assert source_was_echoed(source, "简体中文译文：" + source)
    assert not source_was_echoed(
        source, "我们研究图像分类中的不确定性，并比较多个数据集上的校准神经网络。"
    )


def test_capabilities_are_public_and_auth_is_required_for_private_operations(settings, clients):
    app = create_app(settings)
    schema = app.openapi()
    assert (
        schema["paths"]["/v1/uploads"]["post"]["responses"]["422"]["content"]["application/json"][
            "schema"
        ]["$ref"]
        == "#/components/schemas/ErrorBody"
    )
    with TestClient(app) as http:
        capabilities = http.get("/v1/capabilities")
        assert capabilities.status_code == 200
        assert capabilities.json()["translations"]["full_pdf"] is True
        assert http.get("/v1/translations/00000000-0000-0000-0000-000000000000").status_code == 401
        assert (
            http.get(
                "/v1/translations/00000000-0000-0000-0000-000000000000",
                headers={"Authorization": f"Bearer {TOKEN_TWO}"},
            ).status_code
            == 404
        )


def test_invalid_model_configuration_does_not_echo_the_api_key(settings, clients):
    app = create_app(settings)
    secret = "TOP-SECRET-INPUT-MUST-NOT-APPEAR"
    with TestClient(app) as http:
        response = http.post(
            "/v1/providers/check",
            headers={"Authorization": f"Bearer {TOKEN_ONE}"},
            json={"provider": {"api_key": secret}},
        )
    assert response.status_code == 422
    assert secret not in response.text
    assert response.json()["error"]["code"] == "INVALID_REQUEST"


def test_upload_stream_checks_pdf_header_and_owner_scope(settings, clients):
    settings.max_pending_uploads_per_client = 1
    app = create_app(settings)
    headers = {
        "Authorization": f"Bearer {TOKEN_ONE}",
        "Content-Type": "application/pdf",
        "X-Filename": "../../private-paper.pdf",
    }
    with TestClient(app) as http:
        bad = http.post("/v1/uploads", headers=headers, content=b"not a PDF file")
        assert bad.status_code == 422
        response = http.post("/v1/uploads", headers=headers, content=_pdf_bytes())
        assert response.status_code == 200
        assert response.json()["file_name"] == "private-paper.pdf"
        upload_id = response.json()["upload_id"]
        record = clients.get_upload("researcher-one", upload_id)
        assert record is not None
        assert record["file_name"] == "private-paper.pdf"
        assert clients.get_upload("researcher-two", upload_id) is None
        over_quota = http.post("/v1/uploads", headers=headers, content=_pdf_bytes())
        assert over_quota.status_code == 429
        deleted = http.delete(
            f"/v1/uploads/{upload_id}", headers={"Authorization": f"Bearer {TOKEN_ONE}"}
        )
        assert deleted.status_code == 204
        assert clients.get_upload("researcher-one", upload_id) is None


def test_sqlite_job_lifecycle_is_owner_scoped_and_persists_no_provider_key(settings, clients):
    now = datetime.now(UTC)
    job_id = "2a59f23b-e8e6-4dcc-bb90-b39f2a4e937e"
    row = clients.insert_job(
        {
            "id": job_id,
            "client_id": "researcher-one",
            "idempotency_hash": "idempotency-hash",
            "request_hash": "request-hash",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_type": "upload",
            "source_ref": "private-upload-id",
            "source_sha256": "a" * 64,
            "source_pages": None,
            "source_info": {"type": "upload", "label": "Uploaded PDF"},
            "provider_model": "model-id",
            "provider_host": "api.example.test",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": ["bilingual", "monolingual"],
        }
    )
    assert row["status"] == "queued"
    assert clients.get_job("researcher-two", job_id) is None
    clients.set_running(job_id)
    clients.set_progress(job_id, "Translate paragraphs", 47, 8)
    clients.set_succeeded(
        job_id,
        {"prompt_tokens": 80, "completion_tokens": 40, "total_tokens": 120},
        {"processing_seconds": 5.2, "peak_memory_bytes": 1000000},
        {"bilingual": "output/paper.dual.pdf"},
        8,
        (now + timedelta(hours=24)).isoformat(),
    )
    finished = clients.get_job("researcher-one", job_id)
    assert finished["status"] == "succeeded"
    assert finished["progress_percent"] == 100
    assert finished["source_pages"] == 8
    assert finished["metrics"]["peak_memory_bytes"] == 1000000
    raw_database = clients.path.read_bytes()
    assert b"provider-secret" not in raw_database


def test_worker_environment_does_not_inherit_provider_or_cloud_secrets(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-reach-the-document-worker")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "must-not-reach-the-document-worker")
    environment = TaskManager.worker_environment()
    assert "OPENAI_API_KEY" not in environment
    assert "AWS_SECRET_ACCESS_KEY" not in environment
    assert environment["PYTHONUTF8"] == "1"


def test_queued_task_can_be_cancelled_and_its_private_files_removed(settings, clients):
    now = datetime.now(UTC)
    job_id = "3b1744a2-3215-4a97-8a8f-9533da91ef54"
    clients.insert_job(
        {
            "id": job_id,
            "client_id": "researcher-one",
            "idempotency_hash": "cancel-idempotency",
            "request_hash": "cancel-request",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_type": "upload",
            "source_ref": "upload-private",
            "source_sha256": "b" * 64,
            "source_info": {"type": "upload", "label": "Uploaded PDF"},
            "provider_model": "model-id",
            "provider_host": "api.example.test",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": ["bilingual"],
        }
    )
    task_dir = settings.task_root / job_id
    task_dir.mkdir(parents=True)
    (task_dir / "source.pdf").write_bytes(b"private source")
    manager = TaskManager(settings, clients)
    manager.pending.append(job_id)
    cancelled = asyncio.run(manager.cancel("researcher-one", job_id))
    assert cancelled["status"] == "cancelled"
    assert job_id not in manager.pending
    assert not task_dir.exists()


@pytest.mark.asyncio
async def test_cancel_terminates_the_worker_process_tree(settings, clients):
    now = datetime.now(UTC)
    job_id = "7f899d2b-c90c-48a9-885b-93b2a0f64078"
    clients.insert_job(
        {
            "id": job_id,
            "client_id": "researcher-one",
            "idempotency_hash": "process-tree-idempotency",
            "request_hash": "process-tree-request",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_type": "upload",
            "source_ref": "process-tree-upload",
            "source_sha256": "c" * 64,
            "source_info": {"type": "upload", "label": "Process tree"},
            "provider_model": "model-id",
            "provider_host": "127.0.0.1",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": ["bilingual"],
        }
    )
    clients.set_running(job_id)
    child_script = "import time; time.sleep(60)"
    launch_script = (
        "import subprocess,sys,time; "
        f"child=subprocess.Popen([sys.executable,'-c',{child_script!r}]); "
        "print(child.pid, flush=True); time.sleep(60)"
    )
    process_options = (
        {"start_new_session": True}
        if sys.platform != "win32"
        else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        launch_script,
        stdout=asyncio.subprocess.PIPE,
        **process_options,
    )
    assert process.stdout
    child_pid = int(await process.stdout.readline())
    manager = TaskManager(settings, clients)
    manager.processes[job_id] = process
    cancelled = await manager.cancel("researcher-one", job_id)
    assert cancelled["status"] == "cancelled"
    assert process.returncode is not None
    for _ in range(30):
        if not psutil.pid_exists(child_pid):
            break
        try:
            if psutil.Process(child_pid).status() == psutil.STATUS_ZOMBIE:
                break
        except psutil.NoSuchProcess:
            break
        await asyncio.sleep(0.1)
    assert (
        not psutil.pid_exists(child_pid)
        or psutil.Process(child_pid).status() == psutil.STATUS_ZOMBIE
    )


def test_startup_marks_interrupted_tasks_failed(settings, clients):
    now = datetime.now(UTC)
    job_id = "db418c26-4473-47de-ae68-21eb8a8cba88"
    clients.insert_job(
        {
            "id": job_id,
            "client_id": "researcher-one",
            "idempotency_hash": "restart-idempotency",
            "request_hash": "restart-request",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_type": "upload",
            "source_ref": "restart-upload",
            "source_sha256": "d" * 64,
            "source_info": {"type": "upload", "label": "Interrupted task"},
            "provider_model": "model-id",
            "provider_host": "127.0.0.1",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": ["bilingual"],
        }
    )
    clients.set_running(job_id)
    task_dir = settings.task_root / job_id
    task_dir.mkdir(parents=True)
    (task_dir / "source.pdf").write_bytes(b"interrupted source")
    manager = TaskManager(settings, clients)

    async def startup_and_shutdown():
        await manager.start()
        deadline = time.monotonic() + 60
        while not manager.ready and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        assert manager.ready
        await manager.stop()

    asyncio.run(startup_and_shutdown())
    task = clients.get_job("researcher-one", job_id)
    assert task["status"] == "failed"
    assert task["error_code"] == "WORKER_RESTARTED"
    assert not task_dir.exists()
    if sys.platform != "win32":
        assert stat.S_IMODE(settings.data_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(settings.task_root.stat().st_mode) == 0o700
        assert stat.S_IMODE(settings.upload_root.stat().st_mode) == 0o700


@pytest.mark.asyncio
async def test_only_one_service_process_can_own_a_data_directory(settings, clients):
    first = TaskManager(settings, clients)
    second = TaskManager(settings, clients)
    await first.start()
    try:
        with pytest.raises(RuntimeError, match="already owns this data directory"):
            await second.start()
    finally:
        await first.stop()


def test_cors_requires_explicit_origins(tmp_path):
    with pytest.raises(pydantic.ValidationError):
        Settings(data_dir=tmp_path / "shared", cors_origins="*")


def test_openai_compatible_provider_wire_contract_over_real_http():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["content-length"])
            request = json.loads(self.rfile.read(length))
            seen.append((self.path, self.headers.get("authorization"), request))
            response = {
                "id": "chatcmpl-contract-test",
                "object": "chat.completion",
                "created": 1,
                "model": request["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "translation": "该结果没有证明因果关系，证据仍存在不确定性。 "
                                    "SERVICE-CHECK-UNCERTAINTY"
                                },
                                ensure_ascii=False,
                            ),
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 11, "completion_tokens": 8, "total_tokens": 19},
            }
            payload = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    provider_key = "wire-test-provider-key"
    provider = ProviderInput(
        base_url=f"http://127.0.0.1:{server.server_port}/v1",
        api_key=provider_key,
        model="lab-model",
    )
    try:
        usage, translated = check_provider(provider, provider.base_url)
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()
    assert translated.startswith("该结果没有证明因果关系")
    assert translated.endswith("SERVICE-CHECK-UNCERTAINTY")
    assert usage.prompt_tokens == 11
    assert usage.completion_tokens == 8
    assert len(seen) == 1
    assert seen[0][0] == "/v1/chat/completions"
    assert seen[0][1] == f"Bearer {provider_key}"
    assert seen[0][2]["model"] == "lab-model"
    assert seen[0][2]["messages"][0]["role"] == "system"


def test_provider_check_rejects_an_english_echo_even_when_http_succeeds():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["content-length"])))
            response = {
                "id": "echo-check",
                "object": "chat.completion",
                "created": 1,
                "model": request["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {
                                    "translation": "The result does not prove causality; "
                                    "the evidence remains uncertain. SERVICE-CHECK-UNCERTAINTY"
                                }
                            ),
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
            }
            payload = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    provider = ProviderInput(
        base_url=f"http://127.0.0.1:{server.server_port}/v1",
        api_key="temporary-test-key",
        model="echo-model",
    )
    try:
        with pytest.raises(ServiceError) as error:
            check_provider(provider, provider.base_url)
        assert error.value.code == "MODEL_CAPABILITY_CHECK_FAILED"
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()
