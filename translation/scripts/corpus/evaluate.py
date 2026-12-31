"""Inspect known generated examples only. Never open a user's artifact in the test driver."""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf

from scripts.corpus.specimens import HEADINGS, Specimen


def _pairs(text: str, anchors: list[tuple[str, str]]) -> dict:
    """Require a per-page one-to-one pairing of the passage's number and its Chinese cue."""
    # Chinese words may span lines, but whitespace between separate
    # numbers is significant. Joining margin numbers 51, 52 and 53 would
    # otherwise manufacture a second occurrence of the value 1525.
    patterns = []
    for number, cue in anchors:
        patterns.append(rf"(?<!\d){re.escape(number)}(?!\d)")
        patterns.append(r"\s*".join(map(re.escape, cue)))
    found = [re.sub(r"\s+", "", m.group()) for m in re.finditer("|".join(patterns), text)]
    # In these author-written passages the number precedes the cue, except
    # for the control-group sentence. Either order is accepted. Original and
    # translated columns on a bilingual page are evaluated separately.
    matches = []
    for pos in range(0, len(found) - 1, 2):
        left, right = found[pos : pos + 2]
        matches.append((left, right) if left.isdigit() else (right, left))
    expected = set(anchors)
    missing = sorted(expected - set(matches))
    return dict(
        paired=len(expected) - len(missing),
        missing=[num for num, _ in missing],
        unexpected_or_repeated=len(found) - 2 * (len(expected) - len(missing)),
    )


def inspect(data: bytes, specimen: Specimen, kind: str) -> dict:
    pages = []
    bilingual = kind == "bilingual"
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.is_encrypted or doc.is_repaired or doc.page_count != len(specimen.anchors):
            return {"valid": False, "pages": pages}
        outline = [entry[2] for entry in doc.get_toc()]
        for index, page in enumerate(doc):
            rect = page.rect
            target = pymupdf.Rect(rect)
            source_intact = None
            anchors = specimen.anchors[index]
            if bilingual:
                target.x0 = rect.width / 2
                original = page.get_text(clip=pymupdf.Rect(0, 0, rect.width / 2, rect.height))
                source_intact = all(original.count(num) == 1 for num, _ in anchors)
            text = page.get_text(clip=target)
            row = _pairs(text, anchors)
            row.update(
                links=len(page.get_links()),
                original_numbers=source_intact,
                searchable=any(page.search_for(anchor[:2], clip=target) for _, anchor in anchors),
                replacements=text.count("\ufffd"),
            )
            pages.append(row)
    has_links = specimen.family in {"letter", "working-paper", "methods", "case-study", "monograph"}
    ok = outline == list(range(1, 1 + len(pages))) and all(
        (not has_links or p["links"] > 0)
        and p["paired"] == len(a)
        and not p["unexpected_or_repeated"]
        and p["searchable"]
        and p["original_numbers"] is not False
        and not p["replacements"]
        for p, a in zip(pages, specimen.anchors, strict=True)
    )
    return dict(valid=ok, pages=pages, outline=outline)


def assess(report: dict, specimen: Specimen, directory: Path) -> bool:
    if report["status"] != "succeeded":
        return False
    quality = report["quality"]
    report["files"] = {
        kind: inspect((directory / f"{kind}.pdf").read_bytes(), specimen, kind)
        for kind in report["outputs"]
    }
    expected_mapping = [{"source_page": p, "output_page": p} for p in range(1, 1 + len(HEADINGS))]
    coverage = quality["coverage"]
    return bool(
        set(report["files"]) == {"monolingual", "bilingual"}
        and all(x["valid"] for x in report["files"].values())
        and quality["page_mapping"] == expected_mapping
        and coverage["required"] == coverage["verified"]
        and coverage["required"] >= len(HEADINGS)
        and coverage["checked_pages"] == len(HEADINGS)
        and report["cleanup"]
        and report["replay_same_task"]
        and report["usage"]["model_requests"] == report["calls_observed"]
        and not report["unknown_sources"]
    )
