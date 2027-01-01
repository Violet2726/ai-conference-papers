import pytest

from scisvc.classification.decision import classify_row
from scisvc.errors import ServiceError
from scisvc.inspection.english import _unchanged_english_run
from scisvc.paragraph_validation import validate_paragraph
from scisvc.quality.residual import (
    _untranslated_english_fragments,
)
from scisvc.quality.rich_text import visible_prose
from scisvc.text_normalization import comparison_surface, without_engine_apparatus


@pytest.mark.parametrize(
    ("source", "candidate", "fragments"),
    [
        (
            "The chance is .10 versus .20.",
            "该概率为 .10 versus .20。",
            ["versus"],
        ),
        (
            "Our score is .10 below the previous baseline.",
            "我们的得分为 .10 below previous baseline。",
            ["below", "previous baseline"],
        ),
        (
            "Predict 2.25 and observe 1.50.",
            "预测值为 2.25，andobserve 1.50。",
            ["and observe"],
        ),
        (
            "The editor returned 39,896 usable revisions.",
            "编辑器 returned 39,896 份可用修订。",
            ["returned"],
        ),
        (
            "The embedding is fused with the corresponding2D representation.",
            "嵌入与 corresponding2D 表示融合。",
            ["corresponding"],
        ),
        (
            "The camera is at this location.",
            "相机位于 a t 位置。",
            ["at"],
        ),
        (
            "a t",
            "一个 t",
            ["at"],
        ),
    ],
)
def test_short_untranslated_english_prose_is_rejected(source, candidate, fragments):
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, candidate, required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert error.value.details == {"untranslated_english_fragments": fragments}


def test_short_residue_check_ignores_identifiers_and_math_terms():
    validate_paragraph(
        "The Qwen3.5 baseline uses log(U) and reports .95.",
        "Qwen3.5 基线使用 log(U)，报告值为 .95。",
        required=True,
    )


def test_untranslated_camelcase_rank_cutoff_heading_is_rejected():
    source = "Supervised Rank Cutoff"
    classification = classify_row(source, "title")

    assert classification.should_translate
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, "监督式 RankCutoff", layout_label="title")
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert error.value.details == {"untranslated_english_fragments": ["rankcutoff"]}
    validate_paragraph(source, "监督式排序截断", layout_label="title")


def test_layout_split_versus_before_decimal_is_translatable_and_rejected_if_unchanged():
    source = "versus .93"
    classification = classify_row(source, "plain text")

    assert classification.evidence == "short_fragment"
    assert classification.should_translate
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, source, layout_label="plain text")
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"


def test_residual_checker_sees_prose_next_to_protected_numeric_text():
    assert _untranslated_english_fragments(
        "The corresponding 2D representations are fused.",
        "这些表征与 corresponding2D 表征融合。",
    ) == ["corresponding"]


def test_residual_checker_sees_prose_glued_onto_values():
    # The check scans raw text with the glue morphology, not through
    # protect(): a word welded onto a value must be residue when it
    # survives, even though protection once hid it from both sides.
    assert _untranslated_english_fragments(
        "The values are close to1 in every run.",
        "每次运行的数值都接近 to1。",
    ) == ["to"]
    assert _untranslated_english_fragments(
        "The10,000 dimension is used for the embedding.",
        "嵌入所使用的维度为 The10,000。",
    ) == ["the"]
    assert _untranslated_english_fragments(
        "We train on L2-regularized multi-class data.",
        "我们在 L2-regularized 多分类数据上训练。",
    ) == ["regularized"]
    assert _untranslated_english_fragments(
        "Figure3 shows the training loss.",
        "Figure3 显示训练损失。",
    ) == ["figure"]
    # Faithful renderings and retained identifiers are not residue,
    # and a parenthetical English gloss after Han stays terminology.
    assert (
        _untranslated_english_fragments(
            "We train on L2-regularized multi-class data.",
            "我们在 L2 正则化多分类数据上训练。",
        )
        == []
    )
    assert (
        _untranslated_english_fragments(
            "We train on L2-regularized multi-class data.",
            "我们在 L2 正则化（L2-regularized）多分类数据上训练。",
        )
        == []
    )
    assert (
        _untranslated_english_fragments(
            "The GPT-4o-mini model reads As2O3 spectra.",
            "GPT-4o-mini 模型读取 As2O3 光谱。",
        )
        == []
    )
    validate_paragraph(
        "We train on L2-regularized multi-class data.",
        "我们在 L2 正则化多分类数据上训练。",
        required=True,
    )
    with pytest.raises(ServiceError) as error:
        validate_paragraph(
            "The values are close to1 in every run.",
            "每次运行的数值都接近 to1。",
            required=True,
        )
    assert error.value.details == {"untranslated_english_fragments": ["to"]}


