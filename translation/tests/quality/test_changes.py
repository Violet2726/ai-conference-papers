"""Preserve the roles of measurements even when every literal is identical."""

import pytest

from scisvc.quality.changes import change_roles, margins_confirmed, misplaced_margin
from scisvc.quality.claims import needs_claim_review


@pytest.mark.parametrize(
    ("source", "right", "wrong"),
    [
        (
            "The ensemble improves precision and recall by 4.8% and 6.1%, respectively.",
            "集成模型的精确率和召回率分别提高了 4.8% 和 6.1%。",
            "集成模型提升了精确率和召回率，分别达到 4.8% 和 6.1%。",
        ),
        (
            "Latency fell by 9%, 13%, and 18% on the three devices.",
            "三种设备上的延迟降幅分别为 9%、13% 和 18%。",
            "三种设备上的延迟分别下降了 9%、13%，并降至 18%。",
        ),
        (
            "The error rate decreased from 30% to 12%.",
            "错误率从 30% 降至 12%。",
            "错误率从 30% 下降了 12%。",
        ),
        (
            "Throughput increased by 24% and energy use dropped by 2%.",
            "能耗降幅达到 2%，吞吐量增幅达到了 24%。",
            "能耗降至 2%，吞吐量增幅达到了 24%。",
        ),
        (
            "The network surpassed BASE by up to 4–8%.",
            "网络相对 BASE 最多提高了 4–8%。",
            "该网络比 BASE 提升至 4–8%。",
        ),
    ],
)
def test_percent_list_is_not_a_list_of_absolute_scores(source, right, wrong):
    assert not needs_claim_review(source, right)
    assert margins_confirmed(source, right)
    assert misplaced_margin(source, wrong)
    assert needs_claim_review(source, wrong)
    assert not margins_confirmed(source, wrong)


@pytest.mark.parametrize(
    ("source", "right", "wrong"),
    [
        ("Cost fell by up to 12%.", "成本最高可降低 12%。", "成本降低了 12%。"),
        ("Latency dropped by at most 5%.", "时延降幅不超过 5%。", "时延降幅超过 5%。"),
        (
            "We cut cost by 5%. Error fell by at least 5%.",
            "误差降低 5% 以上。成本减少了 5%。",
            "误差降低不到 5%。成本减少了 5%。",
        ),
        ("Accuracy rose by over 5–8%.", "准确率提高了超过 5-8%。", "准确率至少提高 5–8%。"),
        ("Throughput increased to about 85%.", "吞吐量提高到 85% 左右。", "吞吐量提高到 85%。"),
        ("Cost fell by less than 8%.", "成本降幅小于 8%。", "成本降幅最多为 8%。"),
        ("We improve quality by ~7%.", "质量大约提升 7%。", "质量提升了 7%。"),
        ("We reduce latency by up to ~26%.", "我们最多可将延迟降低约 26%。", "延迟降低约 26%。"),
        (
            "Quality improved by at least 5% and errors decreased by up to 10%.",
            "错误最多减少了 10%，质量提高了至少 5%。",
            "错误至少减少了 10%，质量最多提高了 5%。",
        ),
    ],
)
def test_bounds_remain_attached_to_their_measurements(source, right, wrong):
    assert margins_confirmed(source, right)
    assert not misplaced_margin(source, right)
    assert not margins_confirmed(source, wrong)
    assert misplaced_margin(source, wrong)
    assert needs_claim_review(source, wrong)


def test_limit_scope_never_borrows_another_clause_or_an_unconfirmed_number():
    source = "Performance improved by approximately 9%."
    assert not margins_confirmed(source, "性能改善，结果约为 9%。")
    assert not misplaced_margin(source, "性能改善，结果约为 9%。")
    assert misplaced_margin(source, "约有五千条数据，性能提高了 9%。")
    assert not margins_confirmed(source, "性能约提高了 19%。")
    assert margins_confirmed("We improved by {v1}%.", "性能提高了约 {v1}%。")
    assert not misplaced_margin("Errors did not decrease by over 8%.", "错误并未减少 8%。")


def test_changes_share_glyphs_and_markers_but_never_the_underlying_values():
    source = (
        "Accuracy improved by [[V1]]% and [[V2]] while cost fell by [[V3]]. "
        "The pass rate increased to [[V4]]."
    )
    slots = {
        "[[V1]]": "<style id='5'>{v5}</style>",
        "[[V2]]": "8.5%",
        "[[V3]]": "22%",
        "[[V4]]": "89%",
    }
    assert change_roles(source, slots) == {
        "improvement_over_baseline": ["V1", "V2"],
        "decrease_by": ["V3"],
        "value_after_change": ["V4"],
    }


def test_comparisons_and_unrelated_percentages_are_not_new_levels():
    for original in (
        "We get improvements up to 20%.",
        "It improves accuracy compared to 20% on a random split.",
        "Latency did not increase by 20%.",
        "The error rate fell. Training ends by 20% of the total budget.",
        "Our method improves precision by 4% and 20% of the results are missing.",
    ):
        assert not misplaced_margin(original, "新结果达到 20%。")


def test_partial_list_requires_a_second_explicit_value_to_confirm():
    source = "Our method improved both rates by 5% and 6%, respectively."
    assert not margins_confirmed(source, "分别提高了 5%，另一个是 6%。")
    assert misplaced_margin(source, "第一项提高了 5%，另一项提高至 6%。")
    assert margins_confirmed(source, "第一项提高了 5%，另一项提高了 6%。")


def test_the_same_percentage_can_be_a_measurement_and_an_unrelated_level():
    source = "A improved by 12%. The error rate on B fell to 12%."
    assert not misplaced_margin(source, "B 的错误率降至 12%。A 的增幅为 12%。")
    assert misplaced_margin(source, "B 的错误率降至 12%。A 提升至 12%。")


def test_improvements_do_not_imply_that_a_metric_is_higher():
    source = "Recognition improves the word error rate by 5%."
    assert margins_confirmed(source, "识别的词错误率降低了 5%。")
    assert not misplaced_margin(source, "识别的词错误率降低了 5%。")
    assert misplaced_margin(source, "识别的词错误率降至 5%。")
    assert not misplaced_margin("The gains further increase to 9%.", "增幅达到 9%。")
    assert not misplaced_margin("A beats B while cutting cost by 18%.", "成本降低了 18%。")
    assert not misplaced_margin("Our method improves a lower bound by 2%.", "下界提高了 2%。")


def test_an_explicit_interval_has_the_same_result_in_raw_text_and_slot_form():
    assert change_roles(
        "Performance increased from [[V2]] to [[V3]].", {"[[V2]]": "5%", "[[V3]]": "8%"}
    ) == {"value_after_change": ["V3"]}
    assert not change_roles(
        "Performance increased from [[V2]] to [[V3]].", {"[[V2]]": "ABC", "[[V3]]": "8%"}
    )
    assert margins_confirmed("Performance increased from 5% to 8%.", "性能从 5% 提升至 8%。")
