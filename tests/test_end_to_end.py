import hashlib
import json
import os
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from scripts.test_support import LocalOpenAIModel, paper_pdf

from scisvc.app import create_app
from scisvc.config import Settings
from scisvc.database import Database

CLIENT_TOKEN = "local-e2e-client-token"
PROVIDER_KEY = "local-e2e-provider-key"
OTHER_TOKEN = "local-e2e-other-client"
SNAPSHOT_REF = "a54803bba32eff0c5230cb953b3340271b71ea9a"
FRONTEND_SNAPSHOT_REF = "f5fbfbe3daa08740befdc80bea181b82a9ece580"
SNAPSHOT_MANIFEST_SHA256 = "907c30c2c61aa3df3a669b078ce9e3e7c10ab637587926e617172dab97ab4d8f"


def _paper_transport(pdf: bytes) -> tuple[httpx.MockTransport, str]:
    shard = (
        json.dumps(
            {
                "id": "icml-2025-testPaper",
                "title": "A deterministic paper-source fixture",
                "pdf_url": "https://openreview.net/pdf?id=local-fixture&download=1",
                "url": "https://openreview.net/forum?id=local-fixture",
                "venue": "ICML",
                "year": 2025,
            }
        )
        + "\n"
    ).encode()
    manifest = json.dumps(
        {
            "files": [
                {
                    "path": "papers/icml/2025.jsonl",
                    "sha256": hashlib.sha256(shard).hexdigest(),
                }
            ]
        }
    ).encode()

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "raw.githubusercontent.com":
            if request.url.path.endswith("manifest.json"):
                return httpx.Response(200, content=manifest)
            if request.url.path.endswith("papers/icml/2025.jsonl"):
                return httpx.Response(200, content=shard)
        if request.url.host == "openreview.net" and request.url.path == "/pdf":
            assert request.url.params["id"] == "local-fixture"
            assert request.url.params["download"] == "1"
            return httpx.Response(200, content=pdf, headers={"Content-Type": "application/pdf"})
        return httpx.Response(404)

    return httpx.MockTransport(handle), hashlib.sha256(manifest).hexdigest()


def _wait_ready(http: TestClient, timeout_seconds: int = 300) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if http.get("/readyz").status_code == 200:
            return
        time.sleep(0.5)
    raise AssertionError(
        "The service did not finish database, worker, engine, and asset initialization."
    )


