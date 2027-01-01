import pytest

from scisvc.errors import ServiceError
from scisvc.inspection.english import _unchanged_english_run
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import protect, restore
from scisvc.quality.fields import (
    _validate_translation_field,
)
from scisvc.quality.language import _han_count, required_han_count
from scisvc.quality.residual import (
    _repeated_cjk_term_before_enumeration,
)


def test_url_protection_stops_at_glued_layout_placeholder():
    source = "http://example.edu/2018/04/03/attention.html{v3}In all cases we set the size."
    protected, markers = protect(source)
    # The URL and its glued placeholder are one marker; the prose
    # after the placeholder is never swallowed into it.
    assert list(markers.values()) == ["http://example.edu/2018/04/03/attention.html{v3}"]
    assert "In all cases" in protected
    assert restore(protected, markers) == source


def test_identifier_only_heading_passes_language_validation_unchanged():
    validate_paragraph("4.2 SQuAD v1.1", "4.2 SQuAD v1.1", layout_label="title", required=True)
    _validate_translation_field("4.2 SQuAD v1.1", "4.2 SQuAD v1.1", "title")


def test_translation_length_check_allows_natural_shorter_chinese_fragments():
    source = (
        "Benefits of BNNs. The Bayesian deep learning literature highlights "
        "attractive theoretical properties of Bayesian inference."
    )
    translated = "贝叶斯神经网络的益处。贝叶斯深度学习文献强调了贝叶斯推断的理论性质。"
    assert required_han_count(source) <= _han_count(translated)
    validate_paragraph(source, translated, required=True)


def test_identifier_fragments_do_not_raise_the_han_floor():
    # Word fragments glued to {vN} placeholders are parts of a
    # styled identifier, not prose: counting yw/idxs/i/yl demanded
    # 7 Han where a faithful rendering of the docstring line has 6,
    # failing batch, repair, and short-line repair alike (DPO).
    source = "Each pair of (yw{v1}idxs{v2}i{v3}yl{v4}idxs{v5}i{v6}) represents the"
    translated = "每对 (yw{v1}idxs{v2}i{v3}yl{v4}idxs{v5}i{v6}) 表示"
    assert required_han_count(source, layout_label="plain text") <= _han_count(translated)
    validate_paragraph(source, translated, layout_label="plain text", required=True)


def test_short_section_title_can_keep_acronym_and_heading_number():
    source = "E.2. IMDB Experiment"
    translated = "E.2. IMDB 实验"
    assert required_han_count(source, layout_label="title") == 2
    validate_paragraph(source, translated, layout_label="title", required=True)


def test_keyword_validation_allows_an_unchanged_proper_name():
    validate_paragraph(
        "New York, GPT-4, Ranking Models, Optimization, Retrieval",
        "New York，GPT-4，排序模型，优化，检索",
        layout_label="keyword_list",
        required=True,
    )
    with pytest.raises(ServiceError) as error:
        validate_paragraph(
            "New York, Ranking Models, Optimization, Retrieval",
            "New York，Ranking Models，优化，检索",
            layout_label="keyword_list",
            required=True,
        )
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    with pytest.raises(ServiceError) as single_term_error:
        validate_paragraph(
            "Optimization",
            "Optimization",
            layout_label="keyword_list",
            required=True,
        )
    assert single_term_error.value.code == "MODEL_OUTPUT_INCOMPLETE"


@pytest.mark.parametrize(
    ("source", "translated"),
    (
        (
            "Retrieval Models, Optimization, Graph Learning",
            "检索 models，优化，图学习",
        ),
        (
            "GPT-4 Models, Optimization, Graph Learning",
            "GPT-4 Models，优化，图学习",
        ),
    ),
)
def test_keyword_validation_does_not_exempt_mixed_script_or_acronym_prose(source, translated):
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, translated, layout_label="keyword_list", required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"


def test_concise_section_title_passes_but_an_abbreviation_does_not():
    source = "C. Martingale Posteriors: A Review"
    assert required_han_count(source, field="title") == 5
    assert required_han_count(source, layout_label="title") == 5
    _validate_translation_field(source, "C. 鞅后验综述", "title")
    validate_paragraph(source, "C. 鞅后验综述", layout_label="title", required=True)

    with pytest.raises(ServiceError) as error:
        _validate_translation_field(source, "C. 综述", "title")
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, "C. 综述", layout_label="title", required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"


