"""Profile real main-snapshot metadata, PDF download, and parse-only PDF reconstruction."""

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil
import pymupdf
from test_support import LocalOpenAIModel

from scisvc.catalog import PaperCatalog
from scisvc.config import Settings
from scisvc.jobs import TaskManager
from scisvc.models import ProviderInput
from scisvc.providers import ModelGateway, RequestBudget


async def _catalog_profile(
    settings: Settings, paper_id: str, output_dir: Path
) -> tuple[dict, dict]:
    catalog = PaperCatalog(settings)
    started = time.perf_counter()
    paper = await catalog.resolve(paper_id)
    cold_resolve_seconds = time.perf_counter() - started

    cached_shard = next(iter(catalog._shards.values()), None)
    second_paper_id = None
    if cached_shard:
        raw, offsets = cached_shard
        for candidate, span in offsets.items():
            if candidate == paper_id:
                continue
            try:
                record = json.loads(raw[slice(*span)])
            except json.JSONDecodeError:
                continue
            if record.get("pdf_url"):
                second_paper_id = candidate
                break
    warm_resolve_seconds = None
    if second_paper_id:
        started = time.perf_counter()
        await catalog.resolve(second_paper_id)
        warm_resolve_seconds = time.perf_counter() - started

    destination = output_dir / "source.pdf"
    started = time.perf_counter()
    source_sha256, source_bytes = await catalog.download(paper, destination)
    download_seconds = time.perf_counter() - started
    with pymupdf.open(destination) as document:
        source_pages = document.page_count
        source_title_text = document[0].get_text("text")[:400]
    return paper, {
        "paper_id": paper_id,
        "source_sha256": source_sha256,
        "source_bytes": source_bytes,
        "source_pages": source_pages,
        "cold_manifest_and_shard_resolve_seconds": round(cold_resolve_seconds, 3),
        "same_shard_warm_resolve_seconds": (
            round(warm_resolve_seconds, 3) if warm_resolve_seconds is not None else None
        ),
        "same_shard_second_id": second_paper_id,
        "metadata_cache_bytes": catalog._shard_cache_bytes,
        "pdf_download_seconds": round(download_seconds, 3),
        "first_page_extracted_text_characters": len(source_title_text),
    }


async def _run_parse_worker(
    payload: dict, output_dir: Path, *, render_prefix: str
) -> tuple[dict, dict]:
    started = time.perf_counter()
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "scisvc.worker",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=Path(__file__).resolve().parents[1],
        env=TaskManager.worker_environment(),
    )
    assert process.stdin and process.stdout
    process.stdin.write(json.dumps(payload).encode() + b"\n")
    await process.stdin.drain()
    process.stdin.close()

    peak_tree_rss = 0
    tree_cpu_seconds = 0.0

    async def sample_resources():
        nonlocal peak_tree_rss, tree_cpu_seconds
        while process.returncode is None:
            try:
                root = psutil.Process(process.pid)
                processes = [root, *root.children(recursive=True)]
                live = [
                    p for p in processes if p.is_running() and p.status() != psutil.STATUS_ZOMBIE
                ]
                peak_tree_rss = max(peak_tree_rss, sum(p.memory_info().rss for p in live))
                tree_cpu_seconds = max(
                    tree_cpu_seconds,
                    sum(p.cpu_times().user + p.cpu_times().system for p in live),
                )
            except (psutil.Error, OSError):
                pass
            await asyncio.sleep(0.2)

    monitor = asyncio.create_task(sample_resources())
    complete = None
    try:
        while line := await process.stdout.readline():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") in {"complete", "failed"}:
                complete = event
                break
        await process.wait()
    finally:
        monitor.cancel()
        try:
            await monitor
        except asyncio.CancelledError:
            pass
        if process.returncode is None:
            process.terminate()
            await process.wait()
    elapsed = time.perf_counter() - started
    if process.returncode != 0 or not complete or complete.get("type") != "complete":
        raise RuntimeError(f"Real PDF engine smoke failed: {complete}")
    relative = complete["artifacts"]["monolingual"]
    pdf_path = (Path(payload["job_dir"]) / relative).resolve()
    with pymupdf.open(pdf_path) as output:
        output_pages = output.page_count
        searchable_title = output[0].get_text("text")[:400]
        output[0].get_pixmap(matrix=pymupdf.Matrix(1.4, 1.4), alpha=False).save(
            output_dir / f"{render_prefix}-page-1-pymupdf.png"
        )
    poppler = shutil.which("pdftoppm")
    if poppler:
        subprocess.run(
            [
                poppler,
                "-f",
                "1",
                "-singlefile",
                "-scale-to",
                "1400",
                "-png",
                str(pdf_path),
                str(output_dir / f"{render_prefix}-page-1-poppler"),
            ],
            check=True,
            capture_output=True,
        )
    return complete, {
        "worker_wall_seconds": round(elapsed, 3),
        "worker_tree_cpu_seconds": round(tree_cpu_seconds, 3),
        "worker_tree_peak_rss_bytes": peak_tree_rss,
        "output_pages": output_pages,
        "output_bytes": pdf_path.stat().st_size,
        "pdfinfo_title_searchable": bool(searchable_title.strip()),
        "worker_metrics": complete["metrics"],
        "poppler_available": bool(poppler),
    }


