"""The public diagnosis path cannot start inference, even on a partial checkpoint."""

import json

import pytest
from scripts.replay_benchmark import ReplayOnly, recorded
from scripts.test_support import PUBLIC_PAPERS

from scisvc.renderer import _complete


def test_replay_requires_the_right_paper_range_and_complete_record(tmp_path):
    sample = PUBLIC_PAPERS["range"]
    receipt = dict(
        status="succeeded",
        source_sha256=sample["sha256"],
        source_pages=sample["source_pages"],
        pages=sample["pages"],
    )
    history = dict(
        source_sha256=sample["sha256"], completed={"glossary": 1}, replies={"b" * 64: "[]"}
    )
    (tmp_path / "paper.json").write_text(json.dumps(receipt))
    checkpoint = tmp_path / "checkpoint.json"
    checkpoint.write_text(json.dumps(history))
    assert recorded(sample, tmp_path).previous == history["replies"]
    with pytest.raises(ValueError):
        recorded({**sample, "pages": "all"}, tmp_path)
    for change in [
        dict(source_sha256="a" * 64),
        dict(replies={}),
        dict(completed={"glossary": 2}),
        dict(replies={"not-a-digest": "[]"}),
    ]:
        checkpoint.write_text(json.dumps({**history, **change}))
        with pytest.raises(ValueError):
            recorded(sample, tmp_path)


async def test_an_unrecorded_request_fails_before_inference():
    gateway = ReplayOnly()
    event = dict(
        number=1,
        request_kind="paragraph_batch",
        json_mode=True,
        messages=[{"role": "user", "content": "A new prompt"}],
    )
    with pytest.raises(RuntimeError, match="No matching paragraph_batch"):
        await _complete(gateway, event, 1)
    assert gateway.count == 0
