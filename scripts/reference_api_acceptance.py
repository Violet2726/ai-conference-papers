"""Run fixed reference excerpts through the authenticated production API and PDF Worker."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import pymupdf
from fastapi.testclient import TestClient

if __package__:
    from .test_support import LocalOpenAIModel, reference_paper_pdf, reference_papers
else:
    from test_support import LocalOpenAIModel, reference_paper_pdf, reference_papers
from scisvc.app import create_app
from scisvc.config import Settings
from scisvc.database import Database


def _normalize_pdf_text(text: str) -> str:
    return re.sub(r"\s+", "", text)


def run(output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    data_dir = Path(tempfile.mkdtemp(prefix="scisvc-reference-api-"))
    settings = Settings(data_dir=data_dir)
    database = Database(settings.database_path)
    database.initialize()
    token = "local-reference-api-client"
    database.create_client(
        "reference-client", "Reference acceptance", hashlib.sha256(token.encode()).hexdigest()
    )
    model = LocalOpenAIModel(reference_papers=reference_papers())
    headers = {"Authorization": f"Bearer {token}"}
    reports = []
    service_start = time.perf_counter()
    readiness_seconds = None
    try:
        with TestClient(create_app(settings)) as http:
            deadline = time.monotonic() + 300
            while http.get("/readyz").status_code != 200:
                if time.monotonic() >= deadline:
                    raise RuntimeError("The translation service did not become ready.")
                time.sleep(0.25)
            readiness_seconds = round(time.perf_counter() - service_start, 3)

            for paper in reference_papers():
                source_pdf = reference_paper_pdf(paper)
                upload_started = time.perf_counter()
                upload = http.post(
                    "/v1/uploads",
                    headers={
                        **headers,
                        "Content-Type": "application/pdf",
                        "X-Upload-Idempotency-Key": str(uuid4()),
                    },
                    content=source_pdf,
                )
                upload.raise_for_status()
                upload_seconds = round(time.perf_counter() - upload_started, 3)
                provider = {
                    "base_url": model.base_url,
                    "api_key": "local-reference-fixture-key",
                    "model": "manual-reference-fixture",
                    "timeout_seconds": 30,
                    "max_model_requests": 40,
                    "max_requests_per_minute": 6000,
                    "max_parallel_requests": 1,
                    "max_prompt_tokens": 200000,
                    "max_completion_tokens": 20000,
                    "max_output_tokens_per_request": 4096,
                }
                submit_started = time.perf_counter()
                submitted = http.post(
                    "/v1/translations",
                    headers=headers,
                    json={
                        "source": {"type": "upload", "upload_id": upload.json()["upload_id"]},
                        "provider": provider,
                        "idempotency_key": str(uuid4()),
                        "outputs": ["bilingual", "monolingual"],
                        "rights_confirmed": True,
                    },
                )
                if submitted.status_code != 202:
                    raise RuntimeError(f"Paper excerpt submission failed: {submitted.text}")
                submit_seconds = round(time.perf_counter() - submit_started, 3)
                task_id = submitted.json()["id"]
                polling_started = time.perf_counter()
                task_deadline = time.monotonic() + 180
                while time.monotonic() < task_deadline:
                    task = http.get(f"/v1/translations/{task_id}", headers=headers).json()
                    if task["status"] in {"succeeded", "failed", "cancelled"}:
                        break
                    time.sleep(0.25)
                task_poll_seconds = round(time.perf_counter() - polling_started, 3)
                if task["status"] != "succeeded":
                    raise RuntimeError(
                        f"Reference PDF task failed for {paper['paper_id']}: "
                        f"{json.dumps(task, ensure_ascii=False)}; "
                        "unmatched_reference_inputs="
                        f"{json.dumps(model.unmatched_sources, ensure_ascii=False)}"
                    )
                if task["metrics"].get("translation_coverage_status") != "passed":
                    raise RuntimeError(f"Paragraph coverage did not pass: {task['metrics']}")
                if task["usage"]["status"] != "complete":
                    raise RuntimeError(
                        f"Reference provider usage is incomplete for {paper['paper_id']}: "
                        f"{json.dumps(task['usage'], ensure_ascii=False)}; "
                        f"unmatched_reference_inputs="
                        f"{json.dumps(model.unmatched_sources, ensure_ascii=False)}"
                    )
                if task["metrics"].get("translator_errors") or model.unmatched_sources:
                    raise RuntimeError(
                        f"Reference translation had provider errors for {paper['paper_id']}: "
                        f"{json.dumps(task['metrics'], ensure_ascii=False)}; "
                        f"unmatched_reference_inputs="
                        f"{json.dumps(model.unmatched_sources, ensure_ascii=False)}"
                    )
                fallback_calls = (
                    task["metrics"]
                    .get("model_request_profile", {})
                    .get("paragraph_fallback", {})
                    .get("requests", 0)
                )
                if fallback_calls:
                    raise RuntimeError(
                        f"A preserved paragraph caused a redundant model request: {task['metrics']}"
                    )

                artifact_sizes = {}
                link_results = {}
                for kind in ("monolingual", "bilingual"):
                    response = http.get(
                        f"/v1/translations/{task_id}/artifacts/{kind}", headers=headers
                    )
                    response.raise_for_status()
                    artifact_path = output_dir / f"{paper['paper_id']}-{kind}.pdf"
                    artifact_path.write_bytes(response.content)
                    artifact_sizes[kind] = len(response.content)
                    with pymupdf.open(stream=response.content, filetype="pdf") as document:
                        if document.page_count != 1:
                            raise RuntimeError(f"Unexpected page count for {artifact_path}")
                        text = " ".join(page.get_text("text") for page in document)
                        normalized_text = _normalize_pdf_text(text)
                        expected_title = _normalize_pdf_text(paper["title_zh"])
                        expected_abstract = _normalize_pdf_text(paper["abstract_zh"])
                        if (
                            expected_title not in normalized_text
                            or expected_abstract not in normalized_text
                        ):
                            raise RuntimeError(
                                f"Fixed reference text is missing in {artifact_path}"
                            )
                        if (
                            _normalize_pdf_text(paper["authors"][0]) not in normalized_text
                            or _normalize_pdf_text(paper["publication_line"]) not in normalized_text
                        ):
                            raise RuntimeError(f"Attribution was not preserved in {artifact_path}")
                        if re.search(
                            r"(?:简体中文译文|中文翻译|翻译结果|以下是翻译结果|译文：)", text
                        ):
                            raise RuntimeError(
                                f"A chat-style translation label appeared in {artifact_path}"
                            )
                        links = [link.get("uri") for page in document for link in page.get_links()]
                        link_results[kind] = paper["source_url"] in links
                        if paper["source_url"] not in links:
                            raise RuntimeError(f"The source hyperlink was lost in {artifact_path}")
                        pixmap = document[0].get_pixmap(
                            matrix=pymupdf.Matrix(1.4, 1.4), alpha=False
                        )
                        pixmap.save(output_dir / f"{paper['paper_id']}-{kind}-pymupdf.png")
                http.delete(f"/v1/translations/{task_id}", headers=headers).raise_for_status()
                http.delete(
                    f"/v1/uploads/{upload.json()['upload_id']}", headers=headers
                ).raise_for_status()
                reports.append(
                    {
                        "paper_id": paper["paper_id"],
                        "source_license": paper["license"],
                        "source_bytes": len(source_pdf),
                        "upload_seconds": upload_seconds,
                        "submit_seconds": submit_seconds,
                        "task_poll_seconds": task_poll_seconds,
                        "model_requests": task["usage"]["model_requests"],
                        "usage": task["usage"],
                        "metrics": task["metrics"],
                        "artifact_sizes": artifact_sizes,
                        "source_hyperlink_preserved": link_results,
                        "semantic_quality_verified": False,
                    }
                )
        return {
            "evidence_level": "fixed_reference_translation_via_production_adapter_and_pdf_engine",
            "provider": "local controlled reference endpoint; no external model API calls",
            "service_readiness_seconds": readiness_seconds,
            "results": reports,
        }
    finally:
        model.close()
        shutil.rmtree(data_dir, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    report = run(args.output_dir)
    (args.output_dir / "reference-api-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    poppler = shutil.which("pdftoppm")
    if poppler:
        for pdf in args.output_dir.glob("*.pdf"):
            target = pdf.with_suffix("")
            subprocess.run(
                [
                    poppler,
                    "-f",
                    "1",
                    "-singlefile",
                    "-scale-to",
                    "1400",
                    "-png",
                    str(pdf),
                    str(target),
                ],
                check=True,
                capture_output=True,
            )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