def test_residual_checker_flattens_style_split_words():
    assert _untranslated_english_fragments(
        "Our project is available at https://example.com.",
        '我们的项目可通过 a<style id="1">t</style> https://example.com。',
    ) == ["at"]


def test_residual_checker_separates_prose_glued_to_url_after_style_flattening():
    assert _untranslated_english_fragments(
        "Our project homepage is available at https://example.com.",
        '我们的项目主页见at<style id="9">https://example.com</style>。',
    ) == ["at"]


def test_residual_checker_detects_a_glued_unchanged_source_clause():
    source = "To derive a bound of the objective gap E[F(x_T) - F(x*)]"
    translated = "为了推导目标间隙 Toderiveaboundoftheobjectivegap E[F(x_T) - F(x*)]"

    assert _untranslated_english_fragments(source, translated) == [
        "to derive a bound of the objective gap"
    ]
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, translated, required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"


def test_residual_checker_does_not_treat_proper_names_as_glued_prose():
    assert (
        _untranslated_english_fragments(
            "The ALEXR model uses SGD for graph optimization.",
            "ALEXR 模型使用 SGD 进行图优化。",
        )
        == []
    )


def test_residual_checker_allows_retained_title_case_names_and_titles():
    source = "We compare our method with Attention Is All You Need."
    translated = "我们将方法与 Attention Is All You Need 进行比较。"

    assert _untranslated_english_fragments(source, translated) == []
    validate_paragraph(source, translated, required=True)

    source = "The study follows A New Hope."
    translated = "该研究遵循 A New Hope。"
    assert _untranslated_english_fragments(source, translated) == []
    validate_paragraph(source, translated, required=True)

    source = "We compare A New Hope, a new hope."
    translated = "我们比较 A New Hope，a new hope。"
    assert _untranslated_english_fragments(source, translated) == ["new"]


