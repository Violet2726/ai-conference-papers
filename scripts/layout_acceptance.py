"""Run the isolated renderer on pinned local public papers. Never connect a model."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import shutil
import tempfile
import time
from pathlib import Path

import psutil
import pymupdf

from scisvc.config import Settings
from scisvc.renderer import PageSelection, render
from scisvc.sandbox import Sandbox, folder_size

# Each input must be obtained separately. A PDF is never a package dependency.
PUBLIC = {
    "icml-2025-x5RQnF7Vw9": (
        "1534e26ef8f2c9b04313976971c1a208be792252891868792204b724af99f04a",
        "https://proceedings.mlr.press/v267/pituk25a.html",
    ),
    "acl-2023-short.133": (
        "d4e9e7ebb223af1fcdb4933e9a177e62a304647576984bcba6615bd6212b2358",
        "https://aclanthology.org/2023.acl-short.133/",
    ),
}


async def profile(root: Path, peaks: dict):
    process = psutil.Process()
    while True:
        rss = 0
        children = process.children(recursive=True)
        for child in [process, *children]:
            try:
                rss += child.memory_info().rss
            except psutil.NoSuchProcess:
                pass
        peaks["rss_sum_bytes"] = max(peaks["rss_sum_bytes"], rss)
        peaks["processes"] = max(peaks["processes"], 1 + len(children))
        peaks["workspace_bytes"] = max(peaks["workspace_bytes"], folder_size(root, 10**12))
        await asyncio.sleep(0.2)


def inspect_pages(file: Path) -> list[dict]:
    # Only pinned public fixtures and isolated, independently reopened outputs enter this check.
    records = []
    with pymupdf.open(file) as doc:
        assert not doc.is_encrypted and not doc.is_repaired and doc.is_pdf
        for page in doc:
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(1, 1), colorspace=pymupdf.csGRAY)
            assert pixmap.width > 100 and pixmap.height > 100
            links = page.get_links()
            records.append(
                dict(
                    text_characters=len(page.get_text()),
                    width=pixmap.width,
                    height=pixmap.height,
                    links=len(links),
                    ink_fraction=round(1 - pixmap.samples.count(255) / len(pixmap.samples), 5),
                    external_links=sum(link.get("kind") == pymupdf.LINK_URI for link in links),
                    invalid_internal_links=sum(
                        not 0 <= link["page"] < len(doc)
                        for link in links
                        if link.get("kind") == pymupdf.LINK_GOTO
                    ),
                )
            )
    assert all(p["ink_fraction"] > 0.001 and p["invalid_internal_links"] == 0 for p in records)
    return records


async def run(args):
    results = []
    with tempfile.TemporaryDirectory(prefix="scisvc-check-") as tmp:
        root = Path(tmp)
        settings = Settings(
            _env_file=None,
            data_dir=root,
            providers=[],
            assets_dir=args.assets,
            bwrap_path=args.bwrap,
            pdf_enabled=True,
            catalog_dir=None,
            snapshot=None,
        )
        settings.intake_root.mkdir(mode=0o700)
        sandbox = Sandbox(settings)
        if not await sandbox.probe():
            raise SystemExit(f"PDF engine not ready ({sandbox.state})")
        args.output.mkdir(parents=True, exist_ok=True)
        for pid, (digest, url) in PUBLIC.items():
            src = args.sources / f"{pid}.pdf"
            with src.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                    raise ValueError(f"Wrong source file for {pid}")
            with tempfile.TemporaryDirectory(dir=root) as case:
                job = Path(case)
                source = job / "source.pdf"
                shutil.copyfile(src, source)
                started = time.monotonic()
                info = await sandbox.inspect(source, "extract", first=args.first, last=args.last)
                preflight = time.monotonic() - started
                sel = PageSelection(
                    args.first,
                    args.last,
                    info.get("starts_in_references", False),
                    info.get("references_only", False),
                    tuple(info["incomplete_link_pages"]),
                )
                peaks = dict(rss_sum_bytes=0, processes=0, workspace_bytes=0)
                sampler = asyncio.create_task(profile(job, peaks))
                try:
                    async with asyncio.timeout(360):
                        outputs, details = await render(
                            sandbox, job, ["monolingual", "bilingual"], None, lambda *_: None, sel
                        )
                finally:
                    sampler.cancel()
                    await asyncio.gather(sampler, return_exceptions=True)
                assert details["parsed_pages"] == sel.count
                result = dict(
                    paper_id=pid,
                    source_url=url,
                    source_sha256=digest,
                    source_pages=info["pages"],
                    selected=[args.first, args.last],
                    incomplete_link_pages=sel.incomplete_link_pages,
                    preflight_s=round(preflight, 3),
                    total_s=round(time.monotonic() - started, 3),
                    peak=peaks,
                    outputs={},
                )
                for kind, path in {"selection": source, **outputs}.items():
                    target = args.output / f"{pid}-{kind}.pdf"
                    with target.open("xb") as out, path.open("rb") as stream:
                        shutil.copyfileobj(stream, out)
                    pages = inspect_pages(target)
                    assert len(pages) == sel.count
                    result["outputs"][kind] = pages
                results.append(result)
    return dict(
        scope="pinned publications, parse and render only, no model or semantic checks",
        peak_scope="summed process RSS, including shared pages, sampled every 200 ms",
        cases=results,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--bwrap", type=Path)
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--last", type=int, default=2)
    print(json.dumps(asyncio.run(run(parser.parse_args())), indent=2))
