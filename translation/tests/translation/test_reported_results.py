import json

import pytest

from scisvc.protection import protect, restore
from scisvc.quality.changes import change_roles
from scisvc.quality.claims import needs_claim_review
from scisvc.quality.results import result_alignment, results_by_setting, unresolved_result_owners
from scisvc.translation.paragraphs import validate_candidate
from scisvc.translation.recovery import restore_model_text
from scisvc.translation.roles import label_expressions
from tests.translation.support import _translator_with_completion


def test_parallel_results_keep_each_measurement_including_across_marker_streams():
    source = "Scores fell by 5%, 2% and 8% on CAT1, SET2, and MODE3, respectively."
    text, slots = protect(source, translate_counts=True)
    assert results_by_setting(text, slots) == {"V4": "V1", "V5": "V2", "V6": "V3"}
    assert result_alignment(source, "在 CAT1、SET2 和 MODE3 上分别下降了 5%、2% 和 8%。") is True
    assert result_alignment(source, "在 SET2、CAT1 和 MODE3 上分别下降了 2%、5% 和 8%。") is True
    assert result_alignment(source, "在 CAT1、SET2 和 MODE3 上分别下降了 2%、5% 和 8%。") is False
    assert result_alignment(source, "在 CAT1、SET2 和 MODE3 上下降了 2%、5% 和 8%。") is None
    assert result_alignment(source, "CAT1、MODE3 和 SET2。它们分别下降了 5%、2% 和 8%。") is None


def test_a_parallel_list_cannot_confirm_an_unrelated_pair_of_results():
    source = (
        "Scores fell by 5%, 2% and 8% on CAT1, SET2, and MODE3, respectively. "
        "We obtain 62.4 mAP on COCO and 63.8 mAP on VOC12."
    )
    lead = "在 CAT1、SET2 和 MODE3 上分别下降了 5%、2% 和 8%。"
    certain = "在 VOC12 上得到 63.8 mAP，在 COCO 上得到 62.4 mAP。"
    ambiguous = "在 COCO 和 VOC12 上得到 63.8 mAP 和 62.4 mAP。"
    assert result_alignment(source, lead + certain) is True
    assert result_alignment(source, lead + ambiguous) is None
    assert not needs_claim_review(source, lead + ambiguous)
    assert result_alignment(source, lead.replace("分别", "") + certain) is None
    assert result_alignment(source, lead.replace("CAT1、SET2", "SET2、CAT1") + ambiguous) is False


@pytest.mark.parametrize("retain_margin", [True, False])
def test_a_score_repair_must_preserve_a_previously_verified_cost_reduction(
    monkeypatch, retain_margin
):
    source = "We reduce costs by 9%. We obtain 62.4 mAP on COCO and 63.8 mAP on VOC12."
    margin = "成本降低了 [[V1]]。"
    draft = margin + "在 [[V3]] 上得到 [[V4]]，在 [[V5]] 上得到 [[V2]]。"
    revised = (margin if retain_margin else "成本发生了变化，结果为 [[V1]]。") + (
        "在 [[V5]] 上得到 [[V4]]，在 [[V3]] 上得到 [[V2]]。"
    )
    calls = []

    def complete(messages, **opts):
        calls.append(opts["request_kind"])
        return json.dumps({"translation": revised})

    session = _translator_with_completion(monkeypatch, complete)
    protected, slots = session._protect_engine_input(source)
    result = validate_candidate(session, source, protected, draft, slots)
    assert calls == ["paragraph_repair"]
    assert result_alignment(source, result) is retain_margin
    assert needs_claim_review(source, result) is not retain_margin
    assert "成本降低了" in result


def test_noncorresponding_lists_never_supply_parallel_result_evidence():
    for source in (
        "We evaluate M1 and M2 by 3% and 7%.",
        "We beat B by 6%, 3% and 5% on DATA1 and DATA2, respectively.",
        "Scores fell by 6% and 6% on DATA1 and DATA2, respectively.",
        "Scores fell by 6% and 5% on DATA1 and DATA1, respectively.",
        "Scores fell by 6% and 5% on X and Y, respectively.",
    ):
        assert not results_by_setting(*protect(source, translate_counts=True))


