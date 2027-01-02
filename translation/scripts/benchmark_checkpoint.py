"""Local public-study history. No client IDs, paths, request bodies, headers or keys."""

import hashlib
import json
from pathlib import Path

from scisvc.provider.budget import CompletionUsage
from scisvc.renderer import PURPOSES, SavedCompletions
from scripts.test_support import PUBLIC_PAPERS

PUBLIC_SAMPLES = {sample["sha256"] for sample in PUBLIC_PAPERS.values()}
DISPATCH_REPORT = "usage-by-purpose.json"
# Historical bills and settled replies may include retired request types.
# Neither a worker nor the live usage observer can issue them.
RECORDED_PURPOSES = PURPOSES | {"marker_repair"}


def _replace(output: Path, data: dict) -> None:
    tmp = output.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(output)


def _measure(checksum: str, output: Path):
    """Count only this run's metered dispatches, even when calls overlap."""
    purposes = {}
    report = dict(source_sha256=checksum, purposes=purposes)
    _replace(output, report)

    def observe(purpose: str, seconds: float, usage: CompletionUsage | None, length_stop: bool):
        if purpose not in PURPOSES:
            raise ValueError("Invalid public study purpose")
        row = purposes.setdefault(
            purpose,
            dict(
                model_requests=0,
                unreported_requests=0,
                prompt_tokens=None,
                completion_tokens=None,
                max_request_tokens=None,
                length_stops=0,
                dispatch_ms=0,
                longest_ms=0,
            ),
        )
        duration = round(seconds * 1000)
        row["dispatch_ms"] += duration
        row["longest_ms"] = max(row["longest_ms"], duration)
        row["model_requests"] += 1
        row["length_stops"] += int(length_stop)
        row["unreported_requests"] += int(usage is None or usage.total_tokens is None)
        if usage:
            # Peak of *paired* counters. Maxima from two different
            # requests would overstate the context actually needed.
            if usage.total_tokens is not None:
                row["max_request_tokens"] = max(row["max_request_tokens"] or 0, usage.total_tokens)
            for key in ("prompt_tokens", "completion_tokens"):
                if (value := getattr(usage, key)) is not None:
                    row[key] = (row[key] or 0) + value
        try:
            _replace(output, report)
        except OSError:
            # A measurement failure must not discard a settled reply. Check
            # the terminal file against the task receipt after saving the PDF.
            pass

    return observe


def check_usage(output: Path, checksum: str, usage: dict) -> None:
    report = json.loads((output / DISPATCH_REPORT).read_bytes())
    rows = report["purposes"]
    if report["source_sha256"] != checksum or not rows.keys() <= RECORDED_PURPOSES:
        raise ValueError("Unexpected dispatch report")
    for key in ("model_requests", "unreported_requests", "prompt_tokens", "completion_tokens"):
        values = [row[key] for row in rows.values() if row[key] is not None]
        total = sum(values) if values or key.endswith("_requests") else None
        if usage[key] != total:
            raise ValueError(f"Dispatch report disagrees with the task receipt for {key}")


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprint(data: dict) -> str:
    encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def receipt(sample: dict, artifact: Path) -> dict:
    receipt = json.loads((artifact / "paper.json").read_bytes())
    if (
        not isinstance(receipt, dict)
        or receipt.get("status") != "succeeded"
        or receipt.get("pages") != sample["pages"]
        or receipt.get("source_pages") != sample["source_pages"]
        or receipt.get("source_sha256") != sample["sha256"]
    ):
        raise ValueError("Expected a complete evaluation of this public paper and page range")
    return receipt


def read(checksum: str, file: Path, *, resume: bool = False) -> SavedCompletions:
    history = json.loads(file.read_bytes())
    if isinstance(history, dict) and (resume or "sha256" in history):
        expected = history.pop("sha256", None)
        if expected != fingerprint(history):
            raise ValueError("Damaged public benchmark checkpoint")
    completed = history.get("completed") if isinstance(history, dict) else None
    if (
        not isinstance(completed, dict)
        or not completed.keys() <= RECORDED_PURPOSES
        or any(type(n) is not int or n < 1 for n in completed.values())
        or checksum not in PUBLIC_SAMPLES
        or history.get("source_sha256") != checksum
    ):
        raise ValueError("Invalid public benchmark checkpoint")
    memory = SavedCompletions.from_checkpoint(
        checksum, history.get("replies"), sum(completed.values())
    )
    memory.by_kind.update(completed)
    return memory


def record_benchmark(manager, checksum: str, output: Path, previous: Path | None = None):
    """Reuse the cloud resume protocol. TaskManager verifies the upload before inference."""
    if checksum not in PUBLIC_SAMPLES:
        raise ValueError("Unknown benchmark document")
    submit = manager.submit
    memory = (
        read(checksum, previous, resume=True) if previous else SavedCompletions(checksum, {}, {})
    )

    def save(replies):
        data = dict(source_sha256=checksum, completed=memory.by_kind, replies=replies)
        data["sha256"] = fingerprint(data)
        _replace(output, data)

    memory.observe_dispatch = _measure(checksum, output.with_name(DISPATCH_REPORT))
    if previous:
        save(memory.previous)
    memory.persist = save

    async def record(owner, key, request, credential):
        session = memory if request.kind == "pdf" else None
        return await submit(owner, key, request, credential, memory=session)

    manager.submit = record