def test_upload_and_paper_catalog_requests_run_through_real_pdf_worker(tmp_path):
    pdf = paper_pdf()
    for source_kind in ("upload", "paper"):
        model = LocalOpenAIModel()
        transport = None
        manifest_hash = SNAPSHOT_MANIFEST_SHA256
        if source_kind == "paper":
            transport, manifest_hash = _paper_transport(pdf)
        settings = Settings(
            data_dir=tmp_path / source_kind,
            paper_snapshot_ref=SNAPSHOT_REF,
            paper_manifest_sha256=manifest_hash,
            paper_pdf_host_allowlist="openreview.net",
        )
        database = Database(settings.database_path)
        database.initialize()
        database.create_client(
            "e2e-client", "Local E2E", hashlib.sha256(CLIENT_TOKEN.encode()).hexdigest()
        )
        database.create_client(
            "e2e-other", "Other E2E", hashlib.sha256(OTHER_TOKEN.encode()).hexdigest()
        )
        app = create_app(settings, paper_transport=transport)
        headers = {"Authorization": f"Bearer {CLIENT_TOKEN}"}
        other_headers = {"Authorization": f"Bearer {OTHER_TOKEN}"}
        provider = {
            "base_url": model.base_url,
            "api_key": PROVIDER_KEY,
            "model": "local-controlled-model",
            "timeout_seconds": 30,
            "max_model_requests": 80,
            "max_prompt_tokens": 200000,
            "max_completion_tokens": 20000,
            "max_output_tokens_per_request": 1024,
        }
        try:
            with TestClient(app) as http:
                _wait_ready(http)
                assert http.get("/healthz").json()["status"] == "alive"
                assert http.get("/v1/capabilities").json()["source_options"][
                    "manifest_sha256_required_in_request"
                ]

                checked = http.post(
                    "/v1/providers/check",
                    headers=headers,
                    json={"provider": provider},
                )
                assert checked.status_code == 200, checked.text
                assert checked.json()["usage"]["status"] == "complete"

                text_result = http.post(
                    "/v1/translations/text",
                    headers=headers,
                    json={
                        "provider": provider,
                        "title": "A Bayesian method",
                        "abstract": (
                            "We study uncertainty in classification and show that it does not "
                            "establish causality in the observed experiment."
                        ),
                        "rights_confirmed": True,
                    },
                )
                assert text_result.status_code == 200, text_result.text
                assert text_result.json()["title"].startswith("确定性测试译文")
                assert text_result.json()["abstract"].startswith("确定性测试译文")

                if source_kind == "upload":
                    uploaded = http.post(
                        "/v1/uploads",
                        headers={
                            **headers,
                            "Content-Type": "application/pdf",
                            "X-Filename": "two-column-sample.pdf",
                        },
                        content=pdf,
                    )
                    assert uploaded.status_code == 200, uploaded.text
                    source = {"type": "upload", "upload_id": uploaded.json()["upload_id"]}
                else:
                    source = {
                        "type": "paper",
                        "paper_id": "icml-2025-testPaper",
                        "snapshot_ref": SNAPSHOT_REF,
                        "manifest_sha256": manifest_hash,
                    }

                body = {
                    "source": source,
                    "provider": provider,
                    "idempotency_key": str(uuid4()),
                    "outputs": ["bilingual", "monolingual"],
                    "rights_confirmed": True,
                }
                submitted = http.post("/v1/translations", headers=headers, json=body)
                assert submitted.status_code == 202, submitted.text
                first = submitted.json()
                assert (
                    http.get(f"/v1/translations/{first['id']}", headers=other_headers).status_code
                    == 404
                )
                assert (
                    http.get(
                        f"/v1/translations/{first['id']}/artifacts/monolingual",
                        headers=other_headers,
                    ).status_code
                    == 404
                )
                repeated = http.post("/v1/translations", headers=headers, json=body)
                assert repeated.status_code == 202
                assert repeated.json()["id"] == first["id"]

                deadline = time.monotonic() + 240
                while time.monotonic() < deadline:
                    task = http.get(f"/v1/translations/{first['id']}", headers=headers).json()
                    if task["status"] in {"succeeded", "failed", "cancelled"}:
                        break
                    time.sleep(0.25)
                assert task["status"] == "succeeded", {
                    "error_code": (task.get("error") or {}).get("code"),
                    "tracked_errors": {
                        key: (task.get("metrics") or {}).get(key)
                        for key in (
                            "translator_errors",
                            "translator_error_categories",
                            "placeholder_errors",
                            "upstream_fallbacks",
                            "term_extraction_incomplete",
                        )
                    },
                }
                assert task["pdf_validation_status"] == "passed"
                assert task["quality_status"] == "not_semantically_verified"
                assert task["metrics"]["translation_coverage_status"] == "passed"
                assert task["metrics"]["tracked_pages"] == task["metrics"]["expected_pages"] == 1
                assert task["usage"]["status"] == "complete"
                assert task["usage"]["model_requests"] >= 1
                if source_kind == "paper":
                    assert task["source"]["snapshot_ref"] == SNAPSHOT_REF

                for kind in ("bilingual", "monolingual"):
                    downloaded = http.get(
                        f"/v1/translations/{first['id']}/artifacts/{kind}", headers=headers
                    )
                    assert downloaded.status_code == 200
                    assert downloaded.headers["content-type"] == "application/pdf"
                    keep_dir = os.environ.get("SCISVC_E2E_ARTIFACT_DIR")
                    if keep_dir:
                        destination = Path(keep_dir)
                        destination.mkdir(parents=True, exist_ok=True)
                        (destination / f"{source_kind}-{kind}.pdf").write_bytes(downloaded.content)
                    with pymupdf.open(stream=downloaded.content, filetype="pdf") as artifact:
                        assert artifact.page_count == 1
                        if kind == "monolingual":
                            text = "\n".join(page.get_text("text") for page in artifact)
                            assert "确定性测试译文" in text
                            assert "95%" in text
                            assert "3 ms" in text

                raw_database = settings.database_path.read_bytes()
                assert PROVIDER_KEY.encode() not in raw_database
                assert model.requests
                assert all(
                    request["model"] == "local-controlled-model" for request in model.requests
                )
                array_requests = [
                    request
                    for request in model.requests
                    if any(
                        "## Here is the input:" in message["content"]
                        or "Return ONLY a valid JSON array." in message["content"]
                        for message in request["messages"]
                    )
                ]
                assert array_requests
                assert all("response_format" not in request for request in array_requests)
                assert all(request["max_tokens"] <= 1024 for request in model.requests)
                with database.connect() as connection:
                    connection.execute(
                        "UPDATE jobs SET expires_at=? WHERE id=?",
                        ("2000-01-01T00:00:00+00:00", first["id"]),
                    )
                assert (
                    http.get(
                        f"/v1/translations/{first['id']}/artifacts/monolingual", headers=headers
                    ).status_code
                    == 410
                )
                assert (
                    http.get(f"/v1/translations/{first['id']}", headers=headers).json()["status"]
                    == "expired"
                )
                deleted = http.delete(f"/v1/translations/{first['id']}", headers=headers)
                assert deleted.status_code == 204
                assert (
                    http.get(f"/v1/translations/{first['id']}", headers=headers).status_code == 404
                )
        finally:
            model.close()