def test_short_figure_and_page_break_fragments_can_translate_concisely():
    caption = "(a) IMDB martingale posterior evaluation."
    fallback = "In addition to the CIFAR-"
    assert required_han_count(caption, layout_label="figure_caption") == 2
    assert required_han_count(fallback, layout_label="fallback_line") == 2
    validate_paragraph(
        caption,
        "（a）IMDB 鞅后验评估。",
        layout_label="figure_caption",
        required=True,
    )
    validate_paragraph(fallback, "此外，除了 CIFAR-", layout_label="fallback_line", required=True)


def test_style_id_numbers_are_not_treated_as_paper_values():
    source = "We evaluate the model output and report the result."
    translated = "<style id='1'>我们评估模型输出</style><style id='3'>并报告结果。</style>"
    validate_paragraph(source, translated, required=True)


def test_repeated_placeholder_text_is_rejected_as_incomplete():
    source = "We evaluate the result across a calibrated dataset."
    with pytest.raises(ServiceError) as error:
        validate_paragraph(
            source,
            "语义内容占位。语义内容占位。语义内容占位。语义内容占位。",
            required=True,
        )
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"


def test_duplicated_chinese_term_before_enumeration_is_rejected_but_reduplication_is_allowed():
    source = "Theorem 1. Suppose Assumptions 1, 2, 3, and 4 hold."
    duplicated = "定理1。假设假设1、2、3、4均成立。"

    assert _repeated_cjk_term_before_enumeration(source, duplicated) == "假设"
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, duplicated, required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"

    assert _repeated_cjk_term_before_enumeration(source, "定理1。假设1、2、3、4均成立。") is None
    assert (
        _repeated_cjk_term_before_enumeration(
            "The method converges slowly.", "该方法可以慢慢收敛。"
        )
        is None
    )


def test_footnote_rows_with_emails_and_urls_translate_concisely():
    # Real ViT first-page footnotes: a few prose words mixed with
    # affiliation, email usernames, and a split URL. A faithful
    # translation cannot reach a Han threshold counted over every
    # letter of the identifiers that stay in English.
    contribution = (
        "{v1}equal technical contribution,{v2}equal advising "
        "Google Research, Brain Team{v3}adosovitskiy, neilhoulsby{v4}@google.com"
    )
    validate_paragraph(
        contribution,
        "{v1}同等技术贡献，{v2}同等指导 Google Research, Brain Team"
        "{v3}adosovitskiy, neilhoulsby{v4}@google.com",
        layout_label="plain text",
        required=True,
    )
    availability = (
        "{v1}Fine-tuning code and pre-trained models are available at "
        "https://github.com/ google-research/vision{v2}transformer"
    )
    validate_paragraph(
        availability,
        "{v1}微调代码和预训练模型可在 https://github.com/ "
        "google-research/vision{v2}transformer 获取",
        layout_label="abandon",
        required=True,
    )


def test_minimum_translation_length_scales_with_source_content():
    _validate_translation_field("A Bayesian Method", "贝叶斯方法", "title")
    _validate_translation_field("Dynamic Point Fields", "动态点场", "title")
    with pytest.raises(ServiceError) as error:
        _validate_translation_field("A Bayesian Method", "贝叶斯", "title")
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert required_han_count("Results", layout_label="title") == 1
    assert required_han_count("A long academic paragraph " * 12) > 40
    # Identifier-only rows have no prose to render into Han characters;
    # demanding any fails a faithful unchanged result deterministically.
    assert required_han_count("4.2 SQuAD v1.1", layout_label="title") == 0
    assert required_han_count("4.2 SQuAD v1.1", field="title") == 0
    assert required_han_count("#H #A LM (ppl) MNLI-m MRPC SST-2", layout_label="fallback_line") == 0
    assert required_han_count("3 Model Architecture", layout_label="title") >= 1
    assert required_han_count("2 Related Work", layout_label="title") >= 1
    assert required_han_count("HUMAN EVAL.", layout_label="fallback_line") >= 2
    assert required_han_count("HUMAN EVAL.", layout_label="plain text") >= 1
    assert required_han_count("CIFAR-100 VI", layout_label="fallback_line") == 0


