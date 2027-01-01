import pytest

from scisvc.classification.decision import classify_row
from scisvc.errors import ServiceError
from scisvc.inspection.english import _unchanged_english_run
from scisvc.paragraph_validation import _paper_title_echoed, validate_paragraph
from scisvc.quality.language import required_han_count, source_was_echoed
from scisvc.quality.residual import (
    _untranslated_english_fragments,
)


def test_direct_parenthetical_source_term_gloss_is_valid_but_generic_residue_is_not():
    source = "We train a random forest on the available samples."
    translated = "我们在可用样本上训练随机森林（random forest）。"

    assert _untranslated_english_fragments(source, translated) == []
    validate_paragraph(source, translated, required=True)
    assert _unchanged_english_run([source], [translated]) == (0, "", -1, -1)

    expanded_gloss = "我们在可用样本上训练随机森林（random forest method）。"
    assert _untranslated_english_fragments(source, expanded_gloss)
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, expanded_gloss, required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert _unchanged_english_run([source], [expanded_gloss])[0] > 0


def test_parenthetical_clause_is_not_accepted_as_a_technical_term_gloss():
    source = "The result is highly accurate."
    translated = "\u7ed3\u679c\u9ad8\u5ea6\u51c6\u786e\uff08highly accurate\uff09\u3002"

    assert "highly accurate" in _untranslated_english_fragments(source, translated)
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, translated, required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert _unchanged_english_run([source], [translated])[0] > 0

    clause_source = "We train a random forest."
    clause_translation = (
        "\u6211\u4eec\u8bad\u7ec3\u968f\u673a\u68ee\u6797\uff08we train a random forest\uff09\u3002"
    )
    assert "we train a random forest" in _untranslated_english_fragments(
        clause_source, clause_translation
    )


def test_parenthetical_gloss_requires_adjacent_chinese_and_balanced_parens():
    source = "We train a random forest on the available samples."

    without_nearby_han = "We train a random forest on available samples (random forest)."
    unbalanced = "我们训练随机森林（random forest。"

    assert _untranslated_english_fragments(source, without_nearby_han)
    assert _untranslated_english_fragments(source, unbalanced)


@pytest.mark.parametrize(
    ("phrase", "meaning"),
    [("parameter drift", "参数漂移"), ("energy budget.", "能量预算")],
)
def test_gloss_can_repeat_the_papers_own_short_label(phrase, meaning):
    source = f"We call the measured quantity “{phrase}” in this experiment."
    translated = f"我们在本实验中将测量的量称为“{meaning}”（{phrase}）。"
    assert not _untranslated_english_fragments(source, translated)
    validate_paragraph(source, translated, required=True)
    assert _unchanged_english_run([source], [translated]) == (0, "", -1, -1)
    assert _untranslated_english_fragments(source, translated + " " + phrase)
    assert _untranslated_english_fragments(source, translated.replace("（", "。（"))


def test_a_gloss_cannot_stitch_terms_across_a_number_or_sentence():
    from scisvc.quality.phrases import _without_valid_parenthetical_glosses

    translated = "我们使用了学习算法（learning algorithm）。"
    split = "We study learning. Algorithm design follows."
    numbered = "We study learning 3 algorithm variants."
    for source in (split, numbered):
        assert _without_valid_parenthetical_glosses(source, translated) == translated
    assert _untranslated_english_fragments(numbered, translated)
    assert not _untranslated_english_fragments(
        "We use the <style id='1'>learning</style> algorithm.", translated
    )


def test_residual_checker_rejects_an_unchanged_source_backed_two_word_phrase():
    source = "The model predicts labels accurately."
    translated = "该模型准确预测标签。predicts labels"

    assert _untranslated_english_fragments(source, translated) == ["predicts labels"]
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, translated, required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert _unchanged_english_run(
        [source],
        ["predicts labels", "该模型准确预测标签。"],
    ) == (2, "predicts labels", 0, 2)


def test_residual_checker_rejects_a_title_cased_clause_left_in_chinese_prose():
    source = "The method then predicts graph labels accurately."
    translated = "该方法能够准确预测图表标签。Predicts Graph Labels Accurately"

    residuals = _untranslated_english_fragments(source, translated)
    assert any("predicts graph labels accurately" in residual for residual in residuals)
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, translated, required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"


