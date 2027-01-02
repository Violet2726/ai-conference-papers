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
        ("The rate rose by up to 9%.", "比率最多上升了 9%。", "比率至少上升了 9%。"),
        (
            "Higher-order features reduce memory use.",
            "高阶特征降低内存用量。",
            "高阶特征提高内存用量。",
        ),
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
        ("A lower-cost input improves throughput.", "低成本输入提高吞吐量。"),
        ("The lower bound increases.", "下界上升。"),
        ("The value may increase.", "这一数值可能会上升。"),
        ("No evidence of causality was found.", "没有发现因果关系的证据。"),
        ("The reduction in loss did not prove a causal effect.", "损失降低并不能证明因果效应。"),
        ("Graph Representation Learning", "图表示学习"),
    ],
)
def test_ambiguous_comparisons_abstain(source, translated):
    assert not needs_claim_review(source, translated)


@pytest.mark.parametrize(
    ("source", "metric"),
    [
        ("Our scheduler improved the end-to-end latency.", "端到端时延"),
        ("Pruning improves decoding latency.", "解码延迟"),
        ("We improve word error rate on the test set.", "词错误率"),
        ("Fine-tuning improves perplexity.", "困惑度"),
        ("We observe an improvement in failure rate.", "失败率"),
    ],
)
def test_quality_gains_are_not_automatically_higher_metric_values(source, metric):
    assert needs_claim_review(source, f"该方法提高了{metric}。")
    assert not needs_claim_review(source, f"该方法改善了{metric}。")
    assert not needs_claim_review(source, f"该方法降低了{metric}。")


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("We deliberately increased latency.", "我们主动提高了延迟。"),
        ("This improves latency prediction.", "这提高了延迟预测的准确性。"),
        ("We improve accuracy at the cost of latency.", "准确率提高了，但也增加了延迟。"),
        ("We improve the latency-quality trade-off.", "我们改善了延迟和质量的权衡。"),
        ("Improved error rate estimates.", "提高了错误率估计的精度。"),
        ("The error rate improved.", "这提高了准确率。"),
        ("We improve inference latency.", "我们提升了推理速度。"),
        ("We improve perplexity.", "我们提高了准确率，但降低了困惑度。"),
        ("We did not improve latency.", "我们没有提高延迟。"),
        ("We improve latency and measure error rate.", "该方法增加了错误率。"),
    ],
)
def test_do_not_infer_a_reversal_from_an_unrelated_or_modified_metric(source, translation):
    assert not needs_claim_review(source, translation)


def test_claim_review_uses_absolute_page_numbers():
    metrics = dict(
        page_mapping=[dict(source_page=1, output_page=1)],
        tracked_pages=1,
        required_rows=2,
        verified_rows=2,
        claim_direction_pages=[1],
    )
    report = quality(metrics, 10, 1)
    assert report.level == "review" and report.semantic_review == "not_performed"
    assert report.reasons[0].source_pages == [11]
    assert report.reasons[0].output_pages == [1]
    assert report.reasons[0].code == "claim_direction"


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("The rate fell from 33% to 9%.", "该比率从 33% 下降至 9%。"),
        ("We timed two runs at 31 ms and 42 ms.", "两次运行分别用时 31 毫秒和 42 毫秒。"),
        ("The study did not reach statistical significance.", "研究结果并未达到统计显著性。"),
        ("The difference is not statistically significant.", "差异在统计学上并不显著。"),
        ("The accuracy was significantly higher.", "准确率显著更高。"),
        ("We ask whether the gain is statistically significant.", "我们检验增益有无统计学意义。"),
        ("The gains were statistically significant.", "这些增益在统计学上显著。"),
        ("The difference wasn't statistically significant.", "差异没有统计学意义。"),
        ("A was statistically significant but B was not.", "A 有统计学意义，但 B 无统计学意义。"),
        ("This latency was 1000 ms.", "此次延迟为 1 秒。"),
        ("The score increased from 28.5 to 29.1.", "得分由 28.5 提高至 29.1。"),
        ("We vary it from 3 to 7, then from 7 to 3.", "我们先从 3 到 7，再从 7 到 3。"),
        ("We use 4 samples and 5 sets.", "我们使用了 4 个样本和 5 组数据。"),
        ("The width is 20 mm.", "宽度为 20 毫米。"),
    ],
)
def test_measurement_review_abstains_without_an_explicit_contradiction(source, translation):
    assert not needs_claim_review(source, translation)


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("The rate rose from 31.5% to 42%.", "该比率从 42% 上升至 31.5%。"),
        ("The trial did not reach statistical significance.", "试验结果达到统计显著性。"),
        ("The gains weren't statistically significant.", "这些增益具有统计学意义。"),
        ("The loss difference reached statistical significance.", "损失差异没有统计显著性。"),
        ("The effect remained statistically significant.", "该效应在统计学上并不显著。"),
        ("The differences were statistically significant.", "差异未达到统计学显著性。"),
        ("We used 17 mg.", "我们使用了 17 克。"),
        ("We ran it at 800 MHz.", "我们以 800 kHz 运行。"),
    ],
)
def test_measurement_review_catches_explicit_reversals(source, translation):
    assert needs_claim_review(source, translation)


