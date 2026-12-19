"""Run one real-translation acceptance stage against an authenticated Services API."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pymupdf

PAPER_ID = "icml-2025-x5RQnF7Vw9"


class ApiRequestError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int, usage: dict | None):
        self.code = code
        self.status_code = status_code
        self.usage = usage
        super().__init__(f"{code}: {message}")


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(
            f"Set {name} in the process environment; the script never reads keys from files."
        )
    return value


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=("provider-check", "text", "pdf"))
    parser.add_argument("--output-dir", type=Path, default=Path("acceptance-output"))
    parser.add_argument("--paper-id")
    parser.add_argument(
        "--source-pdf", type=Path, help="publisher-original PDF to upload and retain locally"
    )
    parser.add_argument("--title", help="source title for --mode text")
    parser.add_argument("--abstract-file", type=Path, help="UTF-8 source abstract for --mode text")
    parser.add_argument("--start-page", type=int)
    parser.add_argument("--end-page", type=int)
    parser.add_argument(
        "--outputs",
        nargs="+",
        choices=("bilingual", "monolingual"),
        default=("bilingual", "monolingual"),
    )
    parser.add_argument(
        "--supports-reasoning-effort",
        action="store_true",
        help="declare that the model accepts reasoning_effort; the gateway "
        "then sets it per request kind instead of omitting it",
    )
    parser.add_argument("--rpm", type=int, default=6000)
    parser.add_argument("--tpm", type=int)
    parser.add_argument("--parallel", type=int, default=16)
    parser.add_argument("--max-requests", type=int, default=10000)
    parser.add_argument("--max-prompt-tokens", type=int, default=5000000)
    parser.add_argument("--max-completion-tokens", type=int, default=1000000)
    parser.add_argument("--max-output-tokens", type=int, default=16384)
    parser.add_argument(
        "--input-price",
        type=float,
        help="Optional USD per million input tokens for a caller-priced estimate",
    )
    parser.add_argument(
        "--output-price",
        type=float,
        help="Optional USD per million output tokens for a caller-priced estimate",
    )
    parser.add_argument(
        "--max-cost-usd",
        type=float,
        help="Optional hard cost cap; requires both caller-supplied token prices",
    )
    parser.add_argument("--timeout-seconds", type=int, default=180)
    parser.add_argument("--ready-timeout-seconds", type=int, default=360)
    parser.add_argument("--task-timeout-seconds", type=int, default=2100)
    parser.add_argument(
        "--render-page",
        type=int,
        action="append",
        help=(
            "PDF page to render for review; repeat for complex pages "
            "(default: first requested page)"
        ),
    )
    parser.add_argument(
        "--confirm-rights",
        action="store_true",
        help="confirm rights to submit text/PDF to the configured service and model",
    )
    parser.add_argument(
        "--idempotency-key", help="reuse this key after an uncertain network result"
    )
    args = parser.parse_args()
    if args.render_page is None:
        args.render_page = [args.start_page or 1]

    if args.max_cost_usd is not None and args.max_cost_usd <= 0:
        parser.error("--max-cost-usd must be greater than zero")
    if (args.input_price is None) != (args.output_price is None):
        parser.error("--input-price and --output-price must be supplied together")
    if args.max_cost_usd is not None and args.input_price is None:
        parser.error("--max-cost-usd requires both token prices")
    if args.input_price is not None and (args.input_price < 0 or args.output_price < 0):
        parser.error("token prices cannot be negative")
    if (args.start_page is None) != (args.end_page is None):
        parser.error("--start-page and --end-page must be supplied together")
    if args.start_page is not None and (
        args.start_page < 1 or args.end_page < args.start_page or args.end_page > 500
    ):
        parser.error("page range must satisfy 1 <= start page <= end page")
    if args.start_page is not None and any(
        page < args.start_page or page > args.end_page for page in args.render_page
    ):
        parser.error("--render-page must be within the requested source page range")
    if args.mode in {"text", "pdf"} and not args.confirm_rights:
        parser.error("--confirm-rights is required for source text or PDF translation")
    if args.mode == "text" and (not args.title or not args.abstract_file):
        parser.error("--mode text requires --title and --abstract-file")
    if args.mode != "pdf" and (args.start_page is not None or args.source_pdf is not None):
        parser.error("page ranges and --source-pdf apply only to --mode pdf")
    if not 1 <= args.rpm <= 6000 or (args.tpm is not None and not 128 <= args.tpm <= 10000000):
        parser.error("RPM or TPM is outside the Services API limits")
    if not 1 <= args.parallel <= 16 or not 1 <= args.max_requests <= 10000:
        parser.error("parallelism or request count is outside the Services API limits")
    if args.timeout_seconds < 5 or args.timeout_seconds > 300:
        parser.error("--timeout-seconds must be between 5 and 300")
    if args.ready_timeout_seconds < 5 or args.task_timeout_seconds < 30:
        parser.error("readiness and task timeouts must be positive and allow a real model call")
    if args.render_page and any(page < 1 for page in args.render_page):
        parser.error("--render-page values must be positive page numbers")
    if not 128 <= args.max_prompt_tokens <= 5000000:
        parser.error("--max-prompt-tokens is outside the Services API limits")
    if not 128 <= args.max_completion_tokens <= 1000000:
        parser.error("--max-completion-tokens is outside the Services API limits")
    if not 128 <= args.max_output_tokens <= 16384:
        parser.error("--max-output-tokens is outside the Services API limits")
    return args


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
        raise ApiRequestError(code, message, response.status_code, body.get("usage"))
    return body


def wait_for_service_ready(client: httpx.Client, service_url: str, timeout_seconds: int) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_problem = "no response"
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        try:
            response = client.get(f"{service_url}/readyz", timeout=min(5.0, max(0.1, remaining)))
        except httpx.TransportError as error:
            last_problem = type(error).__name__
        else:
            if response.status_code == 200:
                return
            last_problem = f"HTTP {response.status_code}"
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(2.0, remaining))
    raise RuntimeError(
        "The translation service did not become ready before the timeout "
        f"(last readiness attempt: {last_problem})."
    )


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
            if not document.is_pdf or document.is_encrypted or document.page_count < 1:
                raise RuntimeError("The downloaded artifact is not a readable PDF.")
            page_count = document.page_count
        partial.replace(path)
        return {"path": path.name, "bytes": size, "sha256": digest.hexdigest(), "pages": page_count}
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def render_pdf(path: Path, pages: list[int], output_dir: Path) -> list[dict]:
    rendered = []
    with pymupdf.open(path) as document:
        for page_number in sorted(set(pages)):
            if page_number < 1 or page_number > document.page_count:
                raise RuntimeError(
                    f"Requested review page {page_number} is outside "
                    f"{path.name}'s {document.page_count} pages."
                )
            image_path = output_dir / f"{path.stem}_page-{page_number:03}.png"
            pixmap = document[page_number - 1].get_pixmap(
                matrix=pymupdf.Matrix(1.5, 1.5), alpha=False
            )
            pixmap.save(image_path)
            rendered.append(
                {
                    "path": image_path.name,
                    "bytes": image_path.stat().st_size,
                    "sha256": hashlib.sha256(image_path.read_bytes()).hexdigest(),
                }
            )
    return rendered


def output_page_numbers(source_pages: list[int], start_page: int | None) -> list[int]:
    return [page - start_page + 1 if start_page is not None else page for page in source_pages]


def _provider(args: argparse.Namespace) -> dict:
    provider = {
        "protocol": "openai-chat-completions",
        "base_url": required("MODEL_BASE_URL"),
        "api_key": required("MODEL_API_KEY"),
        "model": required("MODEL_ID"),
        "timeout_seconds": args.timeout_seconds,
        "max_model_requests": args.max_requests,
        "max_requests_per_minute": args.rpm,
        "max_tokens_per_minute": args.tpm,
        "max_parallel_requests": args.parallel,
        "max_prompt_tokens": args.max_prompt_tokens,
        "max_completion_tokens": args.max_completion_tokens,
        "max_output_tokens_per_request": args.max_output_tokens,
        "input_usd_per_million_tokens": args.input_price,
        "output_usd_per_million_tokens": args.output_price,
        "max_cost_usd": args.max_cost_usd,
        "supports_reasoning_effort": args.supports_reasoning_effort,
    }
    return provider


def _write_report(path: Path, report: dict) -> None:
    report["updated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> int:
    args = parse_args()
    output_dir = args.output_dir.expanduser().resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise SystemExit(
            "Use a new or empty --output-dir so the run evidence "
            "cannot overwrite earlier artifacts."
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "acceptance-report.json"
    service_url = required("SCISVC_URL").rstrip("/")
    client_token = required("SCISVC_CLIENT_TOKEN")
    provider = _provider(args)
    paper_id = args.paper_id or (
        PAPER_ID if args.mode == "pdf" and args.source_pdf is None else None
    )
    safe_paper_id = re.sub(r"[^A-Za-z0-9._-]+", "_", paper_id or "uploaded-source")
    idempotency_key = args.idempotency_key or str(uuid4())
    reviewed_source_pages = args.render_page or [args.start_page or 1]
    reviewed_output_pages = output_page_numbers(reviewed_source_pages, args.start_page)
    started_wall = time.monotonic()
    report = {
        "status": "running",
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": args.mode,
        "paper_id": paper_id,
        "reviewed_source_pages": reviewed_source_pages if args.mode == "pdf" else [],
        "reviewed_output_pages": reviewed_output_pages if args.mode == "pdf" else [],
        "model": provider["model"],
        "provider_host": urlsplit(provider["base_url"]).hostname,
        "budgets": {
            "max_cost_usd": args.max_cost_usd,
            "input_usd_per_million_tokens": args.input_price,
            "output_usd_per_million_tokens": args.output_price,
            "max_model_requests": args.max_requests,
            "max_prompt_tokens": args.max_prompt_tokens,
            "max_completion_tokens": args.max_completion_tokens,
            "max_output_tokens_per_request": args.max_output_tokens,
            "requests_per_minute": args.rpm,
            "tokens_per_minute": args.tpm,
            "parallel_requests": args.parallel,
            "supports_reasoning_effort": args.supports_reasoning_effort,
        },
        "stop_conditions": [
            "This invocation runs one acceptance stage only.",
            "The Services API enforces configured request and token budgets, plus an optional "
            "caller-priced cost cap.",
            "A task timeout requests cancellation and stops the run.",
            "A failed stage is not automatically resubmitted with a new idempotency key.",
            "Unknown or partial provider usage is recorded and blocks "
            "any later stage until reviewed.",
        ],
        "idempotency_key": idempotency_key,
    }
    exit_code = 1
    try:
        auth = {"Authorization": f"Bearer {client_token}"}
        request_timeout = max(40, args.timeout_seconds + 10)
        with httpx.Client(
            timeout=request_timeout, follow_redirects=False, trust_env=False
        ) as client:
            wait_for_service_ready(client, service_url, args.ready_timeout_seconds)
            capabilities = request_json(client, "GET", f"{service_url}/v1/capabilities", {})
            report["service_capabilities"] = {
                "api_version": capabilities.get("api_version"),
                "engine": capabilities.get("engine"),
                "translations": capabilities.get("translations"),
                "source_options": capabilities.get("source_options"),
            }

            if args.mode == "provider-check":
                check = request_json(
                    client,
                    "POST",
                    f"{service_url}/v1/providers/check",
                    auth,
                    json={"provider": provider, "target_language": "zh-CN"},
                )
                report["provider_check"] = {
                    "ok": check.get("ok"),
                    "elapsed_ms": check.get("elapsed_ms"),
                    "usage": check.get("usage"),
                }
            elif args.mode == "text":
                abstract = args.abstract_file.read_text(encoding="utf-8")
                result = request_json(
                    client,
                    "POST",
                    f"{service_url}/v1/translations/text",
                    auth,
                    json={
                        "provider": provider,
                        "title": args.title,
                        "abstract": abstract,
                        "target_language": "zh-CN",
                        "rights_confirmed": True,
                    },
                )
                (output_dir / "translated-title-abstract.json").write_text(
                    json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                )
                report["text_result"] = {
                    "path": "translated-title-abstract.json",
                    "usage": result.get("usage"),
                    "quality_checks": result.get("quality_checks"),
                    "source_title_characters": len(args.title),
                    "source_abstract_characters": len(abstract),
                }
            else:
                snapshot_ref = capabilities["source_options"].get("snapshot_ref")
                manifest_sha256 = capabilities["source_options"].get("manifest_sha256")
                if args.source_pdf:
                    source_path = args.source_pdf.expanduser().resolve()
                    if not source_path.is_file():
                        raise RuntimeError(
                            "--source-pdf must name an existing publisher-original PDF."
                        )
                    with pymupdf.open(source_path) as source_document:
                        if not source_document.is_pdf or source_document.is_encrypted:
                            raise RuntimeError("--source-pdf is not a readable, unencrypted PDF.")
                        source_pages = source_document.page_count
                    if args.end_page is not None and args.end_page > source_pages:
                        raise RuntimeError(
                            "The requested page range exceeds the uploaded publisher PDF."
                        )
                    source_copy = output_dir / "source-original.pdf"
                    shutil.copyfile(source_path, source_copy)
                    digest = hashlib.sha256(source_copy.read_bytes()).hexdigest()
                    report["source_pdf"] = {
                        "path": source_copy.name,
                        "bytes": source_copy.stat().st_size,
                        "sha256": digest,
                        "pages": source_pages,
                        "provided_by_user": True,
                    }
                    with source_copy.open("rb") as stream:
                        upload = request_json(
                            client,
                            "POST",
                            f"{service_url}/v1/uploads",
                            {
                                **auth,
                                "Content-Type": "application/pdf",
                                "X-Filename": "acceptance-source.pdf",
                                "X-Upload-Idempotency-Key": str(uuid4()),
                            },
                            content=stream,
                        )
                    source = {"type": "upload", "upload_id": upload["upload_id"]}
                    report["source_pdf"]["upload_sha256"] = upload.get("sha256")
                else:
                    if not capabilities["source_options"].get("paper_library"):
                        raise RuntimeError(
                            "The service has no pinned paper snapshot; provide --source-pdf "
                            "or update its data pin."
                        )
                    source = {
                        "type": "paper",
                        "paper_id": paper_id,
                        "snapshot_ref": snapshot_ref,
                        "manifest_sha256": manifest_sha256,
                    }

                body = {
                    "source": source,
                    "provider": provider,
                    "idempotency_key": idempotency_key,
                    "source_language": "en",
                    "target_language": "zh-CN",
                    "outputs": args.outputs,
                    "rights_confirmed": True,
                }
                if args.start_page is not None:
                    body["start_page"] = args.start_page
                    body["end_page"] = args.end_page
                task = request_json(
                    client, "POST", f"{service_url}/v1/translations", auth, json=body
                )
                task_id = task["id"]
                report["task_id"] = task_id
                report["snapshot_ref"] = snapshot_ref
                report["manifest_sha256"] = manifest_sha256
                report["submitted_source"] = task.get("source")
                deadline = time.monotonic() + args.task_timeout_seconds
                last_progress = None
                while task["status"] in {"queued", "running"}:
                    if time.monotonic() >= deadline:
                        try:
                            request_json(
                                client,
                                "POST",
                                f"{service_url}/v1/translations/{task_id}/cancel",
                                auth,
                            )
                        except Exception:
                            pass
                        raise RuntimeError(
                            "Acceptance task timed out; a cancellation request was sent."
                        )
                    time.sleep(2)
                    task = request_json(
                        client,
                        "GET",
                        f"{service_url}/v1/translations/{task_id}",
                        auth,
                    )
                    progress = task.get("progress", {})
                    current = (task["status"], progress.get("stage"), progress.get("percent"))
                    if current != last_progress:
                        print(f"{current[0]}: {current[1] or 'queued'} ({current[2] or 0:.1f}%)")
                        last_progress = current
                report["task"] = {
                    "status": task["status"],
                    "error": task.get("error"),
                    "usage": task.get("usage"),
                    "quality_status": task.get("quality_status"),
                    "quality_review": task.get("quality_review"),
                    "pdf_validation_status": task.get("pdf_validation_status"),
                    "metrics": task.get("metrics"),
                    "quality_flags": task.get("quality_flags"),
                }
                if task["status"] != "succeeded":
                    error = task.get("error") or {}
                    raise RuntimeError(
                        f"Translation failed: {error.get('code', task['status'])}: "
                        f"{error.get('message', '')}"
                    )

                output_info = {}
                for kind in args.outputs:
                    path = output_dir / f"{safe_paper_id}_{kind}.pdf"
                    output_info[kind] = save_pdf(
                        client,
                        f"{service_url}/v1/translations/{task_id}/artifacts/{kind}",
                        auth,
                        path,
                    )
                    output_info[kind]["rendered_pages"] = render_pdf(
                        path, reviewed_output_pages, output_dir
                    )
                    print(f"Saved {kind} PDF: {path.name} ({output_info[kind]['pages']} pages)")
                if report.get("source_pdf"):
                    report["source_pdf"]["rendered_pages"] = render_pdf(
                        output_dir / report["source_pdf"]["path"],
                        reviewed_source_pages,
                        output_dir,
                    )
                report["outputs"] = output_info

                usage = task.get("usage") or {}
                if usage.get("status") != "complete":
                    report["usage_stop"] = (
                        "Stop before the next stage. Provider usage is partial or unknown; "
                        "check the provider account before any retry."
                    )
            stage_usages = []
            if report.get("provider_check", {}).get("usage"):
                stage_usages.append(report["provider_check"]["usage"])
            if report.get("text_result", {}).get("usage"):
                stage_usages.append(report["text_result"]["usage"])
            if report.get("task", {}).get("usage"):
                stage_usages.append(report["task"]["usage"])
            if any(usage.get("status") != "complete" for usage in stage_usages):
                report["usage_stop"] = (
                    "Do not start the next stage. Provider usage is partial or unknown; "
                    "check the provider account before any retry."
                )
            report["status"] = "completed"
            exit_code = 0
    except Exception as error:
        message = (
            str(error)
            .replace(provider["api_key"], "[redacted]")
            .replace(client_token, "[redacted]")
        )
        if isinstance(error, ApiRequestError):
            report["failed_request"] = {
                "code": error.code,
                "http_status": error.status_code,
                "usage": error.usage,
            }
            if error.usage and error.usage.get("status") != "complete":
                report["usage_stop"] = (
                    "Do not start the next stage. Provider usage is partial or unknown; "
                    "check the provider account before any retry."
                )
        report["status"] = "stopped"
        report["stop_reason"] = f"{type(error).__name__}: {message}"
        print(report["stop_reason"], file=sys.stderr)
    finally:
        report["elapsed_wall_seconds"] = round(time.monotonic() - started_wall, 2)
        report["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        _write_report(report_path, report)
        print(f"Run evidence: {report_path}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
