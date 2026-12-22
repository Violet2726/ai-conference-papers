"""Explicit review cues must not be presented as a semantic certification."""

import pytest

from scisvc.quality.claims import needs_claim_review
from scisvc.renderer import quality


@pytest.mark.parametrize(
    ("source", "good", "suspect"),
    [
        (
            "Our finding does not prove causality.",
            "该发现并未证明因果关系。",
            "该发现证明了因果关系。",
        ),
        (
            "This association doesn’t imply causality.",
            "这种关联不能说明因果关系。",
            "这种关联说明了因果关系。",
        ),
        (
            "The trial provides no evidence of a causal effect.",
            "这项试验没有提供因果效应的证据。",
            "试验结果证明存在因果效应。",
        ),
        ("The rate fell by 0.5%.", "比率降低了 0.5%。", "比率上升了 0.5%。"),
        ("We observed an increase in recall.", "我们观察到召回率提高。", "我们观察到召回率降低。"),
        ("We need at least 40 samples.", "我们至少需要 40 个样本。", "我们至多需要 40 个样本。"),
        ("The score was at most 4.5.", "得分不超过 4.5。", "得分至少有 4.5。"),
        (
            "Results might improve with more data.",
            "加入更多数据可能改善结果。",
            "更多数据必然改善结果。",
        ),
        ("Loss rose. Quality fell.", "损失上升。质量下降。", "损失下降。质量上升。"),
    ],
)
def test_review_cues(source, good, suspect):
    assert not needs_claim_review(source, good)
    assert needs_claim_review(source, suspect)


@pytest.mark.parametrize(
    ("source", "translated"),
    [
        ("Lower loss and higher recall are desirable.", "较高的召回率和较低的损失都是可取的。"),
        ("The method did not increase the error.", "该方法没有提高误差。"),
        ("The lower bound increases.", "下界上升。"),
        ("The value may increase.", "这一数值可能会上升。"),
        ("No evidence of causality was found.", "没有发现因果关系的证据。"),
        ("The reduction in loss did not prove a causal effect.", "损失降低并不能证明因果效应。"),
        ("Graph Representation Learning", "图表示学习"),
    ],
)
def test_ambiguous_comparisons_abstain(source, translated):
    assert not needs_claim_review(source, translated)


def test_claim_review_uses_absolute_page_numbers():
    metrics = dict(
        page_mapping=[dict(source_page=1, output_page=1)],
        tracked_pages=1,
        required_rows=2,
        claim_direction_pages=[1],
    )
    report = quality(metrics, 10, 1)
    assert report.level == "review" and report.semantic_review == "not_performed"
    assert report.reasons[0].source_pages == [11]
    assert report.reasons[0].output_pages == [1]
    assert report.reasons[0].code == "claim_direction"
