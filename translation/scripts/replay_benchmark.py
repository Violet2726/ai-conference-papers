"""Rebuild both public editions offline through the real worker. Never call a provider."""

import argparse
import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

from scisvc.config import Settings
from scisvc.renderer import PageSelection, SavedCompletions, render
from scisvc.sandbox import Sandbox
from scripts import benchmark_checkpoint
from scripts.edition_checks import compare_editions, editions_match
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
    benchmark_checkpoint.receipt(sample, artifact)
    return benchmark_checkpoint.read(sample["sha256"], artifact / "checkpoint.json")


async def replay(args):
    sample = PUBLIC_PAPERS[args.paper]
    checkpoint = args.artifact / "checkpoint.json"
    checksum = benchmark_checkpoint.file_digest(checkpoint)
    memory = recorded(sample, args.artifact)
    if benchmark_checkpoint.file_digest(checkpoint) != checksum:
        raise ValueError("Checkpoint changed while reading")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        job = root / "work"
        job.mkdir()
        source = job / "source.pdf"
        shutil.copyfile(args.pdf, source)
        if benchmark_checkpoint.file_digest(source) != sample["sha256"]:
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
            checkpoint_sha256=checksum,
            pdf_sha256={
                kind: benchmark_checkpoint.file_digest(file) for kind, file in files.items()
            },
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
        if not editions_match(report["page_checks"], requested, quality):
            raise SystemExit("Edition parity check failed. Inspect replay.json and both PDFs.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paper", choices=PUBLIC_PAPERS, required=True)
    for name in ("pdf", "artifact", "assets", "bwrap", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    asyncio.run(replay(parser.parse_args()))