def test_title_case_paper_title_cannot_be_echoed_after_a_chinese_translation():
    source = "Robust Methods Improve Image Recognition"
    translated = "鲁棒方法能够提升图像识别能力：Robust Methods Improve Image Recognition"

    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, translated, layout_label="title", required=True)

    assert error.value.code == "MODEL_LANGUAGE_MISMATCH"


@pytest.mark.parametrize(
    ("source", "translated"),
    [
        (
            "Robust Methods Improve Image Recognition",
            "鲁棒方法能够提升图像识别能力：Improve Image Recognition",
        ),
        (
            "Robust Methods Improve Visual Recognition",
            "鲁棒方法提升 Visual Recognition",
        ),
        ("Graph Learning", "图表示学习：Graph Learning"),
    ],
)
def test_partial_title_case_paper_title_cannot_be_left_untranslated(source, translated):
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, translated, layout_label="title", required=True)

    assert error.value.code == "MODEL_LANGUAGE_MISMATCH"


def test_paper_title_checker_allows_a_retained_dataset_name_in_a_heading():
    # Real CVPR 2026 heading: the only prose is "Results on"; the
    # dataset identifier must stay in English, so the faithful
    # translation was rejected as a copied suffix and the whole
    # 11-page paper failed the coverage gate.
    for source, translated in [
        ("4.3. Results on ImageNet-LT", "4.3. ImageNet-LT上的结果"),
        ("4.4. Results on Places-LT", "4.4. Places-LT 上的结果"),
    ]:
        assert not _paper_title_echoed(source, translated)
        validate_paragraph(source, translated, layout_label="title", required=True)
    # The unchanged heading is still an echo.
    assert _paper_title_echoed("4.3. Results on ImageNet-LT", "4.3. Results on ImageNet-LT")


def test_paper_title_checker_allows_a_retained_entity_in_a_translated_longer_title():
    source = "A New Approach Improves Retrieval from The New York Times"
    translated = "一种新方法改进检索，并与 The New York Times 相关。"

    assert not _paper_title_echoed(source, translated)
    validate_paragraph(source, translated, layout_label="title", required=True)


def test_paper_title_checker_allows_a_proper_name_suffix_without_flagging_its_tail():
    source = "A Survey of The New York Times"
    translated = "一项关于 The New York Times 的调查"

    assert not _paper_title_echoed(source, translated)
    validate_paragraph(source, translated, layout_label="title", required=True)


def test_title_case_natural_prose_requires_translation_and_rejects_partial_echoes():
    source = "The Model Improves Robust Estimators Across Every Dataset."
    translated = "该模型能够提升鲁棒估计器的效果，并在每个数据集上表现良好。Improves Robust"

    assert source_was_echoed(source, source)
    assert required_han_count(source) > 0
    with pytest.raises(ServiceError) as unchanged_error:
        validate_paragraph(source, source, required=True)
    assert unchanged_error.value.code == "MODEL_LANGUAGE_MISMATCH"

    assert _untranslated_english_fragments(source, translated) == ["improves robust"]
    with pytest.raises(ServiceError) as partial_error:
        validate_paragraph(source, translated, required=True)
    assert partial_error.value.code == "MODEL_OUTPUT_INCOMPLETE"


def test_required_numbered_title_case_heading_cannot_be_returned_unchanged():
    heading = "3 Model Architecture"

    assert classify_row(heading).should_translate
    assert required_han_count(heading) == 0
    with pytest.raises(ServiceError) as error:
        validate_paragraph(heading, heading)
    assert error.value.code == "MODEL_LANGUAGE_MISMATCH"


@pytest.mark.parametrize(
    "source, translation",
    [("q-values", "q 值"), ("F value", "F值"), ("Y-axis", "Y 轴"), ("p-values", "p值")],
)
def test_compact_symbol_heading_accounts_for_both_elements(source, translation):
    validate_paragraph(source, translation, layout_label="title", required=True)
    for wrong in ("值", "U值", "F表", "Y值", "p轴", source):
        with pytest.raises(ServiceError):
            validate_paragraph(source, wrong, layout_label="title", required=True)
    with pytest.raises(ServiceError):
        validate_paragraph("Corrected " + source, translation, layout_label="title", required=True)