def test_parallel_names_do_not_split_at_their_last_acronym():
    source = "We gain 3% and 7% on Small-Bench and mVision-NEW, respectively."
    text, slots = protect(source, translate_counts=True)
    assert list(slots.values()) == ["3%", "7%", "Small-Bench", "mVision-NEW"]
    assert results_by_setting(text, slots) == {"V3": "V1", "V4": "V2"}
    assert restore(text, slots) == source


@pytest.mark.parametrize(
    ("source", "measure"),
    [
        ("We gained 4 points in BLEU and ROUGE scores.", "BLEU 和 ROUGE"),
        ("A 9.2 point gain in Pixel F1 and AP on TEST-A.", "Pixel F1 和 AP"),
        ("We see reductions in MSE and MAE across tasks.", "MSE 和 MAE"),
        ("We report CER or WER metrics.", "CER 或 WER"),
        ("We compute the BLEU-4 and COMET-22 scores.", "BLEU-4 和 COMET-22"),
    ],
)
def test_coordinate_measures_preserve_one_noun_phrase_and_its_connective(source, measure):
    from scisvc.quality.fields import validate_text_integrity

    protected, slots = protect(source, translate_counts=True)
    assert list(slots.values()).count(measure) == 1
    assert not results_by_setting(protected, slots)
    restored = restore(protected, slots)
    assert restored == source.replace(" and ", " 和 ").replace(" or ", " 或 ")
    validate_text_integrity(source, restored)


def test_named_measures_keep_their_own_change_and_setting(monkeypatch):
    session = _translator_with_completion(monkeypatch, lambda *_: pytest.fail("model call"))
    source = "We report a gain of 4 points in Macro F1 and MCC on TASK-A."
    text, slots = session._protect_engine_input(source)
    assert list(slots.values()) == ["4", "Macro F1 和 MCC", "TASK-A"]
    translated = validate_candidate(
        session, source, text, "我们在 [[V3]] 上报告的 [[V2]] 提高了 [[V1]] 分。", slots
    )
    assert translated == "我们在 TASK-A 上报告的 Macro F1 和 MCC 提高了 4 分。"


def test_coordination_keeps_parallel_evidence_separate_and_ignores_ambiguous_heads():
    for source in (
        "We see gains in MSE and MAE by 4% and 7%, respectively.",
        "We see 4% and 7% improvements in MSE and MAE scores, respectively.",
        "We use AP and MCC in each experiment.",
        "We see gains in AP and MAP@10 on TEST-A.",
        "We see gains in AP and MCC models.",
        "We report AP, MCC and F1 metrics.",
        "The FID and IS scores vary.",
        "See https://example.org/AP and MCC metrics.",
    ):
        _, slots = protect(source, translate_counts=True)
        assert not any(" 和 " in value or " 或 " in value for value in slots.values())
    text, slots = protect(
        "We see gains in MSE and MAE by 4% and 7%, respectively.", translate_counts=True
    )
    assert results_by_setting(text, slots) == {"V1": "V3", "V2": "V4"}


@pytest.mark.parametrize(
    ("revision", "accepted"),
    [
        ("该模型的 [[V1]] 和 [[V2]] 分别提高了 [[V3]] 和 [[V4]]。", True),
        ("该模型的 [[V2]] 和 [[V1]] 分别提高了 [[V4]] 和 [[V3]]。", True),
        ("该模型的 [[V1]] 和 [[V2]] 分别提高了 [[V4]] 和 [[V3]]。", False),
        ("该模型的 [[V1]] 和 [[V2]] 分别提高到 [[V3]] 和 [[V4]]。", False),
    ],
)
def test_repair_preserves_parallel_magnitudes_and_their_meaning(monkeypatch, revision, accepted):
    calls = []

    def complete(messages, **opts):
        calls.append(opts)
        data = json.loads(messages[-1]["content"])
        assert data["results_by_setting"] == {"V1": "V3", "V2": "V4"}
        assert data["improvement_over_baseline"] == ["V3", "V4"]
        return json.dumps({"translation": revision})

    session = _translator_with_completion(monkeypatch, complete)
    source = "This model improves NDCG@5 and MAP@10 by 6.4% and 3.8%, respectively."
    protected, slots = session._protect_engine_input(source)
    draft = "该模型的 [[V1]] 和 [[V2]] 分别达到 [[V4]] 和 [[V3]]。"
    result = validate_candidate(session, source, protected, draft, slots)
    assert len(calls) == 1
    assert needs_claim_review(source, result) is not accepted
    assert result_alignment(source, result) is accepted


