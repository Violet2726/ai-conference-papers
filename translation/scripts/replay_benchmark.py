"""Rebuild both public editions offline through the real worker. Never call a provider."""

import argparse
import asyncio
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

from scisvc.config import Settings
from scisvc.renderer import PURPOSES, PageSelection, SavedCompletions, render
from scisvc.sandbox import Sandbox
from scripts.edition_checks import compare_editions
from scripts.live_acceptance import evaluate_pdf
from scripts.test_support import PUBLIC_PAPERS


class ReplayOnly:
    """Match the public benchmark's concurrency, with no endpoint or credentials."""

    provider = SimpleNamespace(max_parallel_requests=2)

    def __init__(self):
        self.budget = self
        self.count = 0

    def reused(self):
        self.count += 1

    async def complete(self, messages, *, request_kind, json_mode):
        raise RuntimeError(f"No matching {request_kind} response after {self.count} reuses")


def recorded(sample: dict, artifact: Path) -> SavedCompletions:
    receipt = json.loads((artifact / "paper.json").read_bytes())
    history = json.loads((artifact / "checkpoint.json").read_bytes())
    rows = history["replies"]
    completed = history["completed"]
    if (
        receipt["status"] != "succeeded"
        or receipt["pages"] != sample["pages"]
        or receipt["source_pages"] != sample["source_pages"]
        or receipt["source_sha256"] != sample["sha256"]
        or history["source_sha256"] != sample["sha256"]
        or not isinstance(rows, dict)
        or not rows
        or not isinstance(completed, dict)
        or not completed.keys() <= PURPOSES
        or any(type(n) is not int or n < 1 for n in completed.values())
        or sum(completed.values()) != len(rows)
        or not all(
            re.fullmatch("[0-9a-f]{64}", k) and isinstance(v, str) and v for k, v in rows.items()
        )
    ):
        raise ValueError("Expected a complete evaluation of this public paper and page range")
    return SavedCompletions(sample["sha256"], rows, {})


async def replay(args):
    sample = PUBLIC_PAPERS[args.paper]
    memory = recorded(sample, args.artifact)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        job = root / "work"
        job.mkdir()
        source = job / "source.pdf"
        shutil.copyfile(args.pdf, source)
        with source.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sample["sha256"]:
                raise ValueError("PDF does not match the pinned publication")
        settings = Settings(
            _env_file=None,
            providers=[],
            data_dir=root,
            pdf_enabled=True,
            assets_dir=args.assets,
            bwrap_path=args.bwrap,
        )
        settings.intake_root.mkdir(mode=0o700)
        sandbox = Sandbox(settings)
        if not await sandbox.probe():
            raise RuntimeError(f"Engine unavailable ({sandbox.state})")
        scope = {} if sample["pages"] == "all" else sample["pages"]
        details = await sandbox.inspect(source, "extract", **scope)
        selection = PageSelection(
            scope.get("first", 1),
            scope.get("last", sample["source_pages"]),
            details["reference_prefix"],
            tuple(details["incomplete_link_pages"]),
        )
        gateway = ReplayOnly()
        files, quality = await render(
            sandbox, job, ["monolingual", "bilingual"], gateway, lambda *_: None, selection, memory
        )
        if not gateway.count or memory.fresh:
            raise RuntimeError("Expected only recorded responses")
        requested = range(selection.first, selection.last + 1)
        report = dict(
            mode="offline-replay",
            paper=sample["paper"],
            source_sha256=sample["sha256"],
            reused=gateway.count,
            unused=len(memory.previous),
            quality=quality,
            page_checks=compare_editions(
                args.pdf, files["monolingual"], files["bilingual"], selection.first
            ),
            outputs={
                kind: evaluate_pdf(file.read_bytes(), quality, requested, kind)
                for kind, file in files.items()
            },
        )
        args.output.mkdir(parents=True)
        for kind, path in files.items():
            shutil.copyfile(path, args.output / f"replay-{kind}.pdf")
        shutil.copyfile(args.artifact / "SOURCES.txt", args.output / "SOURCES.txt")
        (args.output / "replay.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paper", choices=PUBLIC_PAPERS, required=True)
    for name in ("pdf", "artifact", "assets", "bwrap", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    asyncio.run(replay(parser.parse_args()))