def test_a_cited_method_cannot_become_a_count_or_frequency():
    work = "<style id='7'>Fields et al.</style><style id='8'>(2023b)</style>"
    source = f"The procedure follows {work}."
    assert needs_claim_review(source, "实验流程为每 Fields et al.（2023b）次。")
    assert needs_claim_review(source, "实验流程为每 Fields et al. (2023b)。")
    assert needs_claim_review(source, "我们进行了 Fields et al.(2023b) 轮，随后停止。")
    assert not needs_claim_review(source, "实验流程依据 Fields et al. (2023b)。")
    assert not needs_claim_review(source, "我们参考了 Fields et al.（2023b）次年的工作。")
    assert not needs_claim_review(source, "我们进行了 Fields et al.(2022) 轮。")
    assert not needs_claim_review("We sampled 2023 times.", "我们采样了 2023 次。")
    assert not needs_claim_review("For FUNC(2023) inputs.", "我们使用了 FUNC(2023) 个输入。")


def test_authored_mutation_controls_and_faults():
    from scripts.corpus.claims import evaluate

    report = evaluate()
    assert report["misses"] == []
    assert report["controls"] == {"no_cue": 250}
    assert report["mutations"] == {"reject->reject": 100, "review->review": 150}


def test_sentence_boundary_after_a_numeric_result():
    source = "The score increased to 8.3. The loss decreased to 7.2."
    assert not needs_claim_review(source, "分数提高至 8.3。损失下降至 7.2。")
    assert needs_claim_review(source, "分数下降至 8.3。损失提高至 7.2。")


@pytest.mark.parametrize(
    ("en", "bad", "good"),
    [
        (
            "We compare TREC DL 2021 assessors.",
            "我们比较 TREC DL 2021名评估者。",
            "我们比较 TREC DL 2021 的评估者。",
        ),
        (
            "Apply an 80/20 random train-test split.",
            "进行 80/20 次随机划分。",
            "按 80/20 随机划分训练集和测试集。",
        ),
        ("We need 1% of the original budget.", "预算少 1%。", "预算为原来的 1%。"),
    ],
)
def test_numeric_roles(en, bad, good):
    assert needs_claim_review(en, bad)
    assert not needs_claim_review(en, good)


def test_count_and_reduction_do_not_imply_event_or_share():
    assert not needs_claim_review("There were 2021 participants.", "共有 2021 名参与者。")
    assert not needs_claim_review("We reduced cost by 1%.", "成本降低了 1%。")


def test_a_gerund_can_reverse_a_comparison_or_qualify_an_attribute():
    assert needs_claim_review("The system is reducing energy use.", "系统提高了能耗。")
    assert needs_claim_review("The rate is dropping.", "比率正在上升。")
    assert not needs_claim_review(
        "The change is reducing the need for a higher resolution.",
        "这项改动降低了采用更高分辨率的必要性。",
    )