def _gateway_scheduler_profile() -> dict:
    model = LocalOpenAIModel(delay_seconds=0.15)
    results = []
    try:
        for parallel in (1, 2):
            provider = ProviderInput(
                base_url=model.base_url,
                api_key="local-performance-fixture-key",
                model="local-controlled-model",
                max_requests_per_minute=6000,
                max_parallel_requests=parallel,
                max_model_requests=20,
                max_prompt_tokens=50000,
                max_completion_tokens=4096,
                max_output_tokens_per_request=128,
            )
            budget = RequestBudget(provider)
            gateway = ModelGateway(provider, budget)
            start = time.perf_counter()
            try:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    list(
                        pool.map(
                            lambda index, current_gateway=gateway: current_gateway.complete(
                                [{"role": "user", "content": f"Controlled request {index}."}],
                                request_kind="paragraph_batch",
                            ),
                            range(4),
                        )
                    )
            finally:
                gateway.close()
            results.append(
                {
                    "configured_parallel_requests": parallel,
                    "elapsed_seconds": round(time.perf_counter() - start, 3),
                    "observed_fixture_peak_in_flight": model.peak_active_requests,
                    "request_profile": budget.request_profile(),
                }
            )
            model.requests.clear()
            model.responses.clear()
            model.peak_active_requests = 0

        provider = ProviderInput(
            base_url=model.base_url,
            api_key="local-performance-fixture-key",
            model="local-controlled-model",
            max_requests_per_minute=60,
            max_model_requests=5,
            max_prompt_tokens=5000,
            max_completion_tokens=512,
            max_output_tokens_per_request=128,
        )
        budget = RequestBudget(provider)
        gateway = ModelGateway(provider, budget)
        start = time.perf_counter()
        try:
            for text in ("rate probe one", "rate probe two"):
                gateway.complete([{"role": "user", "content": text}], request_kind="provider_check")
        finally:
            gateway.close()
        rpm_probe = {
            "configured_requests_per_minute": 60,
            "elapsed_seconds": round(time.perf_counter() - start, 3),
            "request_profile": budget.request_profile(),
        }
        return {
            "evidence_level": "local_protocol_scheduler_only_not_provider_performance",
            "fixture_delay_seconds": model.delay_seconds,
            "concurrency_comparison": results,
            "rpm_gate_probe": rpm_probe,
        }
    finally:
        model.close()


async def profile(output_dir: Path, paper_id: str) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(data_dir=output_dir / "private-data")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    catalog_dir = output_dir / "catalog"
    catalog_dir.mkdir(parents=True, exist_ok=True)
    paper, catalog_metrics = await _catalog_profile(settings, paper_id, catalog_dir)
    parse_profiles = []
    default_engine_metrics = None
    for name, cv_threads in (("default", None), ("opencv-1-thread", 1)):
        variant_dir = output_dir / f"parse-only-{name}"
        job_dir = variant_dir / "job"
        job_dir.mkdir(parents=True, exist_ok=True)
        job_source = job_dir / "source.pdf"
        shutil.copyfile(catalog_dir / "source.pdf", job_source)
        parse_payload = {
            "job_dir": str(job_dir),
            "source_path": str(job_source),
            "output_dir": str(job_dir / "output"),
            "work_dir": str(job_dir / "work"),
            "max_pdf_bytes": settings.max_pdf_bytes,
            "max_pdf_pages": settings.max_pdf_pages,
            "max_output_bytes": settings.max_task_output_bytes,
            "max_workspace_bytes": settings.max_task_workspace_bytes,
            "max_memory_bytes": settings.max_worker_memory_bytes,
            "max_total_storage_bytes": settings.max_total_storage_bytes,
            "source_language": "en",
            "target_language": "zh-CN",
            "start_page": None,
            "end_page": None,
            "outputs": ["monolingual"],
            "parse_only": True,
        }
        if cv_threads is not None:
            parse_payload["opencv_threads"] = cv_threads
        complete, engine_metrics = await _run_parse_worker(
            parse_payload, variant_dir, render_prefix=name
        )
        if name == "default":
            default_engine_metrics = engine_metrics
        parse_profiles.append(
            {
                "opencv_thread_override": cv_threads,
                **engine_metrics,
            }
        )
    return {
        "paper": {
            "paper_id": paper["paper_id"],
            "snapshot_ref": paper["snapshot_ref"],
            "venue": paper.get("venue"),
            "year": paper.get("year"),
        },
        "runtime": {
            "python_cpu_count": os.cpu_count(),
            "onnx_runtime_providers": __import__("onnxruntime").get_available_providers(),
            "open_cv_threads": __import__("cv2").getNumThreads(),
            "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS"),
            "OPENBLAS_NUM_THREADS": os.environ.get("OPENBLAS_NUM_THREADS"),
        },
        "catalog_and_download": catalog_metrics,
        "model_gateway_scheduler": _gateway_scheduler_profile(),
        "parse_only_engine": default_engine_metrics,
        "opencv_thread_comparison": parse_profiles,
        "semantic_quality_verified": False,
        "note": (
            "This is a real 39-page parse/layout/typesetting profile. It makes no model calls "
            "and does not evaluate translation semantics."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--paper-id", default="icml-2025-x5RQnF7Vw9")
    args = parser.parse_args()
    report = asyncio.run(profile(args.output_dir, args.paper_id))
    (args.output_dir / "performance-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