def test_scores_keep_their_named_scale_and_dense_batch_ids(monkeypatch):
    source = "We obtain 62.4 mAP on COCO and 63.8 mAP on VOC12."
    text, slots = label_expressions(*protect(source, translate_counts=True, start=18))
    assert text == (
        "We obtain [[Score_V18]] on [[Setting_V19]] and [[Score_V20]] on [[Setting_V21]]."
    )
    assert list(slots.values()) == ["62.4 mAP", "COCO", "63.8 mAP", "VOC12"]
    assert restore(text, slots) == source
    assert results_by_setting(text, slots) == {
        "Setting_V19": "Score_V18",
        "Setting_V21": "Score_V20",
    }
    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    translated, _ = restore_model_text(
        session, "我们在[[V18]]上得到[[V19]]，在[[V21]]上得到[[V20]]。", text, slots
    )
    assert translated == "我们在COCO上得到62.4 mAP，在VOC12上得到63.8 mAP。"
    assert result_alignment(source, translated) is True


def test_unscoped_repeated_measure_is_still_a_score():
    source = "The methods yield 51.9 BLEU on WMT14 and 52.2 BLEU, respectively."
    text, slots = protect(source, translate_counts=True)
    assert list(slots.values()) == ["51.9 BLEU", "WMT14", "52.2 BLEU"]
    assert restore(text, slots) == source
    assert not results_by_setting(text, slots)
    prompt, typed = label_expressions(text, slots)
    assert prompt == (
        "The methods yield [[Score_V1]] on [[Setting_V2]] and [[Score_V3]], respectively."
    )
    assert not results_by_setting(prompt, typed)
    assert restore(prompt, typed) == source


def test_implicit_owners_are_distinct_from_score_order_and_setting_alignment():
    source = "The alternatives obtain 71.4 mAP on DATA-X and 75.2 mAP, respectively."
    aligned = "在 DATA-X 上，两种方案分别得到 71.4 mAP 和 75.2 mAP。"
    assert result_alignment(source, aligned) is True
    assert unresolved_result_owners(source)
    assert unresolved_result_owners(source.replace("mAP", "<style id='5'>mAP</style>"))
    assert unresolved_result_owners(
        "The test yields 11.8 WER on ABC and 12.3 WER on ABC, respectively."
    )
    for separate in (
        "We obtain 71.4 mAP on DATA-X and 75.2 mAP on DATA-Y, respectively.",
        "We obtain 71.4 mAP and 75.2 F1, respectively.",
        "We obtain 71.4 mAP. Scores and ranks are 75.2 mAP and third, respectively.",
        "We recorded 71.4 MS and 75.2 MS, respectively.",
        "We obtain 71.4 mAP and 71.4 mAP, respectively.",
    ):
        assert not unresolved_result_owners(separate)


def test_a_measured_score_cannot_join_the_list_of_benchmarks():
    source = (
        "The reference reached 75.2 mAP on DATA-X. "
        "The alternatives obtain 71.4 mAP on DATA-X and 75.2 mAP, respectively."
    )
    lead = "基准在 DATA-X 上达到 75.2 mAP。"
    bad = "两种方案分别在 DATA-X 和 75.2 mAP 上得到 71.4 mAP。"
    assert result_alignment(source, lead + bad) is False
    assert needs_claim_review(source, lead + bad)
    assert result_alignment(source, lead + "在 71.4 mAP 上的结果为 DATA-X 和 75.2 mAP。") is False
    assert (
        result_alignment(source, lead + "在 DATA-X 上取得 71.4 mAP，在 75.2 上取得 mAP。") is False
    )
    assert (
        result_alignment(source, lead + "在 DATA-X 上以 71.4 mAP 为基础，在 75.2 上继续评估。")
        is None
    )
    assert (
        result_alignment(source, lead + "在 DATA-X 上，两种方案分别得到 71.4 mAP 和 75.2 mAP。")
        is True
    )
    # No claim about order when methods might have moved with their results.
    assert result_alignment(source, lead + "在 DATA-X 上分别为 75.2 mAP 和 71.4 mAP。") is None
    assert result_alignment(source, lead + "在 DATA-X 和 75.2 mAP 的门槛下比较两种方法。") is None
    assert result_alignment(source, "在 DATA-X 验证时，在 71.4 mAP 上取得进一步提升。") is None
    assert result_alignment(source, "在 DATA-XY 上得到 71.4 mAP，在 75.2 上取得 mAP。") is None
    assert result_alignment(source, lead + "在 DATA-X 和 DATA-Y 上分别测得 71.4 和 75.2。") is None
    assert (
        result_alignment(source, lead + "在 DATA-X 上，分别得到 71.4 mAP 和 75.2 mAP 的提升。")
        is not False
    )


