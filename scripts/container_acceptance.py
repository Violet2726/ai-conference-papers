"""Run a real API-to-BabelDOC translation against a containerized service."""

import os
import time
from uuid import uuid4

import httpx
import pymupdf
from test_support import LocalOpenAIModel, paper_pdf


def main() -> None:
    base = os.environ["SCISVC_URL"].rstrip("/")
    token = os.environ["SCISVC_CLIENT_TOKEN"]
    headers = {"Authorization": f"Bearer {token}"}
    model = LocalOpenAIModel(
        bind_host=os.getenv("SCISVC_MODEL_BIND_HOST", "127.0.0.1"),
        advertised_host=os.getenv("SCISVC_MODEL_ADVERTISED_HOST"),
    )
    try:
        with httpx.Client(timeout=30) as client:
            if client.get(f"{base}/healthz").json().get("status") != "alive":
                raise RuntimeError("The container liveness check failed.")
            if client.get(f"{base}/readyz").status_code != 200:
                raise RuntimeError("The container readiness check failed.")
            uploaded = client.post(
                f"{base}/v1/uploads",
                headers={
                    **headers,
                    "Content-Type": "application/pdf",
                    "X-Filename": "ci-two-column.pdf",
                },
                content=paper_pdf(),
            )
            uploaded.raise_for_status()
            request = {
                "source": {"type": "upload", "upload_id": uploaded.json()["upload_id"]},
                "provider": {
                    "base_url": model.base_url,
                    "api_key": "ci-local-model-key",
                    "model": "local-controlled-model",
                    "timeout_seconds": 30,
                    "max_model_requests": 80,
                    "max_prompt_tokens": 200000,
                    "max_completion_tokens": 20000,
                    "max_output_tokens_per_request": 1024,
                },
                "idempotency_key": str(uuid4()),
                "outputs": ["bilingual", "monolingual"],
                "rights_confirmed": True,
            }
            submitted = client.post(f"{base}/v1/translations", headers=headers, json=request)
            if submitted.status_code != 202:
                raise RuntimeError(f"Task submission failed ({submitted.status_code}).")
            task_id = submitted.json()["id"]
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline:
                task_response = client.get(f"{base}/v1/translations/{task_id}", headers=headers)
                task_response.raise_for_status()
                task = task_response.json()
                if task["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(0.5)
            if task["status"] != "succeeded":
                raise RuntimeError(f"Container PDF task failed: {task.get('error')}")
            if task["pdf_validation_status"] != "passed":
                raise RuntimeError("The container did not validate its PDF outputs.")
            if task["metrics"].get("translation_coverage_status") != "passed":
                raise RuntimeError("The container did not validate paragraph coverage.")
            if task["quality_status"] != "not_semantically_verified":
                raise RuntimeError("The task reported an unexpected semantic-quality status.")
            if task["usage"]["status"] != "complete":
                raise RuntimeError("The local model usage report is incomplete.")
            if task["usage"]["model_requests"] < 1:
                raise RuntimeError("The Worker did not make a model request.")
            artifact_bytes = 0
            for kind in ("bilingual", "monolingual"):
                response = client.get(
                    f"{base}/v1/translations/{task_id}/artifacts/{kind}", headers=headers
                )
                response.raise_for_status()
                artifact_bytes += len(response.content)
                with pymupdf.open(stream=response.content, filetype="pdf") as document:
                    if document.page_count != 1:
                        raise RuntimeError("The container produced an incorrect page count.")
                    if kind == "monolingual":
                        text = "\n".join(page.get_text("text") for page in document)
                        if "一种用于稳健分类的贝叶斯方法" not in text:
                            raise RuntimeError(
                                "The manually reviewed reference text is missing from the PDF."
                            )
            if (
                client.delete(f"{base}/v1/translations/{task_id}", headers=headers).status_code
                != 204
            ):
                raise RuntimeError("The container did not delete the task and PDFs.")
            if (
                client.delete(
                    f"{base}/v1/uploads/{uploaded.json()['upload_id']}", headers=headers
                ).status_code
                != 204
            ):
                raise RuntimeError("The container did not delete the retained upload.")
        print(
            "PASS container API → upload → Worker → BabelDOC → two PDFs → download → delete; "
            f"model_requests={task['usage']['model_requests']}; artifact_bytes={artifact_bytes}. "
            "The reference phrases validate the production adapter path; they do not certify "
            "general model semantic quality."
        )
    finally:
        model.close()


if __name__ == "__main__":
    main()