def test_residual_checker_folds_diacritic_split_retained_names():
    # CLIP gen-0700: extraction detached the ä glyphs of a citation
    # surname on both surfaces -- "K \u0308arkk \u0308ainen" in the
    # tracking record, "K¨ arkk¨ ainen" in the rendered PDF -- so the
    # capital K stood isolated and the lowercase fragments "arkk" /
    # "ainen" read as untranslated prose, failing a faithful
    # paragraph deterministically. Every extracted form of the name,
    # and any pairing of forms across the two surfaces, is the same
    # retained title-case word.
    source = (
        "In this section, we provide preliminary analysis of some of "
        "the biases in CLIP, using bias probes inspired by those "
        "outlined in Buolamwini & Gebru (2018) and {name} & Joo (2019)."
    )
    translated = (
        "本节中，我们使用受 Buolamwini & Gebru (2018）和 {name} & Joo "
        "(2019）中所概述的方法启发的偏差探测，对 CLIP 中的一些偏差"
        "进行了初步分析。"
    )
    forms = [
        "Kärkkäinen",
        "Ka\u0308rkka\u0308inen",
        "K \u0308arkk \u0308ainen",
        "K¨ arkk¨ ainen",
        "K¨arkk¨ainen",
        # CLIP gen-1345: the same surname with style runs and the
        # diaeresis itself hidden behind engine placeholders, as the
        # tracking record serializes it; the coverage gate strips
        # placeholders before validating, which used to manufacture
        # the lowercase pair "arkk ainen" out of the fragments.
        "K <style id='1'>¨arkk</style> <style id='2'>¨ainen</style>",
        "K¨<style id='1'> arkk</style><style id='2'>¨ ainen</style>",
        "<style id='11'>K</style>{v13}<style id='14'>arkk</style>{v16}<style id='17'>ainen</style>",
        "K{v1}arkk{v2}ainen",
    ]
    for source_form in forms:
        for output_form in forms:
            assert (
                _untranslated_english_fragments(
                    source.format(name=source_form),
                    translated.format(name=output_form),
                )
                == []
            )
            assert (
                _untranslated_english_fragments(
                    without_engine_apparatus(source.format(name=source_form)),
                    without_engine_apparatus(translated.format(name=output_form)),
                )
                == []
            )
            assert (
                _untranslated_english_fragments(
                    visible_prose(source.format(name=source_form)),
                    visible_prose(translated.format(name=output_form)),
                )
                == []
            )
    validate_paragraph(
        source.format(name="K \u0308arkk \u0308ainen"),
        translated.format(name="K¨ arkk¨ ainen"),
        required=True,
    )
    assert (
        _unchanged_english_run(
            [source.format(name="K \u0308arkk \u0308ainen")],
            [translated.format(name="K¨ arkk¨ ainen")],
        )[0]
        == 0
    )

    # Folding is not an escape hatch: prose leaked beside a
    # diacritic-bearing name, or a leaked sentence whose own words
    # carry diacritics, is still source-backed residue.
    assert _untranslated_english_fragments(
        source.format(name="K \u0308arkk \u0308ainen"),
        "本节中，using bias probes inspired by those outlined in K¨ arkk¨ ainen & Joo。",
    )
    assert _untranslated_english_fragments(
        "The café model improves accuracy on every benchmark dataset.",
        "该模型 improves accuracy on every benchmark，café 数据集除外。",
    )
    assert (
        _unchanged_english_run(
            ["The café model improves accuracy on every benchmark dataset we evaluate."],
            ["The café model improves accuracy on every benchmark dataset we evaluate."],
        )[0]
        > 0
    )
    # Apparatus joining is not an escape hatch either: a placeholder
    # spaced from its neighbours separates words, so prose leaked
    # around one is still a source-backed pair, and a mark spaced on
    # both sides never glues two words into one.
    assert _untranslated_english_fragments(
        "The {v1} model improves accuracy on every benchmark dataset.",
        "该 {v1} model improves accuracy on every benchmark。",
    )
    assert comparison_surface("the {v1} model") == "the {v1} model"
    assert comparison_surface("word <style id='1'>word</style>") == (
        "word <style id='1'>word</style>"
    )
    assert comparison_surface("arkk ¨ ainen") == "arkk  ainen"


def test_figure_spacing_does_not_join_prose_or_split_accented_names():
    gap = " " * 37 + "\n "
    labels = f"N Customers{gap}D Depots M Agents\nθ"
    assert comparison_surface(labels) == labels
    assert comparison_surface(f"K{gap}¨arkk¨{gap}ainen") == "Karkkainen"
    assert comparison_surface(f"K</style>{gap}<style>¨arkkainen") == "Karkkainen"
    assert comparison_surface(f"the{gap}{{v1}} model") == f"the{gap}{{v1}} model"


def test_residual_checker_allows_a_retained_entity_fragment_but_not_a_partial_paper_title():
    source = "The New York Times Annotated Corpus is used."
    translated = "实验中使用了 The New York Times 注释语料库。"

    assert _untranslated_english_fragments(source, translated) == []
    validate_paragraph(source, translated, required=True)

    title = "Robust Methods Improve Image Recognition"
    partial_title = "鲁棒方法能够提升图像识别能力：Improve Image Recognition"
    with pytest.raises(ServiceError) as error:
        validate_paragraph(title, partial_title, layout_label="title", required=True)
    assert error.value.code == "MODEL_LANGUAGE_MISMATCH"


