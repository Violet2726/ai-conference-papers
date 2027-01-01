"""Validated renderer IPC. The API owns the single metered model gateway."""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from scisvc.channel import PART_PAGES
from scisvc.database import encode, sha
from scisvc.errors import ServiceError
from scisvc.models import QualityReview
from scisvc.provider.gateway import DispatchObserver, ModelGateway
from scisvc.quality.report import quality_review_from_metrics
from scisvc.sandbox import Sandbox, failure, terminate

PURPOSES = frozenset(
    {
        "glossary",
        "paragraph_batch",
        "title_fragment",
        "paragraph_fallback",
        "paragraph_repair",
        "paragraph_continuation",
        "paragraph_sentence_repair",
        "paragraph_short_line_repair",
    }
)


# An explicit length stop on the optional glossary is a settled dispatch.
# Save its outcome, never the partial text. The marker cannot be a valid
# glossary (an object with a single "terms" array). Prose cannot use this path.
_NO_GLOSSARY = encode({"error": "MODEL_OUTPUT_TRUNCATED"})


@dataclass
class SavedCompletions:
    """Only completed replies or a glossary length stop, never the request or key.

    Keep replay separate from new entries. An engine repair within this run
    must never get an earlier bad answer in a loop. All responses, including
    a replay, still run through the translation and document quality gates.
    """

    source_sha256: str | None
    previous: dict[str, str]
    saved: dict[str, str]
    glossary_part: int = 0
    pause_at: float | None = None
    persist: Callable[[dict[str, str]], None] | None = None
    occurrences: dict[str, int] = field(default_factory=dict)
    fresh: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)
    phase_seconds: dict[str, float] = field(default_factory=dict)
    phase: str = "preflight"
    since: float = field(default_factory=time.monotonic)

    reserved: tuple[int, int] = (0, 0)
    observe_dispatch: DispatchObserver | None = None

    @classmethod
    def from_checkpoint(cls, source_sha256: str, rows: object, count: int) -> SavedCompletions:
        """Accept only a complete set of nonempty replies keyed by request digest."""
        if (
            not isinstance(rows, dict)
            or not rows
            or type(count) is not int
            or len(rows) != count
            or not all(
                isinstance(k, str)
                and re.fullmatch("[a-f0-9]{64}", k)
                and isinstance(v, str)
                and v.strip()
                for k, v in rows.items()
            )
        ):
            raise ValueError("Incomplete response checkpoint")
        return cls(source_sha256, rows, {})

    def stage(self, name: str):
        now = time.monotonic()
        self.phase_seconds[self.phase] = self.phase_seconds.get(self.phase, 0.0) + now - self.since
        self.since = now
        self.phase = name

    def metrics(self) -> dict:
        self.stage(self.phase)
        return {
            "completed": dict(self.by_kind),
            "seconds": {k: round(v, 2) for k, v in self.phase_seconds.items()},
        }

    def entry(self, digest: str) -> str:
        # Repeating the same request can be a deliberate second attempt at a
        # malformed answer. Preserve each response at its original occurrence.
        occurrence = self.occurrences.get(digest, 0)
        self.occurrences[digest] = occurrence + 1
        return sha(encode([digest, occurrence]))

    def checkpoint(self) -> dict[str, str]:
        return {**self.previous, **self.saved}


async def _complete(
    gateway: ModelGateway, event: dict, number: int, memory: SavedCompletions | None = None
) -> dict:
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
    if memory is not None:
        # BabelDOC may collect terminology excerpts in a different order
        # across runs. Restore the glossary for the same verified document
        # part; DocumentGlossary rechecks every term against the current
        # text. Prose always requires an exact, context-inclusive match.
        if purpose == "glossary":
            memory.glossary_part += 1
            digest = sha(encode([purpose, memory.glossary_part, messages[0], event["json_mode"]]))
        else:
            digest = sha(encode([purpose, event["json_mode"], messages]))
        digest = memory.entry(digest)
        cached = memory.previous.pop(digest, None)
        if cached is not None:
            memory.saved[digest] = cached
            gateway.budget.reused()
            if purpose == "glossary" and cached == _NO_GLOSSARY:
                return dict(number=number, error="MODEL_OUTPUT_TRUNCATED")
            return dict(number=number, content=cached, input=0, output=0)
        if number == 1 and memory.previous:
            # Do not silently convert an incompatible continuation into a
            # fully billed run.
            raise failure("RESUME_MISMATCH")
        if memory.pause_at is not None and time.monotonic() >= memory.pause_at:
            # Only the boundary BEFORE a new remote call permits an automatic
            # continuation. A timeout during a POST never reaches this branch.
            raise failure("CHECKPOINT_READY" if memory.fresh else "TASK_TIMEOUT")
    try:
        content, usage = await gateway.complete(
            messages, request_kind=purpose, json_mode=event["json_mode"]
        )
        reply = dict(
            number=number,
            content=content,
            input=usage.prompt_tokens,
            output=usage.completion_tokens,
        )
    except ServiceError as error:
        if purpose != "glossary" or error.code != "MODEL_OUTPUT_TRUNCATED":
            raise
        content = _NO_GLOSSARY
        reply = dict(number=number, error=error.code)
    if memory is not None:
        memory.by_kind[purpose] = memory.by_kind.get(purpose, 0) + 1
        memory.saved[digest] = content
        memory.fresh += 1
        memory.reserved = gateway.budget.reserved_tokens
        if memory.persist:
            memory.persist(memory.checkpoint())
    return reply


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
    reference_prefix: int = 0
    incomplete_link_pages: tuple[int, ...] = ()

    @property
    def count(self) -> int:
        return self.last - self.first + 1


