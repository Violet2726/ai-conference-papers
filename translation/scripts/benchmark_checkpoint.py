"""Local public-study history. No client IDs, paths, request bodies, headers or keys."""

import hashlib
import json
from pathlib import Path

from scisvc.renderer import PURPOSES, SavedCompletions
from scripts.test_support import PUBLIC_PAPERS

PUBLIC_SAMPLES = {sample["sha256"] for sample in PUBLIC_PAPERS.values()}


def fingerprint(data: dict) -> str:
    encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def read(checksum: str, file: Path, *, resume: bool = False) -> SavedCompletions:
    history = json.loads(file.read_bytes())
    if isinstance(history, dict) and (resume or "sha256" in history):
        expected = history.pop("sha256", None)
        if expected != fingerprint(history):
            raise ValueError("Damaged public benchmark checkpoint")
    completed = history.get("completed") if isinstance(history, dict) else None
    if (
        not isinstance(completed, dict)
        or not completed.keys() <= PURPOSES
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
        tmp = output.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False))
        tmp.replace(output)

    if previous:
        save(memory.previous)
    memory.persist = save

    async def record(owner, key, request, credential):
        session = memory if request.kind == "pdf" else None
        return await submit(owner, key, request, credential, memory=session)

    manager.submit = record
