import pytest

pytest.importorskip("pymupdf")
from scisvc.preflight import matches_title


def test_first_page_identity_does_not_depend_on_selected_pages_or_punctuation():
    title = "Depth Anything: Unleashing the Power of Large-Scale Unlabeled Data"
    assert matches_title(
        title,
        "CVPR 2024\nDepth Anything — Unleashing the Power of Large-\nScale Unlabeled Data",
    )
    assert not matches_title(title, "Unrelated paper about training on large-scale unlabeled data")
    assert matches_title(
        "Strategic Decision Focused Learning", "STRATEGIC DECISION FOCUSED LEARNING"
    )
    assert not matches_title(
        "Strategic Decision Focused Learning",
        "How well can strategic learning be audited in one run?",
    )
    assert not matches_title("Models", "Probabilistic modelling of signals")