def test_residual_checker_rejects_copied_ordinary_title_case_prose():
    source = "The Model Uses A Robust Estimator And Improves Accuracy Across Tasks"
    translated = f"模型的效果如下：{source}。"
    residuals = _untranslated_english_fragments(source, translated)

    assert residuals
    assert "uses" in residuals
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, translated, required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"


def test_residual_checker_rejects_an_isolated_common_english_verb():
    source = "The model uses a robust estimator."
    translated = "该模型 uses 鲁棒估计器。"

    assert _untranslated_english_fragments(source, translated) == ["uses"]
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, translated, required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"


def test_residual_checker_catches_an_unlisted_adverb_without_flagging_a_noun_term():
    source = "The model is highly accurate."
    translated = "该模型 highly 准确。"

    assert _untranslated_english_fragments(source, translated) == ["highly"]
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, translated, required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert _unchanged_english_run([source], [translated])[0] > 0

    assert (
        _untranslated_english_fragments(
            "The package supports assembly.",
            "该软件包支持 assembly。",
        )
        == []
    )
    assert (
        _untranslated_english_fragments(
            "The software is assembly driven.",
            "该软件由 assembly 驱动。",
        )
        == []
    )


def test_residual_checker_rejects_a_source_backed_copula_adjective_tail():
    source = "The result is good."
    translated = "结果 is good。"

    assert _untranslated_english_fragments(source, translated) == ["is good"]
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, translated, required=True)
    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert _unchanged_english_run([source], [translated]) == (2, "is good", 0, 2)


def test_compound_requires_source_match_and_chinese_context():
    from scisvc.quality.names import without_retained_labels

    label = "Needle-in-a-Haystack"
    source = f"We used the {label} retrieval benchmark."
    translated = f"我们使用 {label} 检索基准。"
    assert label not in without_retained_labels(source, translated)
    assert label in without_retained_labels(source, source)
    assert label not in without_retained_labels(f"A {label} was found.", translated)
    assert label in without_retained_labels(source, translated * 2)
    ordinary = "A-very-ordinary-time"
    assert ordinary in without_retained_labels(ordinary, f"译文 {ordinary}")
    assert label in without_retained_labels("We ran another test.", translated)


@pytest.mark.parametrize("reference", ["(Rao et al., 2021)", "[25]", "(LabX, 2023)"])
def test_a_cited_multiword_identifier_survives_only_with_its_own_reference(reference):
    from scisvc.quality.names import without_retained_labels

    name = "News-is-all-you-read-mini"
    source = f"We use the {name} {reference} dataset for testing."
    translated = f"采用 {name} {reference} 数据集进行测试。"
    assert name not in without_retained_labels(source, translated)
    assert not _untranslated_english_fragments(source, translated)
    assert name in without_retained_labels(source, translated + translated)
    assert name in without_retained_labels(source, translated.replace(reference, "[29]"))
    assert name in without_retained_labels(source, translated.replace(reference, ""))
    assert name in without_retained_labels(source.replace(name, name.upper()), translated)
    assert name in without_retained_labels(source, source)
    assert _untranslated_english_fragments(
        source, translated.replace("数据集进行测试", "dataset for testing 进行测试")
    )


def test_cited_names_keep_wrapped_identifiers_but_do_not_consume_other_prose():
    from scisvc.quality.names import without_retained_labels

    name = "Answers-for-everyone-small"
    source = f"We test {name} (<style id='2'>Yang</style>, 2020) in the wild."
    translation = "我们使用 Answers-\nfor-everyone-small （Yang，2020）进行实验。"
    assert "Answers" not in without_retained_labels(source, translation)
    assert "Answers" in without_retained_labels(source, translation.replace("2020", "2021"))
    title = "Needle-in-a-Haystack [2]"
    assert title in without_retained_labels(title, f"采用 {title}。另见 {title}。")


