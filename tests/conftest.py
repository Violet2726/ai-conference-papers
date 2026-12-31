import json
from pathlib import Path

import pytest

from paperdata.pipeline import stats
from paperdata.pipeline.acquire.text import paper_record


def make_record(**overrides) -> dict:
    fields = dict(
        id="iclr-2025-AbCdEfGhIj",
        venue="ICLR",
        year=2025,
        title="Language Agents with Long-Term Memory",
        authors=["Ada Lovelace", "Alan Turing"],
        abstract="We study agents that remember past interactions.",
        track="Main",
        topic="Deep Learning->Large Language Models",
        presentation="Poster",
        url="https://openreview.net/forum?id=AbCdEfGhIj",
        pdf_url="https://openreview.net/pdf?id=AbCdEfGhIj",
        doi=None,
        openreview_id="AbCdEfGhIj",
    )
    fields.update(overrides)
    return paper_record(**fields)


SAMPLE = [
    make_record(),
    make_record(
        id="iclr-2025-ZzYyXxWwVv",
        title="Diffusion Models for Protein Design",
        abstract="A generative model for proteins; agents are not involved.",
        presentation="Oral",
        topic="Applications->Chemistry and Drug Discovery",
        openreview_id="ZzYyXxWwVv",
        url="https://openreview.net/forum?id=ZzYyXxWwVv",
        pdf_url="https://openreview.net/pdf?id=ZzYyXxWwVv",
    ),
    make_record(
        id="acl-2024-long.7",
        venue="ACL",
        year=2024,
        title="Tool Use Agents for Question Answering",
        authors=["Grace Hopper"],
        abstract="Agents call external tools.",
        track="Long",
        topic=None,
        presentation=None,
        url="https://aclanthology.org/2024.acl-long.7/",
        pdf_url="https://aclanthology.org/2024.acl-long.7.pdf",
        doi="10.18653/v1/2024.acl-long.7",
        openreview_id=None,
    ),
    make_record(
        id="aaai-2024-30001",
        venue="AAAI",
        year=2024,
        title="Planning Under Uncertainty",
        authors=["Judea Pearl"],
        abstract=None,
        track="Main",
        topic="Reasoning under Uncertainty",
        presentation=None,
        url="https://ojs.aaai.org/index.php/AAAI/article/view/30001",
        pdf_url=None,
        doi="10.1609/aaai.v38i1.30001",
        openreview_id=None,
    ),
]


def write_dataset(root: Path, records) -> Path:
    from paperdata.pipeline.dataset import VENUES
    from paperdata.pipeline.schema import sort_key

    groups = {}
    for record in records:
        slug = next(s for s, name in VENUES.items() if name == record["venue"])
        groups.setdefault((slug, record["year"]), []).append(record)
    for (slug, year), items in groups.items():
        path = root / "papers" / slug / f"{year}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="\n") as fh:
            for record in sorted(items, key=sort_key):
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    stats.write_manifest(root, stats.compute_manifest(root))
    return root


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    root = write_dataset(tmp_path / "data", SAMPLE)
    monkeypatch.setenv("CONFPAPERS_DATA", str(root))
    monkeypatch.setenv("CONFPAPERS_CACHE", str(tmp_path / "cache"))
    return root