def test_mixed_result_roles_require_a_verified_repair(monkeypatch):
    source = "The systems achieved 8.2 WER on CORPUS-A and 6.4 WER, respectively."
    seen = []

    def complete(messages, **_):
        seen.append(messages[-1]["content"])
        return json.dumps(
            {"translation": "两个系统在[[Setting_V2]]上分别取得[[Score_V1]]和[[Score_V3]]的成绩。"}
        )

    session = _translator_with_completion(monkeypatch, complete)
    protected, slots = session._protect_engine_input(source)
    candidate = "两个系统分别在[[Setting_V2]]与[[Score_V3]]上达到[[Score_V1]]。"
    revised = validate_candidate(session, source, protected, candidate, slots)
    assert len(seen) == 1 and candidate not in seen[0]
    assert result_alignment(source, revised) is True
    assert not needs_claim_review(source, revised)


def test_complete_scores_preserve_relative_gain_roles_and_leave_other_sentences_alone():
    source = "We surpass BASE by 2.5% AP on SET1. We then measured 0.7 AP."
    text, slots = label_expressions(*protect(source, translate_counts=True))
    assert change_roles(text, slots) == {"improvement_over_baseline": ["Score_V2"]}
    assert slots["[[Score_V2]]"] == "2.5% AP"
    assert "0.7 AP" not in slots.values()
    assert restore(text, slots) == source


def test_cutoffs_travel_with_the_metric_and_a_paired_value_is_one_observation():
    source = "We report 2.3% MAP@10 on TEST1 and 4–6% MRR@5 on TEST2."
    protected, slots = label_expressions(*protect(source, translate_counts=True))
    assert restore(protected, slots) == source
    assert slots["[[Value_V4]]"] == "4–6%"
    assert slots["[[Measure_V2]]"] == "MAP@10" and slots["[[Measure_V5]]"] == "MRR@5"
    assert results_by_setting(protected, slots) == {
        "Setting_V3": "Value_V1 Measure_V2",
        "Setting_V6": "Value_V4 Measure_V5",
    }
    target = "在 TEST2 上 MRR@5 为 4–6%，在 TEST1 上 MAP@10 为 2.3%。"
    assert result_alignment(source, target) is True
    for a, b in (("MRR@5", "MAP@10"), ("4–6%", "2.3%")):
        exchanged = target.replace(a, "#").replace(b, a).replace("#", b)
        assert result_alignment(source, exchanged) is False
        assert needs_claim_review(source, exchanged)
    assert result_alignment(source, target.replace("4–6%", "6%")) is None


def test_repeated_measure_at_different_cutoffs_keeps_each_setting():
    source = "We measured 0.74 R@5 on DEV1 and 0.65 R@20 on DEV2."
    target = "在 DEV1 上 R@5 为 0.74，在 DEV2 上 R@20 为 0.65。"
    assert result_alignment(source, target) is True
    assert result_alignment(source, "在 DEV1 上 R@20 为 0.74，在 DEV2 上 R@5 为 0.65。") is False
    # A cutoff is not itself a measured score. Nor is the last endpoint
    # of a range a complete score with an inherited unit.
    for value, tail in (("IoU@0.5", "0.5"), ("1.5–2.5 mAP", "2.5 mAP"), ("1.5—2.5 mAP", "2.5 mAP")):
        incomplete = f"We evaluate {value} on DEV1 and 0.65 R@20 on DEV2."
        assert (
            result_alignment(incomplete, f"在 DEV1 上为 {tail}，在 DEV2 上 R@20 为 0.65。") is None
        )