def test_compare_the_level_and_the_increment_only_for_a_corresponding_growth_factor():
    source = "The upper bound cannot increase more than a factor of 4."
    assert needs_claim_review(source, "上界增幅不超过 4 倍。")
    assert not needs_claim_review(source, "上界至多增至原来的 4 倍。")
    constrained = "A non-decreasing sequence cannot increase more than a factor of 4."
    assert needs_claim_review(constrained, "非递减序列的增幅不超过 4 倍。")
    assert not needs_claim_review(constrained, "非递减序列的新值至多为原值的 4 倍。")
    assert not needs_claim_review(source, "实际增幅不到 2 倍。")
    assert not needs_claim_review(
        "We increase the decay factor of 4 inputs.", "输入的增幅不超过 4 倍。"
    )


@pytest.mark.parametrize(
    ("source", "good", "bad"),
    [
        (
            "The error decreases with sample size.",
            "误差随样本量增加而递减。",
            "误差随样本量的减少而下降。",
        ),
        ("The cost rises with depth.", "随着深度减小，成本下降。", "随着深度减小，成本上升。"),
        (
            "This can be <style id='2'>decreasing</style> with time.",
            "随时间的<style id='7'>增加而</style> 递减。",
            "随时间增加而递增。",
        ),
        ("The estimate increases.", "估计值递增。", "估计值递减。"),
    ],
)
def test_independent_and_dependent_changes(source, good, bad):
    assert not needs_claim_review(source, good)
    assert needs_claim_review(source, bad)


def test_directional_relations_require_an_unqualified_claim():
    assert not needs_claim_review(
        "The rate does not increase with scale.", "比率不随规模增加而上升。"
    )
    assert not needs_claim_review("Costs rise and errors fall.", "成本递增，误差递减。")


@pytest.mark.parametrize(
    ("source", "correct", "opposite"),
    [
        (
            "We replace the CNN encoder with a recurrent neural network (RNN).",
            "用RNN替换CNN编码器。",
            "用 CNN 编码器替换 RNN。",
        ),
        (
            "Replacing GELU with ReLU speeds inference.",
            "将 GELU 替换为 ReLU 可加快推理。",
            "将 ReLU 替换为 GELU 可加快推理。",
        ),
        (
            "ResNet-50 was replaced by ResNet-101 in the final stage.",
            "最后阶段以 ResNet-101 取代 ResNet-50。",
            "最后阶段以 ResNet-50 取代 ResNet-101。",
        ),
        (
            "Background. This replaces AdamW with SGD. See Fig. 3.",
            "这会用 SGD 优化器替换 AdamW，见图 3。",
            "这会用 AdamW 优化器替换 SGD，见图 3。",
        ),
    ],
)
def test_named_replacement_preserves_new_and_retired_components(source, correct, opposite):
    assert not needs_claim_review(source, correct)
    assert needs_claim_review(source, opposite)


@pytest.mark.parametrize(
    ("source", "translated"),
    [
        ("We did not replace ViT with CNN.", "用 ViT 代替 CNN。"),
        ("Replace ViT with CNN.", "不要用 ViT 代替 CNN。"),
        ("Replace ViT with CNN.", "用 ViT 代替 CNN-XL。"),
        ("Replace ViT with CNN.", "用 ViT 代替卷积网络。"),
        ("Replace ViT with CNN.", "ViT 和 CNN 互相替换。"),
        ("Replace ViT with CNN and replace CNN with ViT.", "用 ViT 替换 CNN。"),
        ("Replace ViT with CNN.", "用 ViT 替换 CNN，再用 CNN 替换 ViT。"),
        ("We replace dropout with masking.", "用 dropout 替换 masking。"),
        ("We replace A with B.", "用 A 代替 B。"),
        ("We use both SVM and PCA.", "用 SVM 取代 PCA。"),
        ("We replace U-Net with U-Net.", "用 U-Net 替换 U-Net。"),
        ("Replace GRU with Dense Layer.", "用 GRU 替换 Dense。"),
        ("Replace the tokenizer in Neural Network (NN) with CNN.", "用 NN 取代 CNN。"),
        ("Replace encoder V2 with GRU.", "用 V2 替换 GRU。"),
        ("Replace CoreV2.4 with CoreV3.", "用 CoreV2 替换 CoreV3。"),
        ("Replace CoreV2 with CoreV3.", "用 CoreV2 替换 CoreV3.1。"),
    ],
)
def test_no_automatic_assumptions_about_ambiguous_replacements(source, translated):
    assert not needs_claim_review(source, translated)