def test_title_completeness_allows_concise_chinese_without_accepting_fragments():
    source = "Robust Scientific Paper Retrieval under Terminology Shift"
    _validate_translation_field(source, "术语偏移下的稳健科学论文检索", "title")
    with pytest.raises(ServiceError) as error:
        _validate_translation_field(source, "检索", "title")
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"


def test_unpunctuated_title_case_sentence_with_an_inflected_predicate_is_prose():
    source = "The Model Learns From Graph Data"
    partial = "该模型能够从图数据中学习。Learns From Graph Data"

    assert required_han_count(source) > 0
    with pytest.raises(ServiceError) as unchanged_error:
        validate_paragraph(source, source, required=True)
    assert unchanged_error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    with pytest.raises(ServiceError) as partial_error:
        validate_paragraph(source, partial, required=True)
    assert partial_error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert _unchanged_english_run([source], [source])[0] > 0


def test_protection_keeps_residual_prose_prefix_visible():
    protected, markers = protect("corresponding2D representation")

    assert "corresponding" in protected
    assert "corresponding" not in " ".join(markers.values())
    assert list(markers.values()) == ["2D"]


@pytest.mark.parametrize(
    ("source", "visible_word", "protected_value"),
    [
        # Closed-class words welded to a quantity by extraction.
        ("the values are close to1 in every run", "to", "1"),
        ("The10,000 dimension is used", "The", "10,000"),
        ("Figure3 shows the loss", "Figure", "3"),
        ("Theorem4.1 states the bound", "Theorem", "4.1"),
        # Modifier suffixes hyphenated to an identifier core.
        ("on L2-regularized multi-class data", "regularized", "L2"),
        ("COVID-19-positive cases", "positive", "COVID-19"),
        ("a resnet-50-based model", "based", "resnet-50"),
        # A style boundary hiding the weld from the raw text.
        ("The<style id='1'>10,000</style> dimension", "The", None),
        ("on L2-<style id='1'>regularized</style> data", "regularized", None),
    ],
)
def test_protection_splits_prose_glued_onto_values(source, visible_word, protected_value):
    protected, markers = protect(source)

    assert visible_word in protected
    assert visible_word not in " ".join(markers.values())
    if protected_value is not None:
        assert protected_value in markers.values()


@pytest.mark.parametrize(
    "source",
    [
        "the GPT-4o-mini model",
        "the phi-3-mini model",
        "the llama-3.1-instruct model",
        "the ViT-L/16 backbone",
        "the 1/3-MMS guarantee",
        "the Qwen3.5 baseline",
        "the As2O3 compound",
        "the In2O3 compound",
        "the alpha-1-antitrypsin level",
    ],
)
def test_protection_keeps_digit_bearing_identifiers_whole(source):
    # No prose morphology, no split: name suffixes without derivational
    # endings and letter-digit continuations stay one protected value.
    protected, markers = protect(source)

    identifier = source.split()[1]
    assert identifier in markers.values()
    assert identifier not in protected


def test_retained_proper_name_counts_toward_heading_completeness():
    # A capital-typeset heading whose faithful rendering keeps the
    # model name unchanged has fewer Han characters than the
    # letter-derived floor; batch and repair both failed this shape
    # deterministically on a real paper. Proper-name retention is
    # rendered content, not untranslated prose.
    source = "4.5INSPECTING VISION TRANSFORMER"
    validate_paragraph(source, "4.5 审视视觉 Transformer", required=True)
    validate_paragraph(source, "4.5 检视视觉变换器", required=True)
    # Dropping the name entirely still fails, with structural
    # counts recorded for diagnosis (no text retained).
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, "4.5 审视视觉", required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert error.value.details == {
        "han_characters": 4,
        "required_han_characters": 6,
        "retained_name_credit": 0,
    }
    # Leaving the heading in capital-typeset prose form earns no
    # credit and is rejected as an echo, not accepted as retention.
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, "4.5 审视 INSPECTING VISION TRANSFORMER", required=True)
    assert error.value.code == "MODEL_LANGUAGE_MISMATCH"
    # Retained names cannot substitute for dropped prose in a
    # longer paragraph: credit is capped well below the deficit.
    with pytest.raises(ServiceError) as error:
        validate_paragraph(
            "The Transformer encoder reads the input sequence and builds "
            "contextual representations for every position in the sequence.",
            "Transformer 编码器读取输入。",
            required=True,
        )
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert error.value.details["retained_name_credit"] == 2