@pytest.mark.parametrize(
    "original",
    [
        "We train 4 CNN on DATA-B.",
        "The value in 2022 USD for COST-X.",
        "We scored 45.1 on the first and 92.0 on the other.",
        "We report 38.2, 45.6 and 50.3 FPS for CPU, GPU and FPGA, respectively.",
        "The authors report 4.2 ± 0.8 SD.",
        "The range was 1.5-2.5 mAP on COCO.",
        "The difference was 2.5e-10 mAP on COCO.",
    ],
)
def test_do_not_invent_bindings_for_ambiguous_measurements(original):
    text, slots = label_expressions(*protect(original, translate_counts=True))
    assert restore(text, slots) == original
    assert not any("Score_" in key or "Setting_" in key for key in slots)


PAIR = "This reduces performance by 7.2% Macro F1 and MCC on SET-A and 2.5% in SET-B accuracy."
RIGHT = "在 SET-A 上，Macro F1 和 MCC 下降了 7.2%，在 SET-B 上，准确率下降了 2.5%。"


def test_only_explicit_unique_evidence_can_resolve_a_measurement_binding():
    good = "在 SET-B 上的准确率下降了 2.5%，在 SET-A 上的宏平均 F1 和 MCC 下降了 7.2%。"
    wrong = "在 SET-A 上的宏平均 F1 下降了 7.2%，在 SET-B 上的 MCC 和准确率下降了 2.5%。"
    assert result_alignment(PAIR, good) is True
    assert result_alignment(PAIR, RIGHT) is True
    assert result_alignment(PAIR, wrong) is False
    assert needs_claim_review(PAIR, wrong)
    exchanged = good.replace("SET-B", "@").replace("SET-A", "SET-B").replace("@", "SET-A")
    assert result_alignment(PAIR, exchanged) is False
    assert result_alignment(PAIR, "在 SET-A 和 SET-B 上两组指标分别下降了 7.2% 和 2.5%。") is None
    assert result_alignment(PAIR, good.replace("MCC", "")) is None
    assert result_alignment(PAIR, good + "MCC 的定义如下。") is None
    assert result_alignment(PAIR, good.replace("2.5%", "12.5%")) is None


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("", "准确率", True),
        ("", "正确率", True),
        ("准确度", "准确率", False),
        ("准确率", "", False),
        ("", "", False),
        ("", "精度", None),
        ("", "Acc", None),
        ("", "综合分数", None),
    ],
)
def test_bind_the_metric_not_only_its_number(a, b, expected):
    text = f"在 SET-A 场景下{a}下降 7.2% Macro F1 和 MCC，而在 SET-B 中{b}下降 2.5%。"
    assert result_alignment(PAIR, text) is expected
    assert needs_claim_review(PAIR, text) is (expected is False)


def test_metrics_can_precede_the_setting_and_move_with_it():
    source = "We report 72.1% precision on LAB-A and 61.3% recall on LAB-B."
    for a, b in [("查准率", "查全率"), ("精确率", "召回率")]:
        correct = f"在 LAB-B 上，{b}为 61.3%，在 LAB-A 上，{a}为 72.1%。"
        assert result_alignment(source, correct) is True
        assert result_alignment(source, correct.replace(b, a)) is False
        assert result_alignment(source, correct.replace(a, "精度")) is None
    common = "We report 72.1% recall on LAB-A and 61.3% recall on LAB-B."
    assert result_alignment(common, "在 LAB-A 上召回率为 72.1%，在 LAB-B 上为 61.3%。") is None


def test_shared_metric_cannot_be_disproved_by_a_unit_or_an_abbreviation():
    source = "We report 4.2 ms on CPU and 3.1 in GPU latency."
    assert result_alignment(source, "在 CPU 上延迟为 4.2 毫秒，在 GPU 上延迟为 3.1。") is None
    source = "We report 4.2 PPL on SET-A and 3.1 in SET-B perplexity."
    text = "在 SET-A 上困惑度（PPL）为 4.2，在 SET-B 上为 3.1。"
    assert result_alignment(source, text) is None


@pytest.mark.parametrize("revision_metric", ["准确率", "精度", ""])
def test_a_repair_must_account_for_the_measure_in_the_right_clause(monkeypatch, revision_metric):
    calls = []

    def complete(messages, **opts):
        calls.append(json.loads(messages[-1]["content"]))
        text = f"在[[V3]]上的[[V2]]下降了[[V1]]，在[[V5]]上{revision_metric}下降了[[V4]]。"
        return json.dumps({"translation": text})

    session = _translator_with_completion(monkeypatch, complete)
    protected, slots = session._protect_engine_input(PAIR)
    draft = "在[[V3]]上准确率下降了[[V1]] [[V2]]，在[[V5]]上准确率下降了[[V4]]。"
    result = validate_candidate(session, PAIR, protected, draft, slots)
    assert len(calls) == 1
    assert not calls[0]["candidate"]
    assert result_alignment(PAIR, result) is (revision_metric == "准确率")
    assert needs_claim_review(PAIR, result) is (revision_metric != "准确率")