@pytest.mark.parametrize(
    ("source", "correct", "suspect"),
    [
        (
            "The effect was small (from 0.41 sec/iteration to 0.52).",
            "影响较小（从 0.41 秒/迭代到 0.52）。",
            "影响较小（从 0.41 秒/迭代降至 0.52）。",
        ),
        (
            "The range is from −8.3 to −5.2 on this split.",
            "该划分的取值由 −8.3 增至 −5.2。",
            "该划分的取值由 −8.3 降至 −5.2。",
        ),
        (
            "The values changed from 18.74% to 18.73%.",
            "数值从 18.74% 下跌至 18.73%。",
            "数值从 18.74% 提升至 18.73%。",
        ),
        (
            "We vary the rate from 7 MB/s to 23 MB/s. The change is small.",
            "我们把速率从 7 MB/s 调至 23 MB/s，改动很小。",
            "我们把速率从 7 MB/s 降至 23 MB/s，改动很小。",
        ),
    ],
)
def test_claim_preserves_both_value_order_and_trend(source, correct, suspect):
    assert not needs_claim_review(source, correct)
    assert needs_claim_review(source, suspect)


@pytest.mark.parametrize(
    ("source", "correct"),
    [
        ("The time changed from 2 seconds to 90 ms.", "时长从 2 秒降至 90 毫秒。"),
        ("It goes from 1 to 2,000.", "该值从 1 升至 2,000。"),
        ("It goes from 3 to 5e-3.", "该值从 3 降至 5e-3。"),
        ("We tested from 2 to 8.", "我们从 2 到 8 依次测试。"),
    ],
)
def test_claim_abstains_for_mixed_units_and_partial_numbers(source, correct):
    assert not needs_claim_review(source, correct)


def test_context_roles_are_independent_of_chinese_word_order():
    from scisvc.quality.claims import reversed_condition

    original = "The probability of {v1} given {v2} changes."
    assert reversed_condition(original, "给定{v1}，{v2}的概率会变化。") == ("{v1}", "{v2}")
    assert reversed_condition(original, "给定{v2}，{v1}的概率会变化。") is None
    assert reversed_condition(original, "在{v1}，{v2}的概率会变化。") is None
    assert reversed_condition(original, "在{v1}和{v2}下计算概率。") is None
    assert reversed_condition(original, "在{v1}的条件下，结果未知。{v2}的概率会变化。") is None
    other = "We find items in {v6} in the context of examples from {v8}."
    wrong = "在样本{v6}的上下文中查找{v8}中的条目。"
    assert reversed_condition(other, wrong) == ("{v6}", "{v8}")
    assert reversed_condition(other + " Check {v6}.", wrong) is None
    assert reversed_condition(other, wrong + "参考{v8}。") is None
    assert reversed_condition(other, "我们查找{v6}中在{v8}的上下文中出现的条目。") is None
    assert reversed_condition("Compare {v6} with {v8}.", wrong) is None


