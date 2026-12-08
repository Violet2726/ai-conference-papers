"""Run a real BYOK paper translation acceptance against a configured services API."""

import hashlib
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pymupdf

PAPER_ID = "icml-2025-x5RQnF7Vw9"
PAPER_URL = "https://proceedings.mlr.press/v267/pituk25a.html"


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(
            f"Set {name} in the process environment; the script never reads keys from files."
        )
    return value


def request_json(client: httpx.Client, method: str, url: str, headers: dict, **kwargs) -> dict:
    response = client.request(method, url, headers=headers, **kwargs)
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.is_error:
        error = body.get("error", {})
        code = error.get("code", f"HTTP_{response.status_code}")
        message = error.get("message", "The service request failed.")
        raise RuntimeError(f"{code}: {message}")
    return body


def save_pdf(client: httpx.Client, url: str, headers: dict, path: Path) -> dict:
    partial = path.with_suffix(path.suffix + ".part")
    digest = hashlib.sha256()
    size = 0
    try:
        with client.stream("GET", url, headers=headers) as response:
            if response.status_code != 200:
                raise RuntimeError(f"Artifact download returned HTTP {response.status_code}.")
            with partial.open("wb") as output:
                for chunk in response.iter_bytes(1024 * 1024):
                    size += len(chunk)
                    output.write(chunk)
                    digest.update(chunk)
        with pymupdf.open(partial) as document:
            if not document.is_pdf or document.page_count < 1:
                raise RuntimeError("The downloaded artifact is not a readable PDF.")
            page_count = document.page_count
        partial.replace(path)
        return {"bytes": size, "sha256": digest.hexdigest(), "pages": page_count}
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def main() -> int:
    service_url = required("SCISVC_URL").rstrip("/")
    client_token = required("SCISVC_CLIENT_TOKEN")
    provider_base_url = required("MODEL_BASE_URL")
    provider_api_key = required("MODEL_API_KEY")
    model_id = required("MODEL_ID")
    timeout_seconds = int(os.environ.get("MODEL_TIMEOUT_SECONDS", "90"))
    max_wait_seconds = int(os.environ.get("ACCEPTANCE_TIMEOUT_SECONDS", "2100"))
    paper_id = os.environ.get("ACCEPTANCE_PAPER_ID", PAPER_ID).strip()
    output_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "acceptance-output").resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    provider = {
        "protocol": "openai-chat-completions",
        "base_url": provider_base_url,
        "api_key": provider_api_key,
        "model": model_id,
        "timeout_seconds": timeout_seconds,
    }
    for env_name, field in (
        ("MODEL_INPUT_USD_PER_MILLION_TOKENS", "input_usd_per_million_tokens"),
        ("MODEL_OUTPUT_USD_PER_MILLION_TOKENS", "output_usd_per_million_tokens"),
    ):
        if os.environ.get(env_name):
            provider[field] = float(os.environ[env_name])

    auth = {"Authorization": f"Bearer {client_token}"}
    now = datetime.now(UTC).isoformat(timespec="seconds")
    started = time.monotonic()
    with httpx.Client(timeout=40, follow_redirects=False, trust_env=False) as client:
        ready_deadline = time.monotonic() + int(os.environ.get("READY_TIMEOUT_SECONDS", "360"))
        while time.monotonic() < ready_deadline:
            readiness = client.get(f"{service_url}/readyz")
            if readiness.status_code == 200:
                break
            time.sleep(2)
        else:
            raise RuntimeError("The translation service did not become ready before the timeout.")
        capabilities = request_json(client, "GET", f"{service_url}/v1/capabilities", {})
        snapshot_ref = capabilities["source_options"].get("snapshot_ref")
        manifest_sha256 = capabilities["source_options"].get("manifest_sha256")
        if not capabilities["source_options"].get("paper_library"):
            raise RuntimeError(
                "The service has no pinned paper snapshot; enable paper_library before this run."
            )

        print("Checking the real model connection and translation capability...")
        check = request_json(
            client,
            "POST",
            f"{service_url}/v1/providers/check",
            auth,
            json={"provider": provider, "target_language": "zh-CN"},
        )
        print(
            f"Provider check passed for model {model_id} on {urlsplit(provider_base_url).hostname}."
        )

        body = {
            "source": {
                "type": "paper",
                "paper_id": paper_id,
                "snapshot_ref": snapshot_ref,
                "manifest_sha256": manifest_sha256,
            },
            "provider": provider,
            "idempotency_key": str(uuid4()),
            "source_language": "en",
            "target_language": "zh-CN",
            "outputs": ["bilingual", "monolingual"],
            "rights_confirmed": True,
        }
        task = request_json(client, "POST", f"{service_url}/v1/translations", auth, json=body)
        task_id = task["id"]
        deadline = time.monotonic() + max_wait_seconds
        last_progress = None
        while task["status"] in {"queued", "running"}:
            if time.monotonic() >= deadline:
                try:
                    request_json(
                        client, "POST", f"{service_url}/v1/translations/{task_id}/cancel", auth
                    )
                except Exception:
                    pass
                raise RuntimeError("Acceptance task timed out and a cancellation request was sent.")
            time.sleep(2)
            task = request_json(client, "GET", f"{service_url}/v1/translations/{task_id}", auth)
            progress = task.get("progress", {})
            current = (task["status"], progress.get("stage"), progress.get("percent"))
            if current != last_progress:
                print(f"{current[0]}: {current[1] or 'queued'} ({current[2] or 0:.1f}%)")
                last_progress = current
        if task["status"] != "succeeded":
            error = task.get("error") or {}
            code = error.get("code", task["status"])
            message = error.get("message", "")
            raise RuntimeError(f"Translation failed: {code}: {message}")

        output_info = {}
        for kind in ("bilingual", "monolingual"):
            path = output_dir / f"{paper_id}_{kind}.pdf"
            output_info[kind] = save_pdf(
                client,
                f"{service_url}/v1/translations/{task_id}/artifacts/{kind}",
                auth,
                path,
            )
            print(f"Saved {kind} PDF: {path} ({output_info[kind]['pages']} pages)")

        report = {
            "started_at": now,
            "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "paper_id": paper_id,
            "paper_url": PAPER_URL if paper_id == PAPER_ID else None,
            "paper_license": "CC BY 4.0 sample; confirm source rights for other papers.",
            "snapshot_ref": snapshot_ref,
            "manifest_sha256": manifest_sha256,
            "source_sha256": task["source_sha256"],
            "target_language": task["target_language"],
            "model": model_id,
            "provider_host": urlsplit(provider_base_url).hostname,
            "provider_check_usage": check.get("usage"),
            "translation_usage": task.get("usage"),
            "metrics": task.get("metrics"),
            "outputs": output_info,
            "elapsed_wall_seconds": round(time.monotonic() - started, 2),
            "quality_review": "PDF checked; visual and semantic review remains manual.",
        }
        report_path = output_dir / "acceptance-report.json"
        report_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"Acceptance report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
