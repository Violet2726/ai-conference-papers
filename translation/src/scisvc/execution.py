"""Generate the staged files and their quality report. Publication belongs to the task owner."""

from collections.abc import Callable
from pathlib import Path

from scisvc.database import encode
from scisvc.models import (
    QualityReview,
    QualityReviewReason,
    SummaryRequest,
    TextSource,
    TranslationRequest,
)
from scisvc.provider.budget import RequestBudget
from scisvc.provider.gateway import ModelGateway
from scisvc.provider.profile import ProviderInput
from scisvc.provider.summary import translate_summary
from scisvc.quality.claims import needs_claim_review
from scisvc.renderer import PageSelection, SavedCompletions, render
from scisvc.sandbox import Sandbox, failure


async def _summary(
    provider: ProviderInput, budget: RequestBudget, source: TextSource
) -> tuple[bytes, dict]:
    async with ModelGateway(provider, budget) as gateway:
        title, abstract, _ = await translate_summary(gateway, source.title, source.abstract)
    values = {"title": title, "abstract": abstract}
    flagged = [
        name for name, item in values.items() if needs_claim_review(getattr(source, name), item)
    ]
    count = 1 + int(bool(source.abstract))
    quality = QualityReview(
        level="review" if flagged else "checked",
        coverage={"required": count, "verified": count, "retained": 0},
        reasons=[QualityReviewReason(code="claim_direction", fields=flagged)] if flagged else [],
    )
    data = encode(dict(**values, source_language="en", target_language="zh-CN")).encode()
    return data, quality.model_dump()


async def generate(
    request: TranslationRequest,
    provider: ProviderInput,
    budget: RequestBudget,
    work: Path,
    sandbox: Sandbox,
    selection: PageSelection | None,
    notify: Callable[..., None],
    memory: SavedCompletions | None = None,
) -> tuple[dict[str, Path], dict]:
    if isinstance(request, SummaryRequest):
        data, report = await _summary(provider, budget, request.source)
        path = work / "text.json"
        path.write_bytes(data)
        return {"text": path}, report
    if selection is None:
        raise failure("PAGE_RANGE_OUT_OF_BOUNDS")

    # Progress starts at 1% when the job leaves the queue. A renderer can
    # repeat a value or restart its counter for the next document part.
    last = 1.0
    phase = "preflight"

    previous: dict = {}

    def progress(stage: str, percent: float, details: dict | None = None) -> None:
        nonlocal last, phase, previous
        value = max(last, round(percent, 1))
        if value > last or stage != phase or (details and details != previous):
            last, phase = value, stage
            previous = details or {}
            notify(stage, value, previous)

    async with ModelGateway(
        provider, budget, observe_dispatch=memory.observe_dispatch if memory else None
    ) as gateway:
        return await render(sandbox, work, request.outputs, gateway, progress, selection, memory)
