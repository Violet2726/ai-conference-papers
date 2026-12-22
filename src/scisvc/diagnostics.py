"""Local operator checks never open a model connection or read a user's paper."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from scisvc.catalog import PaperCatalog
from scisvc.config import Settings
from scisvc.errors import ServiceError
from scisvc.renderer import PageSelection, render
from scisvc.sandbox import Sandbox


async def _render_one_page(sandbox: Sandbox) -> None:
    import pymupdf

    with tempfile.TemporaryDirectory(
        dir=sandbox.settings.intake_root, prefix="scisvc-doctor-"
    ) as tmp:
        job = Path(tmp)
        with pymupdf.open() as sample:
            page = sample.new_page()
            page.insert_text(
                (72, 90), "An offline rendering check with no model calls.", fontsize=13
            )
            sample.save(job / "source.pdf")
        await sandbox.inspect(job / "source.pdf", "extract")
        await render(sandbox, job, ["monolingual"], None, lambda *_: None, PageSelection(1, 1))


async def doctor(settings: Settings, *, render_sample: bool = False) -> dict:
    sandbox = Sandbox(settings)
    catalog = PaperCatalog(settings)
    state = "absent"
    if settings.snapshot:
        try:
            await asyncio.to_thread(catalog.load)
            state = "verified"
        except ServiceError:
            state = "invalid"
    if settings.pdf_enabled:
        if settings.intake_root.is_symlink():
            raise RuntimeError("Invalid intake path")
        settings.intake_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    await sandbox.probe()
    result = {
        "providers": len(settings.providers),
        "pdf": sandbox.state,
        "catalog": state,
        "paper_source": catalog.enabled and sandbox.ready,
    }
    if render_sample:
        result["render"] = "unavailable"
        if sandbox.ready:
            try:
                async with asyncio.timeout(120):
                    await _render_one_page(sandbox)
                result["render"] = "passed"
            except ServiceError as exc:
                result["render"] = exc.code
            except TimeoutError:
                result["render"] = "TASK_TIMEOUT"
    return result