def part_progress(event: dict, selection: PageSelection) -> tuple[float, dict]:
    """Use the actual pages of each part. The last part can be just one page."""
    index = event.get("part")
    if index is None:
        return min(94.0, float(event.get("percent", 0))), {}
    if type(index) is not int or not 1 <= index <= (selection.count + PART_PAGES - 1) // PART_PAGES:
        raise failure("MODEL_CHANNEL_INVALID")
    offset = (index - 1) * PART_PAGES
    pages = min(PART_PAGES, selection.count - offset)
    done = offset + pages * min(100.0, max(0.0, float(event["percent"]))) / 100
    detail = {
        "part_first": selection.first + offset,
        "part_last": selection.first + offset + pages - 1,
        "page_count": selection.count,
    }
    n, total = event.get("blocks_done"), event.get("blocks_total")
    if type(n) is int and type(total) is int and 0 <= n <= total and total > 0:
        detail.update(blocks_done=n, blocks_total=total)
    return 2 + 92 * done / selection.count, detail


async def _reply(inflight: list[asyncio.Task], writer):
    """Release a finished slot immediately. An error drains all paid work."""
    if not any(task.done() for task in inflight):
        await asyncio.wait(inflight, return_when=asyncio.FIRST_COMPLETED)
    head = next(task for task in inflight if task.done())
    inflight.remove(head)
    try:
        answer = await head
    except ServiceError as error:
        # Responses are persisted before the worker is told to pause.
        # A clean pause must never hide a provider call with an unknown outcome.
        rest = await asyncio.gather(*inflight, return_exceptions=True)
        inflight.clear()
        for exc in rest:
            if not isinstance(exc, BaseException):
                continue
            if not isinstance(exc, ServiceError) or exc.code.startswith("PROVIDER_"):
                raise exc from None
            if error.code == "CHECKPOINT_READY":
                error = exc
        raise error
    writer.write(encode(answer).encode() + b"\n")
    await writer.drain()


async def render(
    sandbox: Sandbox,
    job: Path,
    outputs: list[str],
    gateway: ModelGateway | None,
    progress: Callable[..., None],
    selection: PageSelection,
    memory: SavedCompletions | None = None,
) -> tuple[dict[str, Path], dict]:
    settings = sandbox.settings
    # Bound paid work in flight independently of the renderer pool. Terms
    # are built under one glossary lock before dependent batches can run.
    parallelism = min(4, gateway.provider.max_parallel_requests) if gateway else 1
    payload = dict(
        parallelism=parallelism,
        job_dir="/job",
        max_pdf_bytes=settings.max_pdf_bytes,
        max_pdf_pages=settings.max_pdf_pages,
        max_output_bytes=settings.max_task_output_bytes,
        outputs=outputs,
        parse_only=gateway is None,
        reference_prefix=selection.reference_prefix,
        incomplete_link_pages=selection.incomplete_link_pages,
    )
    proc = await sandbox.process(job, "worker")
    monitor = asyncio.create_task(sandbox.monitor(proc, job))
    result = None
    last = 2.0
    inflight: list[asyncio.Task] = []
    reader = None
    detail = {}

    def notify(stage, percent, extra=None):
        if memory is not None:
            memory.stage(stage)
        progress(stage, percent, extra or {})

    try:
        if not proc.stdin or not proc.stdout:
            raise failure("ENGINE_WORKER_FAILED")
        proc.stdin.write(encode(payload).encode() + b"\n")
        await proc.stdin.drain()
        number = 0
        while True:
            if reader is None:
                reader = asyncio.create_task(proc.stdout.readline())
            if inflight:
                waiting = [monitor, *inflight]
                if len(inflight) < parallelism:
                    waiting.append(reader)
                ready, _ = await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
                if monitor in ready:
                    await monitor
                if any(call in ready for call in inflight):
                    await _reply(inflight, proc.stdin)
                    continue
            raw = await reader
            reader = None
            if not raw:
                break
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
                    notify("translate", last, detail)
                    inflight.append(asyncio.create_task(_complete(gateway, event, number, memory)))
                case "progress":
                    percent, detail = part_progress(event, selection)
                    if math.isfinite(percent):
                        stage = event.get("stage")
                        if stage not in ("parse", "translate", "render", "verify"):
                            stage = "render"
                        last = max(last, min(94.0, percent))
                        notify(stage, last, detail)
                case "preflight":
                    notify("parse", 2)
                case "failed":
                    raise failure(event["code"])
                case "complete":
                    if inflight:
                        raise failure("MODEL_CHANNEL_INVALID")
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
        if reader is not None:
            reader.cancel()
            inflight.append(reader)
        for task in inflight:
            task.cancel()
        monitor.cancel()
        await asyncio.gather(*inflight, monitor, return_exceptions=True)
        await terminate(proc)
    notify("verify", 96)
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