def test_page_preview_can_continue_as_full_task_without_reupload(tmp_path):
    model = LocalOpenAIModel()
    settings = Settings(data_dir=tmp_path / "reuse-preview-source")
    database = Database(settings.database_path)
    database.initialize()
    database.create_client(
        "reuse-client", "Preview reuse", hashlib.sha256(CLIENT_TOKEN.encode()).hexdigest()
    )
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {CLIENT_TOKEN}"}
    provider = {
        "base_url": model.base_url,
        "api_key": PROVIDER_KEY,
        "model": "local-controlled-model",
        "timeout_seconds": 30,
        "max_model_requests": 80,
        "max_prompt_tokens": 200000,
        "max_completion_tokens": 20000,
        "max_output_tokens_per_request": 1024,
    }
    try:
        with TestClient(app) as http:
            _wait_ready(http)
            upload = http.post(
                "/v1/uploads",
                headers={**headers, "Content-Type": "application/pdf"},
                content=paper_pdf(),
            )
            assert upload.status_code == 200, upload.text
            upload_id = upload.json()["upload_id"]
            source = {"type": "upload", "upload_id": upload_id}

            preview = http.post(
                "/v1/translations",
                headers=headers,
                json={
                    "source": source,
                    "provider": provider,
                    "idempotency_key": str(uuid4()),
                    "start_page": 1,
                    "end_page": 1,
                    "rights_confirmed": True,
                },
            )
            assert preview.status_code == 202, preview.text
            preview_id = preview.json()["id"]
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                preview_task = http.get(f"/v1/translations/{preview_id}", headers=headers).json()
                if preview_task["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(0.25)
            assert preview_task["status"] == "succeeded", preview_task
            assert (settings.upload_root / upload_id / "source.pdf").is_file()

            full = http.post(
                "/v1/translations",
                headers=headers,
                json={
                    "source": source,
                    "provider": provider,
                    "idempotency_key": str(uuid4()),
                    "rights_confirmed": True,
                },
            )
            assert full.status_code == 202, full.text
            full_id = full.json()["id"]
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                full_task = http.get(f"/v1/translations/{full_id}", headers=headers).json()
                if full_task["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(0.25)
            assert full_task["status"] == "succeeded", full_task
            assert full_task["source_sha256"] == preview_task["source_sha256"]
            assert (settings.upload_root / upload_id / "source.pdf").is_file()
            assert http.delete(f"/v1/translations/{preview_id}", headers=headers).status_code == 204
            assert http.delete(f"/v1/translations/{full_id}", headers=headers).status_code == 204
            assert http.delete(f"/v1/uploads/{upload_id}", headers=headers).status_code == 204
    finally:
        model.close()


def test_paper_download_is_rejected_before_network_when_input_budget_is_full(tmp_path):
    calls = []
    settings = Settings(
        data_dir=tmp_path / "limited",
        max_pending_upload_bytes_total=1024,
    )
    database = Database(settings.database_path)
    database.initialize()
    database.create_client(
        "limited-client", "Limited E2E", hashlib.sha256(CLIENT_TOKEN.encode()).hexdigest()
    )

    def should_not_fetch(request):
        calls.append(request.url)
        return httpx.Response(404)

    app = create_app(settings, paper_transport=httpx.MockTransport(should_not_fetch))
    with TestClient(app) as http:
        _wait_ready(http)
        headers = {"Authorization": f"Bearer {CLIENT_TOKEN}"}
        body = {
            "source": {
                "type": "paper",
                "paper_id": "icml-2025-testPaper",
                "snapshot_ref": SNAPSHOT_REF,
                "manifest_sha256": SNAPSHOT_MANIFEST_SHA256,
            },
            "provider": {
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key": "local-model",
                "model": "lab-model",
            },
            "idempotency_key": str(uuid4()),
            "rights_confirmed": True,
        }
        mismatched = {**body, "source": {**body["source"], "manifest_sha256": "f" * 64}}
        mismatch = http.post("/v1/translations", headers=headers, json=mismatched)
        assert mismatch.status_code == 409
        assert mismatch.json()["error"]["code"] == "PAPER_SNAPSHOT_MISMATCH"
        response = http.post("/v1/translations", headers=headers, json=body)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "INPUT_STORAGE_LIMIT"
        assert calls == []


def test_pdf_with_only_a_header_fails_inside_the_worker(tmp_path):
    settings = Settings(data_dir=tmp_path / "damaged-pdf")
    database = Database(settings.database_path)
    database.initialize()
    database.create_client(
        "damaged-client", "Damaged PDF", hashlib.sha256(CLIENT_TOKEN.encode()).hexdigest()
    )
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {CLIENT_TOKEN}"}
    with TestClient(app) as http:
        _wait_ready(http)
        uploaded = http.post(
            "/v1/uploads",
            headers={**headers, "Content-Type": "application/pdf"},
            content=b"%PDF-1.7\nthis is not a PDF document",
        )
        assert uploaded.status_code == 200
        submitted = http.post(
            "/v1/translations",
            headers=headers,
            json={
                "source": {"type": "upload", "upload_id": uploaded.json()["upload_id"]},
                "provider": {
                    "base_url": "http://127.0.0.1:11434/v1",
                    "api_key": "local-model",
                    "model": "unused-for-invalid-pdf",
                },
                "idempotency_key": str(uuid4()),
                "rights_confirmed": True,
            },
        )
        assert submitted.status_code == 202
        task_id = submitted.json()["id"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            task = http.get(f"/v1/translations/{task_id}", headers=headers).json()
            if task["status"] in {"failed", "cancelled", "succeeded"}:
                break
            time.sleep(0.1)
        assert task["status"] == "failed"
        assert task["error"]["code"] == "INVALID_PDF"
        assert task["pdf_validation_status"] == "failed"
        assert (
            http.get(
                f"/v1/translations/{task_id}/artifacts/monolingual", headers=headers
            ).status_code
            == 409
        )


def test_worker_does_not_accept_a_chinese_prefix_over_unchanged_source(tmp_path):
    model = LocalOpenAIModel(echo_source=True)
    settings = Settings(data_dir=tmp_path / "source-echo")
    database = Database(settings.database_path)
    database.initialize()
    database.create_client(
        "echo-client", "Echo check", hashlib.sha256(CLIENT_TOKEN.encode()).hexdigest()
    )
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {CLIENT_TOKEN}"}
    try:
        with TestClient(app) as http:
            _wait_ready(http)
            upload = http.post(
                "/v1/uploads",
                headers={**headers, "Content-Type": "application/pdf"},
                content=paper_pdf(),
            )
            assert upload.status_code == 200
            submitted = http.post(
                "/v1/translations",
                headers=headers,
                json={
                    "source": {"type": "upload", "upload_id": upload.json()["upload_id"]},
                    "provider": {
                        "base_url": model.base_url,
                        "api_key": PROVIDER_KEY,
                        "model": "echo-model",
                        "max_model_requests": 80,
                    },
                    "idempotency_key": str(uuid4()),
                    "rights_confirmed": True,
                },
            )
            assert submitted.status_code == 202
            task_id = submitted.json()["id"]
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                task = http.get(f"/v1/translations/{task_id}", headers=headers).json()
                if task["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(0.25)
            assert task["status"] == "failed", task
            assert task["error"]["code"] == "TRANSLATION_COVERAGE_FAILED", json.dumps(
                task, ensure_ascii=False, indent=2
            )
            assert task["metrics"]["translation_errors"] >= 1
            assert any("We study uncertainty" in output for output in model.responses)
            assert (
                http.get(
                    f"/v1/translations/{task_id}/artifacts/monolingual", headers=headers
                ).status_code
                == 409
            )
    finally:
        model.close()


@pytest.mark.real_source
@pytest.mark.parametrize("page_range", [(1, 2), None], ids=["preview", "full-document"])
def test_real_main_snapshot_translation_runs_through_worker(tmp_path, page_range):
    model = LocalOpenAIModel()
    run_label = "preview" if page_range else "full-document"
    settings = Settings(data_dir=tmp_path / f"real-source-{run_label}")
    database = Database(settings.database_path)
    database.initialize()
    database.create_client(
        "real-source-client",
        "Real source acceptance",
        hashlib.sha256(CLIENT_TOKEN.encode()).hexdigest(),
    )
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {CLIENT_TOKEN}"}
    provider = {
        "base_url": model.base_url,
        "api_key": PROVIDER_KEY,
        "model": "local-controlled-model",
        "timeout_seconds": 30,
        "max_model_requests": 10000,
        "max_prompt_tokens": 2_000_000,
        "max_completion_tokens": 300000,
        "max_output_tokens_per_request": 1024,
    }
    try:
        with TestClient(app) as http:
            _wait_ready(http)
            request = {
                "source": {
                    "type": "paper",
                    "paper_id": "icml-2025-x5RQnF7Vw9",
                    "snapshot_ref": FRONTEND_SNAPSHOT_REF,
                    "manifest_sha256": SNAPSHOT_MANIFEST_SHA256,
                },
                "provider": provider,
                "idempotency_key": str(uuid4()),
                "outputs": ["bilingual", "monolingual"],
                "rights_confirmed": True,
            }
            if page_range is not None:
                request["start_page"], request["end_page"] = page_range
            submission = None
            for attempt in range(3):
                submission = http.post("/v1/translations", headers=headers, json=request)
                if submission.status_code == 202:
                    break
                error_code = submission.json().get("error", {}).get("code")
                if error_code not in {"PAPER_SOURCE_TIMEOUT", "PAPER_SOURCE_UNAVAILABLE"}:
                    break
                time.sleep(attempt + 1)
            assert submission.status_code == 202, submission.text
            job_id = submission.json()["id"]
            deadline = time.monotonic() + (1800 if page_range is None else 300)
            while time.monotonic() < deadline:
                task = http.get(f"/v1/translations/{job_id}", headers=headers).json()
                if task["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(0.5)
            assert task["status"] == "succeeded", json.dumps(task, ensure_ascii=False, indent=2)
            assert task["source"]["snapshot_ref"] == SNAPSHOT_REF
            assert task["source"]["client_snapshot_ref"] == FRONTEND_SNAPSHOT_REF
            assert task["source"]["manifest_sha256"] == SNAPSHOT_MANIFEST_SHA256
            assert task["source"]["paper_id"] == "icml-2025-x5RQnF7Vw9"
            assert task["pdf_validation_status"] == "passed"
            expected_pages = (
                page_range[1] - page_range[0] + 1
                if page_range is not None
                else task["source_pages"]
            )
            assert task["metrics"]["output_pages"] == expected_pages
            assert task["metrics"]["translation_coverage_status"] == "passed"
            assert task["metrics"]["tracked_pages"] == task["metrics"]["expected_pages"]
            term_requests = [
                request
                for request in model.requests
                if any(
                    "Return ONLY a valid JSON array." in message["content"]
                    and "Input Text:" in message["content"]
                    for message in request["messages"]
                )
            ]
            if page_range is None:
                assert task["metrics"]["term_extraction_status"] in {"complete", "incomplete"}
                assert term_requests
            else:
                assert task["metrics"]["term_extraction_status"] == "skipped_for_page_range"
                assert not term_requests
            artifact_bytes = 0
            for kind in ("bilingual", "monolingual"):
                response = http.get(f"/v1/translations/{job_id}/artifacts/{kind}", headers=headers)
                assert response.status_code == 200
                keep_dir = os.environ.get("SCISVC_E2E_ARTIFACT_DIR")
                if keep_dir:
                    destination = Path(keep_dir)
                    destination.mkdir(parents=True, exist_ok=True)
                    (destination / f"real-source-{run_label}-{kind}.pdf").write_bytes(
                        response.content
                    )
                artifact_bytes += len(response.content)
                with pymupdf.open(stream=response.content, filetype="pdf") as document:
                    assert document.page_count == expected_pages
            report_dir = os.environ.get("SCISVC_E2E_REPORT_DIR")
            if report_dir:
                destination = Path(report_dir)
                destination.mkdir(parents=True, exist_ok=True)
                report = {
                    "source": "icml-2025-x5RQnF7Vw9",
                    "source_snapshot_manifest_sha256": SNAPSHOT_MANIFEST_SHA256,
                    "source_sha256": task["source_sha256"],
                    "source_pages": task["source_pages"],
                    "requested_pages": (
                        {"start": page_range[0], "end": page_range[1]}
                        if page_range is not None
                        else None
                    ),
                    "output_bytes": artifact_bytes,
                    "worker_metrics": task["metrics"],
                    "local_protocol_fixture_usage": task["usage"],
                    "semantic_quality_verified": False,
                }
                (destination / f"real-source-{run_label}-e2e.json").write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            http.delete(f"/v1/translations/{job_id}", headers=headers).raise_for_status()
    finally:
        model.close()
