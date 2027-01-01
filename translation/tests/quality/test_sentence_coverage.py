import json
import re

import pytest

from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.provider.budget import CompletionUsage
from scisvc.provider.summary import translate_summary
from scisvc.quality.fields import (
    ACADEMIC_CHINESE_GUIDANCE,
    TITLE_COMPLETENESS_GUIDANCE,
    _validate_translation_field,
    has_unwanted_translation_prefix,
)
from scisvc.quality.language import required_han_count, source_was_echoed


def test_doubled_subject_and_lost_sentence_require_repair_not_silent_deletion():
    source = "For each input, we compute a weighted sum. We assign the scores to the tokens."
    with pytest.raises(ServiceError) as error:
        validate_paragraph(
            source, "对于每个输入，我们 我们将加权分数分配给各个词元。", required=True
        )
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert error.value.details == {"source_sentences": 2, "translated_sentences": 1}
    validate_paragraph(source, "对每个输入，我们计算加权和并把分数分配给词元。", required=True)
    validate_paragraph(source, "我们计算每个输入的加权和。我们将分数分配给词元。", required=True)


def test_sentence_completeness_rejects_dropped_sentences_and_accepts_merging():
    source = (
        "The encoder reads the input sequence and builds contextual representations. "
        "The decoder then generates the output one token at a time. "
        "Attention lets every position draw on the whole sequence. "
        "Training minimizes the cross entropy loss over the vocabulary. "
        "The resulting model generalizes well to unseen domains."
    )
    # Two of five sentences rendered at length: Han volume passes,
    # but whole claims are missing.
    with pytest.raises(ServiceError) as error:
        validate_paragraph(
            source,
            "编码器逐个读取输入序列中的每个标记，并为每个位置构建融合了"
            "周围上下文信息的稠密向量表示，这些表示随后被送入后续层继续处理。"
            "解码器则在已经生成的部分输出的基础上，逐个预测并生成下一个"
            "输出标记，直到产生结束符号为止，整个过程自回归地进行。",
            required=True,
        )
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert error.value.details == {"source_sentences": 5, "translated_sentences": 2}
    # Faithful renderings pass: one unit per sentence, semicolon
    # merging, and a caption-style trailing fragment.
    validate_paragraph(
        source,
        "编码器读取输入序列并构建上下文表示。解码器随后逐个生成输出标记。"
        "注意力使每个位置都能利用整个序列。训练最小化词表上的交叉熵损失。"
        "所得模型能很好地泛化到未见领域。",
        required=True,
    )
    validate_paragraph(
        source,
        "编码器读取输入序列并构建上下文表示；解码器随后逐个生成输出标记。"
        "注意力使每个位置都能利用整个序列；训练最小化词表上的交叉熵损失。"
        "所得模型能很好地泛化到未见领域",
        required=True,
    )
    # Abbreviations and decimals must not inflate the source count:
    # three real sentences rendered as two units stay above the line.
    abbreviated = (
        "Smith et al. report a gain of 3.5 points on the dev set. "
        "The gain holds across seeds, e.g. under different data orders. "
        "We therefore adopt the method for all remaining experiments."
    )
    validate_paragraph(
        abbreviated,
        "Smith 等人报告开发集上提升了 3.5 个百分点，该提升在不同随机种子下保持稳定。"
        "因此我们将其用于其余全部实验。",
        required=True,
    )
    # Short paragraphs are exempt: two source sentences may merge.
    validate_paragraph(
        "The model is fast. It is also accurate on every benchmark we tried.",
        "该模型速度很快，在我们尝试的每个基准上也都很准确。",
        required=True,
    )


async def test_title_abstract_prompt_states_marker_contract_and_repairs_value_duplication():
    # Real failure (2026-12-14 layer-4 chain): the title/abstract prompt
    # never explained protected markers, the model wrote a value beside
    # its marker, restoration doubled it, and the paid translation was
    # discarded with no repair. The prompt must state the contract and
    # a protected-content mismatch must get one bounded field repair.
    calls = []

    class StubBudget:
        def usage(self):
            return CompletionUsage(prompt_tokens=1, completion_tokens=1)

    class StubGateway:
        budget = StubBudget()

        async def complete(self, messages, request_kind, json_mode=False):
            calls.append((request_kind, messages))
            if request_kind == "title_abstract":
                payload = json.loads(messages[1]["content"])
                markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", payload["abstract"])
                assert markers
                abstract = "该方法将误差降低了 " + markers[0] + "17.5% 。"
                return json.dumps(
                    {"title": "少步扩散采样", "abstract": abstract}, ensure_ascii=False
                ), None
            assert request_kind == "title_abstract_repair"
            source = messages[1]["content"]
            assert "17.5%" not in source and "Few-Step" not in source
            markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", source)
            return "该方法将误差降低了 " + markers[0] + "。", None

    title, abstract, _usage = await translate_summary(
        StubGateway(),
        "Few-Step Diffusion Sampling",
        "The method reduces the error by 17.5% on the benchmark.",
    )
    assert title == "少步扩散采样"
    assert abstract == "该方法将误差降低了 17.5%。"
    assert [kind for kind, _ in calls] == ["title_abstract", "title_abstract_repair"]
    assert "protected-content markers" in calls[0][1][0]["content"]
    assert "Few-Step Diffusion Sampling" not in calls[0][1][0]["content"]
    assert set(json.loads(calls[0][1][1]["content"])) == {"title", "abstract"}
    assert ACADEMIC_CHINESE_GUIDANCE in calls[0][1][0]["content"]
    assert TITLE_COMPLETENESS_GUIDANCE in calls[0][1][0]["content"]
    assert ACADEMIC_CHINESE_GUIDANCE in calls[1][1][0]["content"]