def test_retained_operators_do_not_turn_a_complete_translation_into_an_echo():
    from scisvc.quality.language import retained_name_credit

    source = (
        "The lower the ECE, the more reliable the output softmax probabilities are; "
        "the SGD solution has been often found to be overconfident in its predictive "
        "softmax probabilities."
    )
    zh = "ECE 越低，输出的 softmax 概率就越可靠；人们常发现，SGD 解的预测 softmax 概率过度自信。"
    validate_paragraph(source, zh, required=True)
    assert retained_name_credit(source, zh, 27) == 2
    assert retained_name_credit(source, zh + " softmax softmax", 27) == 2
    assert retained_name_credit(source, "solution probabilities", 27) == 0
    with pytest.raises(ServiceError):
        validate_paragraph(source, "ECE 越低，softmax 越可靠。", required=True)
    with pytest.raises(ServiceError):
        validate_paragraph(source, "译文：" + source, required=True)


def test_numbered_caption_has_one_locator_and_a_continuous_content_threshold():
    pairs = [
        (
            "Figure 8: Interface for independent validation of predictions.",
            "图 8：预测结果的独立验证界面。",
        ),
        (
            "Fig. 8: Interface for independent validation of predictions.",
            "图 8：预测结果的独立验证界面。",
        ),
        (
            "Table 11: Independent assessment of proposed interventions.",
            "表 11：所提干预措施的独立评估。",
        ),
    ]
    for source, translation in pairs:
        label = "table_caption" if source.startswith("Table") else "figure_caption"
        validate_paragraph(source, translation, layout_label=label, required=True)
        with pytest.raises(ServiceError):
            validate_paragraph(
                source, translation[:5] + "概况。", layout_label=label, required=True
            )
    a, b = (required_han_count(s, layout_label="figure_caption") for s, _ in pairs[:2])
    assert a == b
    assert (
        required_han_count(
            "Table 1: Human evaluations of annotated examples.", layout_label="table_caption"
        )
        >= 7
    )


def test_numbered_caption_with_prose_is_not_an_optional_short_fragment():
    from scisvc.classification.decision import classify_row

    row = "Table 3: Common operators"
    assert classify_row(row, "table_caption").should_translate
    with pytest.raises(ServiceError):
        validate_paragraph(row, row, layout_label="table_caption", required=True)


@pytest.mark.parametrize(
    ("source", "complete", "cut"),
    [
        ("Table 7: Performance comparison", "表 7：性能对比", "表 7：对比"),
        ("Fig. 3. Confidence interval", "图 3. 置信区间", "图 3. 区间"),
        ("Figure 2: Classification map", "图 2：分类图", "图 2：图"),
        ("Figure 6: Training time and peak memory", "图 6：训练时间与峰值内存", "图 6：训练时间"),
        ("Fig. 1: GPU and CPU", "图 1：GPU 与 CPU", "图 1：GPU CPU"),
    ],
)
def test_caption_length_uses_description_evidence_across_layouts(source, complete, cut):
    for layout in ("figure_caption", "table_caption", "table_footnote", "fallback_line"):
        validate_paragraph(source, complete, layout_label=layout, required=True)
        with pytest.raises(ServiceError, match="appears incomplete"):
            validate_paragraph(source, cut, layout_label=layout, required=True)


def test_caption_number_and_capitalization_do_not_change_description_length():
    lengths = {
        required_han_count(label + " Comparison of initialization strategies", layout_label=layout)
        for label in (
            "Table 1:",
            "TABLE IV:",
            "Fig. 3b.",
            "Figure S3:",
            "<style id='2'>Fig. 2:</style>",
        )
        for layout in ("table_caption", "table_footnote", "figure_caption")
    }
    assert len(lengths) == 1 and lengths.pop() >= 7


@pytest.mark.parametrize(
    ("source", "translated"),
    [
        ("(iv) the dimensionality of the system.", "(iv) 系统的维度。"),
        ("(b) the distribution of the features;", "（b）特征的分布；"),
    ],
)
def test_enumerated_nouns_do_not_charge_the_index_and_articles(source, translated):
    validate_paragraph(source, translated, layout_label="plain text", required=True)
    with pytest.raises(ServiceError):
        validate_paragraph(source, "（b）特征。", layout_label="plain text", required=True)
    assert required_han_count(source + " A second complete sentence.") >= 9