def test_observation_is_shared_between_two_explicit_conditions():
    from scisvc.quality.claims import conditional_roles, reversed_condition

    source = (
        "We are more likely to find {v3} in the context of samples from {v8} "
        "than in the context of samples from {v6}."
    )
    assert conditional_roles(source) == {
        "observed": "{v3}",
        "context": "{v8}",
        "comparison_context": "{v6}",
    }
    good = "在{v8}的上下文里，相较于在{v6}的上下文里，我们更可能找到{v3}。"
    wrong = "在{v3}中出现样本的上下文里，相较于在{v6}的上下文里，我们更可能找到{v8}。"
    assert reversed_condition(source, good) is None
    assert reversed_condition(source, wrong) == ("{v3}", "{v8}")
    assert reversed_condition(source, wrong.replace("里，", "里。")) is None
    assert reversed_condition(source, wrong.replace("找到", "分析")) is None
    assert not conditional_roles("The probability of {v1} given {v1} is one.")
    assert not conditional_roles("Compare {v1} given {v2} with {v3} given {v4}.")


def test_elapsed_time_follows_the_method_even_when_all_units_are_preserved():
    from scisvc.quality.measurements import timing_roles

    source = "The time was 3 hours per run using NodeB and 14 minutes per step with A2."
    marked = "It took [[V7]] hours per run using NodeB and [[V9]] min/step with [[V10]]."
    assert not timing_roles(marked)
    assert timing_roles(marked, {"[[V7]]": "3", "[[V9]]": "14", "[[V10]]": "A2"}) == {
        "NodeB": "V7 hours per run",
        "V10": "V9 min per step",
    }
    assert needs_claim_review(
        source, "使用 A2 时，每轮耗时 3 小时。使用 NodeB 时，每步耗时 14 分钟。"
    )
    assert needs_claim_review(source, "对于NodeB，每步约为14分钟；对于 A2，每轮约为3小时。")
    assert not needs_claim_review(
        source, "使用 A2 时，每步耗时 14 分钟。使用 NodeB 时，每轮耗时 3 小时。"
    )
    assert not needs_claim_review(source, "A2 和 NodeB 的耗时分别为每步 14 分钟和每轮 3 小时。")
    assert not needs_claim_review(
        source, "使用 A2 时，每步耗时 840 秒。使用 NodeB 时，每轮耗时 3 小时。"
    )
    assert not timing_roles(
        "Each pass takes 22 ms per image on Alpha and 30 ms per sample on Alpha."
    )
    assert not timing_roles("Roughly 1,300 ms per step for MLP and 2 ms per step for CNN.")
    assert needs_claim_review("It takes 2 hours and 3 minutes.", "需要 2 分钟和 3 小时。")


@pytest.mark.parametrize(
    ("source", "good", "bad"),
    [
        (
            "The encoder outperforms BASE by 7% with augmentation.",
            "使用数据增强后，编码器比 BASE 高出 7%。",
            "使用数据增强后，编码器的 BASE 优于 7%。",
        ),
        (
            "On both tasks we beat A, and B by over 12–18% in Hits@10.",
            "两个任务上我们都胜过 A，Hits@10 相比 B 提高超过 12–18%。",
            "两个任务上我们都胜过 A，B 的 Hits@10 胜过 12–18%。",
        ),
        (
            "Our model surpassed X by 2.5% on D1 and by about 8.1% on D2.",
            "本模型在 D1、D2 上分别比 X 提高了 2.5% 和约 8.1%。",
            "本模型比 X 在 D1 上提高了 2.5%，在 D2 上优于约 8.1%。",
        ),
    ],
)
def test_an_improvement_margin_cannot_become_the_reference_value(source, good, bad):
    assert needs_claim_review(source, bad)
    assert not needs_claim_review(source, good)


