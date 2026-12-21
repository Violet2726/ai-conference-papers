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
from scripts.reference_api_acceptance import run as run_reference_api_acceptance
from scripts.test_support import LocalOpenAIModel, paper_pdf

from scisvc.app import create_app
from scisvc.config import Settings
from scisvc.database import Database

CLIENT_TOKEN = "local-e2e-client-token"
PROVIDER_KEY = "local-e2e-provider-key"
OTHER_TOKEN = "local-e2e-other-client"
PAPER_FIXTURE_REVISION = "a" * 40
CLIENT_FIXTURE_REVISION = "f" * 40
FIXTURE_MANIFEST_SHA256 = "c" * 64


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


def _paper_pdf_with_retained_algorithm_on_page_two() -> bytes:
    document = pymupdf.open(stream=paper_pdf(), filetype="pdf")
    document.new_page(pno=0)
    page = document[1]
    page.insert_textbox(
        (40, 500, 280, 680),
        "Bi))W(l))\n"
        "7: for each mini-batch do\n"
        "Compute the mini-batch loss\n"
        "for each parameter do\n"
        "Update parameters by backward propagation\n"
        "end for\n"
        "end for",
        fontsize=8,
    )
    payload = document.tobytes()
    document.close()
    return payload


def test_upload_and_paper_catalog_requests_run_through_real_pdf_worker(tmp_path):
    pdf = paper_pdf()
    for source_kind in ("upload", "paper"):
        model = LocalOpenAIModel()
        transport = None
        manifest_hash = FIXTURE_MANIFEST_SHA256
        if source_kind == "paper":
            transport, manifest_hash = _paper_transport(pdf)
        settings = Settings(
            data_dir=tmp_path / source_kind,
            paper_snapshot_ref=PAPER_FIXTURE_REVISION,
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
                session = http.get("/v1/session", headers=headers)
                assert session.status_code == 200
                assert session.json() == {"client_id": "e2e-client", "label": "Local E2E"}
                assert http.get("/v1/translations", headers=headers).json() == []
                assert http.get("/v1/session").status_code == 401
                preflight = http.options(
                    "/v1/session",
                    headers={
                        "Origin": "https://ai-conference-papers-web.vercel.app",
                        "Access-Control-Request-Method": "GET",
                        "Access-Control-Request-Headers": "authorization,x-upload-idempotency-key",
                    },
                )
                assert preflight.status_code == 200
                assert preflight.headers["access-control-allow-origin"] == (
                    "https://ai-conference-papers-web.vercel.app"
                )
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
                assert text_result.json()["title"] == "一种贝叶斯方法"
                assert text_result.json()["abstract"] == (
                    "我们研究分类任务中的不确定性，并表明在所观察的实验中，结果并未确立因果关系。"
                )

                if source_kind == "upload":
                    uploaded = http.post(
                        "/v1/uploads",
                        headers={
                            **headers,
                            "Content-Type": "application/pdf",
                            "X-Filename": "two-column-sample.pdf",
                            "X-Upload-Idempotency-Key": str(uuid4()),
                        },
                        content=pdf,
                    )
                    assert uploaded.status_code == 200, uploaded.text
                    source = {"type": "upload", "upload_id": uploaded.json()["upload_id"]}
                else:
                    source = {
                        "type": "paper",
                        "paper_id": "icml-2025-testPaper",
                        "snapshot_ref": PAPER_FIXTURE_REVISION,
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
                    "unmatched_reference_inputs": model.unmatched_sources,
                    "tracked_errors": {
                        key: (task.get("metrics") or {}).get(key)
                        for key in (
                            "translator_errors",
                            "translator_error_categories",
                            "placeholder_errors",
                            "upstream_fallbacks",
                            "glossary_status",
                        )
                    },
                }
                assert task["pdf_validation_status"] == "passed"
                assert task["quality_status"] == "not_semantically_verified"
                assert task["metrics"]["translation_coverage_status"] == "passed", {
                    "metrics": task["metrics"],
                    "unmatched_reference_inputs": model.unmatched_sources,
                }
                assert task["metrics"]["tracked_pages"] == task["metrics"]["expected_pages"] == 1
                assert task["metrics"]["glossary_status"] == "complete"
                assert task["metrics"]["glossary_terms"] >= 1
                entries = task["metrics"]["glossary_entries"]
                assert len(entries) == task["metrics"]["glossary_terms"]
                assert all(set(entry) == {"src", "tgt"} for entry in entries)
                adherence = task["metrics"]["glossary_adherence"]
                assert adherence is not None
                assert adherence["terms_evaluated"] >= 1
                assert adherence["source_rows"] >= adherence["rendered_rows"] >= 0
                assert task["metrics"]["page_mapping"] == [{"output_page": 1, "source_page": 1}]
                assert task["metrics"]["bilingual_original_region_token_coverage"][0] >= 0.9
                assert 1.8 <= task["metrics"]["bilingual_page_width_ratio"][0] <= 2.2
                final_coverage = task["metrics"]["final_pdf_translation_coverage"]
                assert set(final_coverage) == {"bilingual", "monolingual"}
                assert all(
                    page["han_bigram_coverage"] >= 0.8
                    for pages in final_coverage.values()
                    for page in pages
                )
                assert all(
                    task["metrics"]["embedded_cjk_fonts"].get(kind)
                    for kind in ("bilingual", "monolingual")
                )
                assert task["metrics"]["searchable_text_pages"] == {
                    "bilingual": 1,
                    "monolingual": 1,
                }
                assert task["usage"]["status"] == "complete"
                assert task["usage"]["model_requests"] >= 1
                assert task["usage"]["unreported_requests"] == 0
                assert task["usage"]["model_requests"] == sum(
                    profile["requests"]
                    for profile in task["metrics"]["model_request_profile"].values()
                )
                if source_kind == "paper":
                    assert task["source"]["snapshot_ref"] == PAPER_FIXTURE_REVISION

                artifact_texts = {}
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
                        artifact_texts[kind] = "\n".join(page.get_text("text") for page in artifact)
                        if kind == "monolingual":
                            text = artifact_texts[kind]
                            assert "一种用于稳健分类的贝叶斯方法" in text
                            assert "95%" in text
                            assert "3 ms" in text
                assert set(artifact_texts) == {"bilingual", "monolingual"}
                assert all("校准质量" in text for text in artifact_texts.values())
                assert all("例如 g" not in text for text in artifact_texts.values())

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
                assert all(request["max_completion_tokens"] <= 1024 for request in model.requests)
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
                headers={
                    **headers,
                    "Content-Type": "application/pdf",
                    "X-Upload-Idempotency-Key": str(uuid4()),
                },
                content=_paper_pdf_with_retained_algorithm_on_page_two(),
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
                    "start_page": 2,
                    "end_page": 2,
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
            assert preview_task["status"] == "succeeded", {
                "task": preview_task,
                "unmatched_sources": model.unmatched_sources,
            }
            assert preview_task["metrics"]["possible_untranslated_pages"] == [1]
            assert preview_task["metrics"]["translation_coverage_status"] == "partial"
            assert "possible_untranslated_pages" in preview_task["quality_flags"]
            assert preview_task["metrics"]["page_mapping"] == [{"output_page": 1, "source_page": 2}]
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


def test_provider_authentication_failure_stops_after_one_request(tmp_path):
    model = LocalOpenAIModel(authentication_error=True)
    settings = Settings(data_dir=tmp_path / "provider-authentication-failure")
    database = Database(settings.database_path)
    database.initialize()
    database.create_client(
        "auth-client",
        "Authentication failure E2E",
        hashlib.sha256(CLIENT_TOKEN.encode()).hexdigest(),
    )
    app = create_app(settings)
    headers = {"Authorization": f"Bearer {CLIENT_TOKEN}"}
    provider = {
        "base_url": model.base_url,
        "api_key": "rejected-provider-key",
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
                headers={
                    **headers,
                    "Content-Type": "application/pdf",
                    "X-Upload-Idempotency-Key": str(uuid4()),
                },
                content=paper_pdf(),
            )
            assert upload.status_code == 200, upload.text
            submitted = http.post(
                "/v1/translations",
                headers=headers,
                json={
                    "source": {"type": "upload", "upload_id": upload.json()["upload_id"]},
                    "provider": provider,
                    "idempotency_key": str(uuid4()),
                    "rights_confirmed": True,
                },
            )
            assert submitted.status_code == 202, submitted.text
            task_id = submitted.json()["id"]
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                task = http.get(f"/v1/translations/{task_id}", headers=headers).json()
                if task["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(0.25)

        assert task["status"] == "failed"
        assert task["error"]["code"] == "PROVIDER_AUTHENTICATION_FAILED"
        assert len(model.requests) == 1
        assert task["usage"]["model_requests"] == 1
        assert task["usage"]["unreported_requests"] == 1
        profile = task["metrics"]["model_request_profile"]
        assert sum(item["requests"] for item in profile.values()) == 1
        assert sum(item.get("authentication_errors", 0) for item in profile.values()) == 1
        assert b"rejected-provider-key" not in settings.database_path.read_bytes()
    finally:
        model.close()


def test_fixed_reference_papers_run_through_the_production_api_and_pdf_engine(tmp_path):
    report = run_reference_api_acceptance(tmp_path / "reference-artifacts")
    assert (
        report["evidence_level"]
        == "fixed_reference_translation_via_production_adapter_and_pdf_engine"
    )
    assert [item["paper_id"] for item in report["results"]] == [
        "icml-2025-x5RQnF7Vw9",
        "2024.findings-acl.488",
    ]
    for item in report["results"]:
        assert item["semantic_quality_verified"] is False
        assert item["metrics"]["translation_coverage_status"] == "passed"
        assert item["metrics"]["tracked_pages"] == item["metrics"]["expected_pages"] == 1
        assert (
            item["metrics"]["model_request_profile"]
            .get("paragraph_fallback", {})
            .get("requests", 0)
            == 0
        )
        assert all(item["source_hyperlink_preserved"].values())


def test_paper_download_is_rejected_before_network_when_input_budget_is_full(tmp_path):
    calls = []
    settings = Settings(
        _env_file=None,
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
                "snapshot_ref": PAPER_FIXTURE_REVISION,
                "manifest_sha256": settings.paper_manifest_sha256,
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
            headers={
                **headers,
                "Content-Type": "application/pdf",
                "X-Upload-Idempotency-Key": str(uuid4()),
            },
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
                headers={
                    **headers,
                    "Content-Type": "application/pdf",
                    "X-Upload-Idempotency-Key": str(uuid4()),
                },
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
def test_real_main_snapshot_rejects_echoed_translation_in_the_service_api(tmp_path):
    model = LocalOpenAIModel(echo_source=True)
    settings = Settings(_env_file=None, data_dir=tmp_path / "real-source-echo-rejection")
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
        "max_model_requests": 80,
        "max_requests_per_minute": 6000,
        "max_prompt_tokens": 500000,
        "max_completion_tokens": 50000,
        "max_output_tokens_per_request": 1024,
    }
    try:
        with TestClient(app) as http:
            _wait_ready(http)
            request = {
                "source": {
                    "type": "paper",
                    "paper_id": "icml-2025-x5RQnF7Vw9",
                    "snapshot_ref": CLIENT_FIXTURE_REVISION,
                    "manifest_sha256": settings.paper_manifest_sha256,
                },
                "provider": provider,
                "idempotency_key": str(uuid4()),
                "start_page": 1,
                "end_page": 1,
                "outputs": ["bilingual", "monolingual"],
                "rights_confirmed": True,
            }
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
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                task = http.get(f"/v1/translations/{job_id}", headers=headers).json()
                if task["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(0.5)
            assert task["status"] == "failed", json.dumps(task, ensure_ascii=False, indent=2)
            assert task["error"]["code"] == "TRANSLATION_COVERAGE_FAILED"
            assert task["source"]["snapshot_ref"] == settings.paper_snapshot_ref
            assert task["source"]["client_snapshot_ref"] == CLIENT_FIXTURE_REVISION
            assert task["source"]["manifest_sha256"] == settings.paper_manifest_sha256
            assert task["source"]["paper_id"] == "icml-2025-x5RQnF7Vw9"
            assert task["quality_status"] == "not_semantically_verified"
            assert task["metrics"]["failed_error_code"] in {
                "MODEL_OUTPUT_INVALID",
                "MODEL_LANGUAGE_MISMATCH",
                "MODEL_OUTPUT_INCOMPLETE",
            }
            for kind in ("bilingual", "monolingual"):
                response = http.get(f"/v1/translations/{job_id}/artifacts/{kind}", headers=headers)
                assert response.status_code == 409
            http.delete(f"/v1/translations/{job_id}", headers=headers).raise_for_status()
    finally:
        model.close()
