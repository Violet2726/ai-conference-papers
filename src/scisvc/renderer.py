"""Validated renderer IPC. The API owns the single metered model gateway."""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from scisvc.database import encode
from scisvc.errors import ServiceError
from scisvc.models import QualityReview
from scisvc.provider.gateway import ModelGateway
from scisvc.quality.report import quality_review_from_metrics
from scisvc.sandbox import Sandbox, failure, terminate

PURPOSES = frozenset(
    {
        "glossary",
        "glossary_review",
        "paragraph_batch",
        "title_fragment",
        "paragraph_fallback",
        "paragraph_repair",
        "marker_repair",
        "paragraph_continuation",
        "paragraph_sentence_repair",
        "paragraph_short_line_repair",
    }
)


async def _complete(gateway: ModelGateway, event: dict, number: int) -> dict:
    messages = event.get("messages")
    purpose = event.get("request_kind")
    if (
        event.get("number") != number
        or purpose not in PURPOSES
        or type(event.get("json_mode")) is not bool
        or not isinstance(messages, list)
        or not 1 <= len(messages) <= 4
        or any(
            not isinstance(m, dict)
            or set(m) != {"role", "content"}
            or m["role"] not in ("system", "user")
            or not isinstance(m["content"], str)
            or len(m["content"].encode()) > 256 * 1024
            for m in messages
        )
    ):
        raise failure("MODEL_CHANNEL_INVALID")
    content, usage = await asyncio.to_thread(
        gateway.complete, messages, request_kind=purpose, json_mode=event["json_mode"]
    )
    return dict(
        number=number, content=content, input=usage.prompt_tokens, output=usage.completion_tokens
    )


def quality(metrics: dict, offset: int, expected: int) -> QualityReview:
    mapping = metrics.get("page_mapping", [])
    if (
        not isinstance(mapping, list)
        or len(mapping) != expected
        or any(
            not isinstance(r, dict)
            or type(r.get("source_page")) is not int
            or type(r.get("output_page")) is not int
            or r["source_page"] != i
            or r["output_page"] != i
            for i, r in enumerate(mapping, 1)
        )
    ):
        raise failure("OUTPUT_COVERAGE_FAILED")
    if metrics.get("placeholder_errors"):
        raise failure("PROTECTED_CONTENT_MISMATCH")
    mapped = [dict(r, source_page=r["source_page"] + offset) for r in mapping]
    result = quality_review_from_metrics(dict(metrics, page_mapping=mapped))
    result.page_mapping = mapped
    required = metrics.get("required_rows")
    verified = metrics.get("verified_rows")
    tracked = metrics.get("tracked_pages")
    if result.level != "retained_only" and (
        type(tracked) is not int
        or tracked != expected
        or type(required) is not int
        or type(verified) is not int
        or not 0 <= verified <= required
        or (verified != required and result.level != "review")
    ):
        raise failure("TRANSLATION_TRACKING_INCOMPLETE")
    result.coverage = dict(
        required=required,
        verified=verified,
        retained=sum(metrics.get("retained_source_rows", {}).values()),
        source_pages=expected,
        checked_pages=tracked,
    )
    return result


@dataclass(frozen=True, slots=True)
class PageSelection:
    """Bounds obtained before executing the engine. Output must cover this exact interval."""

    first: int
    last: int
    starts_in_references: bool = False
    references_only: bool = False
    incomplete_link_pages: tuple[int, ...] = ()

    @property
    def count(self) -> int:
        return self.last - self.first + 1


async def render(
    sandbox: Sandbox,
    job: Path,
    outputs: list[str],
    gateway: ModelGateway | None,
    progress: Callable[[str, float], None],
    selection: PageSelection,
) -> tuple[dict[str, Path], dict]:
    settings = sandbox.settings
    payload = dict(
        job_dir="/job",
        max_pdf_bytes=settings.max_pdf_bytes,
        max_pdf_pages=settings.max_pdf_pages,
        max_output_bytes=settings.max_task_output_bytes,
        outputs=outputs,
        parse_only=gateway is None,
        starts_in_references=selection.starts_in_references,
        references_only=selection.references_only,
        incomplete_link_pages=selection.incomplete_link_pages,
    )
    proc = await sandbox.process(job, "worker")
    monitor = asyncio.create_task(sandbox.monitor(proc, job))
    result = None
    try:
        if not proc.stdin or not proc.stdout:
            raise failure("ENGINE_WORKER_FAILED")
        proc.stdin.write(encode(payload).encode() + b"\n")
        await proc.stdin.drain()
        number = 0
        while raw := await proc.stdout.readline():
            if monitor.done():
                await monitor
            if len(raw) > 2 * 1024 * 1024:
                raise failure("MODEL_CHANNEL_INVALID")
            try:
                event = json.loads(raw)
            except (ValueError, RecursionError):
                raise failure("MODEL_CHANNEL_INVALID") from None
            if not isinstance(event, dict):
                raise failure("MODEL_CHANNEL_INVALID")
            match event.get("type"):
                case "completion":
                    if not gateway:
                        raise failure("MODEL_CHANNEL_INVALID")
                    number += 1
                    answer = await _complete(gateway, event, number)
                    proc.stdin.write(encode(answer).encode() + b"\n")
                    await proc.stdin.drain()
                case "progress":
                    percent = float(event.get("percent", 0))
                    if math.isfinite(percent):
                        progress("render", max(2.0, min(94.0, percent * 0.94)))
                case "preflight":
                    progress("preflight", 1)
                case "failed":
                    raise failure(event["code"])
                case "complete":
                    result = event
                    break
                case _:
                    raise failure("MODEL_CHANNEL_INVALID")
        proc.stdin.close()
        await proc.wait()
        if monitor.done():
            await monitor
        if not result or proc.returncode:
            raise failure("ENGINE_WORKER_FAILED")
    except (BrokenPipeError, ConnectionError, KeyError, ValueError, TypeError):
        raise failure("MODEL_CHANNEL_INVALID") from None
    finally:
        monitor.cancel()
        await asyncio.gather(monitor, return_exceptions=True)
        await terminate(proc)
    progress("verify", 96)
    files = {}
    total_bytes = 0
    expected = selection.count
    if type(result.get("source_pages")) is not int or result["source_pages"] != expected:
        raise failure("OUTPUT_COVERAGE_FAILED")
    if not isinstance(result.get("artifacts"), dict) or set(result["artifacts"]) != set(outputs):
        raise failure("OUTPUT_MISSING")
    for name, relative in result["artifacts"].items():
        if not isinstance(relative, str):
            raise failure("OUTPUT_INVALID")
        path = job / relative
        if (
            Path(relative).is_absolute()
            or ".." in Path(relative).parts
            or path.is_symlink()
            or not path.is_file()
            or path.stat().st_nlink != 1
            or not path.resolve().is_relative_to((job / "output").absolute())
        ):
            raise failure("OUTPUT_INVALID")
        total_bytes += path.stat().st_size
        if total_bytes > settings.max_task_output_bytes:
            raise failure("OUTPUT_TOO_LARGE")
        try:
            await sandbox.inspect(path, "output", expected=expected)
        except ServiceError:
            raise failure("OUTPUT_INVALID") from None
        files[name] = path
    if gateway is None:
        return files, {"parsed_pages": expected}
    if not isinstance(result.get("metrics"), dict):
        raise failure("OUTPUT_INVALID")
    return files, quality(result["metrics"], selection.first - 1, expected).model_dump()