def test_source_echo_detector_rejects_chinese_prefix_plus_unchanged_academic_text():
    source = (
        "We study uncertainty in image classification and compare a calibrated neural network "
        "with a standard Bayesian model across multiple datasets."
    )
    assert source_was_echoed(source, "简体中文译文：" + source)
    assert not source_was_echoed(
        source, "我们研究图像分类中的不确定性，并比较多个数据集上的校准神经网络。"
    )
    rich_source = (
        "<style id='1'>predictive softmax probabilities (</style><style id='3'>Guo et al.</style>"
    )
    rich_translation = "确定性测试译文。<style id='1'></style><style id='3'></style>"
    assert not source_was_echoed(rich_source, rich_translation)
    short_title = "Do Bayesian Neural Networks"
    assert not source_was_echoed(short_title, "简体中文译文：" + short_title)
    assert has_unwanted_translation_prefix("简体中文译文：" + short_title, short_title)
    with pytest.raises(ServiceError) as error:
        _validate_translation_field(short_title, "简体中文译文：" + short_title, "title")
    assert error.value.code == "MODEL_OUTPUT_INVALID"


def test_one_han_character_completes_a_short_math_instruction():
    source = "Let {v1}"
    translation = "令 {v1}"

    validate_paragraph(
        source,
        translation,
        layout_label="fallback_line",
        minimum_han_source="Let ",
    )

    assert required_han_count(source, layout_label="fallback_line") == 2


def test_formula_glosses_use_the_same_boundaries_for_coverage_and_repair():
    from scisvc.protection import protect
    from scisvc.quality.fields import _source_prose_sentence_count, _validate_sentence_completeness
    from scisvc.translation.pieces import _split_sentences

    definition = (
        "The first parameter (resp. Second parameter) defines the population mean "
        "(resp. Sample mean) used for these measurements (resp. The held out data)."
    )
    conclusion = "We apply the same normalization to both groups."
    source = definition + " " + conclusion
    assert _source_prose_sentence_count(source) == 2
    assert _split_sentences(protect(source)[0]) == [definition, conclusion]
    _validate_sentence_completeness(
        source, "两个参数分别对应总体均值和样本均值。两组采用相同的归一化方法。", "paragraph"
    )
    extra = " We publish the data. We record the estimates. Both methods improve results."
    with pytest.raises(ServiceError, match="omit whole sentences"):
        _validate_sentence_completeness(source + extra, "只报告了一项结果。", "paragraph")


@pytest.mark.parametrize("prefix", ["Dr.", "Prof.", "Mr.", "Ms.", "Mrs.", "Lee, a.k.a."])
def test_repair_keeps_the_name_with_its_prefix(prefix):
    from scisvc.protection import protect
    from scisvc.quality.fields import _source_prose_sentence_count
    from scisvc.text_shape import abbreviation_end
    from scisvc.translation.pieces import _split_sentences

    first = f"The same account belongs to {prefix} Rivera on the second list."
    second = "We removed all duplicate entries."
    source = f"{first} {second}"
    assert _split_sentences(protect(source)[0]) == [first, second]
    assert _source_prose_sentence_count(source) == 2
    assert abbreviation_end(first.partition(" Rivera")[0])


def test_measurement_and_acronym_periods_still_end_sentences():
    from scisvc.protection import protect
    from scisvc.text_shape import source_sentences

    text = "We trained on MR. The latency was 25 ms. We used MS. Results follow."
    assert list(source_sentences(text)) == [
        "We trained on MR.",
        "The latency was 25 ms.",
        "We used MS.",
        "Results follow.",
    ]
    protected, values = protect(text)
    assert "ms" in values.values()
    assert len(list(source_sentences(protected))) == 4