def test_formula_and_range_margins_are_accounted_for_individually():
    from scisvc.quality.changes import change_roles, margin_alignment

    source = "We beat [[V1]] by [[V2]]% on [[V3]] and by over [[V4]] on [[V5]]."
    markers = {"[[V2]]": "</style>{v5}<style id='9'>", "[[V4]]": "5–7%"}
    assert change_roles(source, markers) == {"improvement_over_baseline": ["V2", "V4"]}
    raw = "We beat B by {v5}% on MNIST and by over 5–7% on CIFAR."
    assert margin_alignment(raw, "比 B 提高了 {v5}%，在 CIFAR 上则高出超过 5-7%。") is True
    assert margin_alignment(raw, "比 B 提高了 {v5}%，在 CIFAR 上是 5–7%。") is None
    assert margin_alignment(raw, "比 B 提升到 {v5}%，在 CIFAR 上提高了 5–7%。") is False
    assert margin_alignment("We beat B by 7% and by 7%.", "比 B 提高了 7%，准确率 7%。") is None


def test_a_percentile_comparison_is_not_an_improvement_margin():
    assert not needs_claim_review(
        "We outperform 90% of prior methods.", "我们优于 90% 的先前方法。"
    )
    assert not needs_claim_review(
        "We beat BASE by 3%. We exceed 90% of prior methods.",
        "我们比 BASE 高出 3%，优于 90% 的先前方法。",
    )
    assert not needs_claim_review(
        "We beat BASE. Training time is reduced by 20%.", "我们优于 BASE。训练时间降幅优于 20%。"
    )


def test_parenthetical_pairs_follow_their_measurement_even_when_clauses_move():
    source = "Saving 2.5 ms (a 10% reduction) on reads and 4 ms (a 15% reduction) on writes."
    assert not needs_claim_review(
        source, "写入节省 4 毫秒（减少 15%），读取节省 2.5 毫秒（减少 10%）。"
    )
    assert needs_claim_review(
        source, "写入节省 4 毫秒（减少 10%），读取节省 2.5 毫秒（减少 15%）。"
    )
    assert needs_claim_review(source, "节省 2.5ms（读取和 4ms 的降幅为 10%），写入降低了 15%。")
    # No evidence when the translator uses two parallel lists, or the
    # parenthesis only restates the correct absolute and relative savings.
    assert not needs_claim_review(source, "读写分别节省了 2.5ms 和 4ms，降幅为 10% 和 15%。")
    assert not needs_claim_review(source, "读取节省 10%（2.5ms），写入节省 15%（4ms）。")


def test_parenthetical_pairing_requires_distinct_unambiguous_anchors():
    source = "A used 8 kg (12% less) and B used 9 kg (2% less)."
    assert not needs_claim_review(source, "A 使用 8 kg（比 9 kg 少 12%，相差 2%）。")
    assert not needs_claim_review(
        source.replace("12%", "2%"), "A 使用 8 kg（少 2%），B 使用 9 kg（少 2%）。"
    )
    assert not needs_claim_review(source, "8 kg，9 kg（对照组少 12%，实验组少 2%）。")
    assert not needs_claim_review(
        source, "A 使用 8 kg（少 12%，95% 置信区间），B 使用 9 kg（少 2%）。"
    )


@pytest.mark.parametrize(
    "source, translation, review",
    [
        ("The delays were ∼ 12 and ∼ 28 ms.", "延迟为∼12 至 ∼28毫秒。", True),
        ("The delays were ∼ 12 and ∼ 28 ms.", "延迟分别为∼12 和 ∼28毫秒。", False),
        ("At 3.5 and 8.9 % loading.", "负荷为3.5–8.9%。", True),
        ("For 55 and\n60 kg.", "重量从55到60千克。", True),
        ("Between ∼ 12 and ∼ 28 ms.", "约为∼12至∼28毫秒。", False),
        ("Figs. 2 and 5.", "图2至5。", False),
        ("We used 52 and 70 ms, also 52 s.", "我们使用52至70毫秒，另有52秒。", False),
        ("The delays were 12 and 28 ms.", "延迟为112至28毫秒。", False),
        ("The delays were 12 and 28 ms.", "延迟为12至28.5毫秒。", False),
        ("Use 12 and 28 ms to cover all delays.", "采用12和28毫秒以覆盖所有延迟。", False),
    ],
)
def test_separate_readings_with_one_shared_unit_are_not_a_range(source, translation, review):
    assert needs_claim_review(source, translation) is review