@pytest.mark.parametrize(
    ("revision", "accepted"),
    [
        (
            "在[[Setting_V5]]上的准确率下降了[[Value_V4]]，在[[Setting_V3]]上的[[Measure_V2]]下降了[[Value_V1]]。",
            True,
        ),
        ("在[[V3]]上的[[V2]]下降了[[V4]]，在[[V5]]上的准确率下降了[[V1]]。", False),
        ("在[[V3]]上的[[V2]]下降了[[V1]]，在[[V5]]上的准确率下降了[[V4]]。", True),
        ("在 SET-A 上的[[V2]]下降了[[V1]]，在[[V5]]上的准确率下降了[[V4]]。", True),
        ("在 SET-A 上的[[V2]]下降了[[V4]]，在[[V5]]上的准确率下降了[[V1]]。", False),
        ("在 SET-A-X 上的[[V2]]下降了[[V1]]，在[[V5]]上的准确率下降了[[V4]]。", False),
        ("在 SET-A 上的[[V2]]下降了 7.2%，在[[V5]]上的准确率下降了[[V4]]。", False),
        ("[[V3]]和[[V5]]上的[[V2]]及准确率分别下降了[[V1]]和[[V4]]。", False),
        ("", False),
    ],
)
def test_reassignment_gets_one_independent_revision_and_needs_positive_evidence(
    monkeypatch, revision, accepted
):
    calls = []

    def complete(messages, **opts):
        calls.append(opts)
        data = json.loads(messages[-1]["content"])
        assert not data["candidate"]
        assert data["results_by_setting"] == {
            "Setting_V3": "Value_V1 Measure_V2",
            "Setting_V5": "Value_V4 accuracy",
        }
        return json.dumps({"translation": revision})

    session = _translator_with_completion(monkeypatch, complete)
    protected, slots = session._protect_engine_input(PAIR)
    assert slots["[[Measure_V2]]"] == "Macro F1 和 MCC"
    draft = "在[[V3]]上表现下降了[[V1]]，在[[V5]]上的[[V2]]准确率下降了[[V4]]。"
    result = validate_candidate(session, PAIR, protected, draft, slots)
    assert len(calls) == 1
    assert result_alignment(PAIR, result) is accepted
    assert needs_claim_review(PAIR, result) is not accepted


def test_only_an_independently_identifiable_sentence_can_own_a_conflict():
    from scisvc.translation.sentence_repair import SentenceRecovery

    first = "Our first system used [[V1]] examples."
    row = "The systems achieved [[Score_V2]] on [[Setting_V3]] and [[Score_V4]], respectively."
    last = "The other trials used [[V5]] examples."
    markers = {
        "[[V1]]": "10",
        "[[Score_V2]]": "8.2 WER",
        "[[Setting_V3]]": "CORPUS-A",
        "[[Score_V4]]": "6.4 WER",
        "[[V5]]": "80",
    }
    parts = [
        "第一个系统使用了 10 个示例。",
        "系统分别在 CORPUS-A 和 6.4 WER 上达到 8.2 WER。",
        "其他试验使用了 80 个示例。",
    ]
    source = " ".join((first, row, last))
    recovery = SentenceRecovery([("", part, "") for part in (first, row, last)], parts)
    assert recovery.conflict(source, markers, {"results": False}) == 1
    assert recovery.conflict(source, markers, {"results": False, "timing": False}) is None
    assert (
        recovery.conflict(source.replace("examples.", "examples,", 1), markers, {"results": False})
        is None
    )
    piece, slots, context = recovery.scope(1, markers)
    assert piece == row and list(slots.values()) == ["8.2 WER", "CORPUS-A", "6.4 WER"]
    assert context == {
        "before": "Our first system used … examples.",
        "after": "The other trials used … examples.",
    }
    both = SentenceRecovery([("", row, ""), ("", row, "")], [parts[1], parts[1]])
    assert both.conflict(f"{row} {row}", markers, {"results": False}) is None
