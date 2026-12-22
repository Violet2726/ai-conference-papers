"""Generate the staged files and their quality report. Publication belongs to the task owner."""

import asyncio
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
from scisvc.renderer import PageSelection, render
from scisvc.sandbox import Sandbox, failure


def _summary(
    provider: ProviderInput, budget: RequestBudget, source: TextSource
) -> tuple[bytes, dict]:
    with ModelGateway(provider, budget) as gateway:
        title, abstract, _ = translate_summary(gateway, source.title, source.abstract)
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
    notify: Callable[[str, float], None],
) -> tuple[dict[str, Path], dict]:
    if isinstance(request, SummaryRequest):
        data, report = await asyncio.to_thread(_summary, provider, budget, request.source)
        path = work / "text.json"
        path.write_bytes(data)
        return {"text": path}, report
    if selection is None:
        raise failure("PAGE_RANGE_OUT_OF_BOUNDS")

    # Progress starts at 1% when the job leaves the queue. A renderer can
    # repeat a value or restart its counter for the next document part.
    last = 1.0

    def progress(stage: str, percent: float) -> None:
        nonlocal last
        value = round(percent, 1)
        if value > last:
            last = value
            notify(stage, value)

    with ModelGateway(provider, budget) as gateway:
        return await render(sandbox, work, request.outputs, gateway, progress, selection)