def test_lowercase_phrases_need_contiguous_evidence_and_two_content_words():
    source = "The output of training is used to derive this bound."
    assert "output of training" in _untranslated_english_fragments(
        source, "我们将 output of training 用于推导该界限。"
    )
    for translated in (
        "我们将训练输出（output of training）用于推导该界限。",
        "我们将 Output of Training 用于推导该界限。",
        "我们将 output-of-training 用于推导该界限。",
        "我们将 output 以及另外的 of training 用于推导该界限。",
    ):
        assert "output of training" not in _untranslated_english_fragments(source, translated)
    assert not _untranslated_english_fragments(
        "We use BLUE together with the word blue for testing.",
        "我们用 BLUE 以及单词 blue for testing 进行测试。",
    )


def test_subscripted_function_is_not_a_preposition():
    f = "A<style id='7'>T</style>(·)"
    source = f"Let the performance metric be denoted as {f}."
    assert _untranslated_english_fragments(source, f"性能指标记为 {f}。") == []
    padded = f.replace("T<", "T <")
    assert _untranslated_english_fragments(source, f"性能指标记为 {padded}。") == []
    assert _untranslated_english_fragments(
        "The camera is at this position.", "摄像机位于 at 此处。"
    ) == ["at"]


def test_inequalities_do_not_hide_prose_from_classification_or_final_inspection():
    from scisvc.classification.surface import plain_text

    source = (
        "We prove that when a < b, the modified approach fails to converge "
        "if the threshold is reset and c > d."
    )
    partial = (
        "我们证明，当 a < b，the modified approach fails to converge "
        "if the threshold is reset 且 c > d。"
    )
    assert plain_text(source) == source
    assert classify_row("x < y. We compare two independent experiments. z > 0.").should_translate
    assert (
        plain_text("x < y. <style id='4'>We compare</style> a > b.") == "x < y. We compare a > b."
    )
    with pytest.raises(ServiceError, match="untranslated"):
        validate_paragraph(source, partial, required=True)
    assert _unchanged_english_run([source], [partial])[0] > 0
    complete = "我们证明，当 a < b 时，若重设阈值且 c > d，则修正后的方法无法收敛。"
    validate_paragraph(source, complete, required=True)
    assert not _unchanged_english_run([source], [complete])[0]


def test_an_explicit_full_name_and_its_matching_initials_can_stay_together():
    from scisvc.quality.names import without_retained_labels

    src = "We use Online Reviews (OR) for evaluation."
    assert "Online Reviews" not in without_retained_labels(
        src, "我们使用在线评论（Online Reviews，OR）评测。"
    )
    assert "Online Reviews" not in without_retained_labels(src, "使用 Online Reviews（OR）评测。")
    assert "Online" not in without_retained_labels(src, "使用 Online\u00a0Reviews（OR）评测。")
    for output in (
        "使用 Online Reviews 评测。",
        "使用 Online Reviews (OS) 评测。",
        "使用 Online Reviews (OR) 和 Online Reviews (OR) 评测。",
    ):
        assert "Online Reviews" in without_retained_labels(src, output)
    assert "Online Reviews" in without_retained_labels(
        src.replace("OR", "SR"), "使用 Online Reviews (SR) 评测。"
    )


def test_final_layout_recognizes_the_same_name_across_wraps_and_nonbreaking_spaces():
    from scisvc.quality.names import without_declared_names

    source = "This uses the Data Regres-\nsion (DR) corpus."
    assert "Data" not in without_declared_names(source, "使用 Data\u00a0Regression（\nDR）语料。")
    assert "Data" in without_declared_names(source, "使用 Data Regression (DP) 语料。")


def test_only_layout_whitespace_can_split_a_prose_word():
    assert _untranslated_english_fragments("Let a:(T) be a vector.", "设 a:(T) 为向量。") == []
    assert (
        _untranslated_english_fragments("We evaluate at fixed times.", "在 a 和 t 处求值。") == []
    )
    assert _untranslated_english_fragments(
        "We evaluate at fixed times.", "在 a\nt 固定时刻求值。"
    ) == ["at"]
