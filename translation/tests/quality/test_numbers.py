import pytest

from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import protect, restore
from scisvc.quality.language import required_han_count
from scisvc.quality.numbers import _validate_preserved_numbers, missing_count, numeric_tokens
from scisvc.quality.rich_text import visible_prose
from scisvc.text_normalization import without_engine_apparatus
from scisvc.translation.contents import _render_dotted_leaders


@pytest.mark.parametrize("digits", ["47, 352", "2, 071, 014", "5,\u2009364.25", "1, 329,155"])
def test_a_printed_digit_group_keeps_its_separator_even_when_the_digits_still_match(digits):
    source = f"The dataset contains {digits} annotated examples."
    protected, slots = protect(source, translate_counts=True)
    assert list(slots.values()) == [digits]
    assert restore(protected, slots) == source
    _validate_preserved_numbers(source, f"数据集包含{digits}个标注样例。")
    expanded = digits.replace(",", " 和 ", 1)
    assert numeric_tokens(expanded) == numeric_tokens(digits)
    with pytest.raises(ServiceError, match="digit group"):
        _validate_preserved_numbers(source, f"数据集包含 {expanded} 个标注样例。")


def test_printed_digit_groups_cross_styles_but_remain_bound_at_every_occurrence():
    source = "Of <style id='1'>7, </style>863 items, we recovered 7, 863."
    protected, slots = protect(source, translate_counts=True)
    assert list(slots.values()) == ["<style id='1'>7, </style>863", "7, 863"]
    assert restore(protected, slots) == source
    _validate_preserved_numbers(source, "共有 7, 863 项，找回了 7, 863 项。")
    with pytest.raises(ServiceError, match="digit group"):
        _validate_preserved_numbers(source, "共有 7, 863 项，找回了 7 和 863 项。")


def test_explicit_lists_coordinates_and_independent_resolutions_keep_their_own_structure():
    from scisvc.text_shape import spaced_digit_groups

    for source in (
        "We try 60, 120 and 180 labels.",
        "We try 64, 128, 256, and 512 pixels.",
        "We test resolutions 256 x 256, 512 x 512.",
        "NAS-Bench-101, 201 and the next task.",
        "The chosen interval is [1, 236].",
        "Figures 2, 113 and 120 show the examples.",
        "The two measurements were 1.2, 345.67.",
    ):
        assert not list(spaced_digit_groups(source))
    _validate_preserved_numbers(
        "We use 20, 100 or 200 samples.", "我们使用 20、100 或 200 个样本。"
    )
    _, slots = protect("We try 256 x 256, 512 x 512.", translate_counts=True)
    assert list(slots.values()) == ["256 x 256", "512 x 512"]
    _, slots = protect("Figures 2, 113 and 120 show the examples.", translate_counts=True)
    assert list(slots.values()) == ["2、113 和 120"]


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("We tested 24 noisy channels.", "我们测试了有噪声的信道。24"),
        ("We used 42 layers. Our results:", "我们使用了多层。结果如下：42"),
        ("The loss fell by 8% on the test set.", "测试集损失下降了。8%。"),
        ("A total of 1.5 million pairs were labelled.", "标注了样本对。150 万"),
        ("We evaluated 23 tasks in <b>23</b> groups.", "在不同组评估了 23 项任务。<b>23</b>"),
    ],
)
def test_terminal_quantity_cannot_pay_for_a_missing_modifier(source, target):
    with pytest.raises(ServiceError, match="detached a quantity") as error:
        _validate_preserved_numbers(source, target)
    assert error.value.details == {"detached_quantity": True}


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("We tested 24 noisy channels.", "测试的含噪信道数为 24。"),
        ("We tested 24 noisy channels.", "测试的含噪信道数：24"),
        ("We used 42 layers. Our results:", "我们使用了 42 层。结果如下："),
        ("Was it successful? 13", "成功了吗？13"),
        ("See the appendix. 20", "见附录。20"),
        ("We compared 8 samples. 8", "我们比较了 8 个样本。8"),
        ("The new score is 0.23.", "新得分为 0.23。"),
        ("A total of 1.5 million pairs were labelled.", "共标注 150 万个样本对。"),
    ],
)
def test_terminal_results_footnotes_and_decimals_are_not_detached(source, target):
    _validate_preserved_numbers(source, target)


def test_no_count_guess_for_years_labels_scores_or_exact_copies():
    assert not missing_count("In [[V1]] the result changed.", "结果发生变化。", {"[[V1]]": "2022"})
    assert not missing_count("See [[V1]].", "见。", {"[[V1]]": "13"})
    assert not missing_count("The mean is [[V1]].", "平均值为。", {"[[V1]]": "7"})
    assert not missing_count("In [[V1]] cells", "在8个细胞内", {"[[V1]]": "8"})
    assert missing_count("In [[V1]] cells", "在[[V8]]组细胞内", {"[[V1]]": "8"})


def test_digit_led_identifiers_move_whole_and_keep_the_numeric_tail():
    for name in ("2029AB0489", "3D2D", "1View2Shapes", "8x13B"):
        source = f"{name} is used for training."
        masked, values = protect(source)
        assert masked == "[[V1]] is used for training."
        assert restore("用[[V1]]训练。", values) == f"用{name}训练。"
        _validate_preserved_numbers(source, f"用{name}训练。")
        with pytest.raises(ServiceError, match="identifier"):
            _validate_preserved_numbers(source, f"用{name[:-1]}训练。")
    assert protect("3Analogously, 5.1points.")[0] == "[[V1]]Analogously, [[V2]]points."


def test_part_whole_relation_must_not_invert():
    source = "It outperforms the baseline on 21 out of 27 datasets."
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(source, "它在 21 个数据集中的 27 个数据集上优于基线。")
    for faithful in (
        "它在 27 个数据集中的 21 个上优于基线。",
        "它在 21/27 个数据集上优于基线。",
        "它在全部 27 个数据集中的 21 个上优于基线。",
    ):
        _validate_preserved_numbers(source, faithful)


def test_numeric_attachment_must_not_move_to_another_value():
    # Real CLIP row: every numeric token survives, but the kilo on
    # 8k moved onto the bare 100 and the roles swap.
    source = (
        "The model had 59.2% top-1 accuracy out of 100 possible classes "
        "for 'in the wild' 8k celebrity images, dropping to 43.3% at 1k names."
    )
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            source,
            "对于真实环境中的 59.2% top-1 个可能类别，该模型在 100 k 名人图像上的"
            "准确率为 8，扩大到 1k 姓名时降至 43.3%。",
        )
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"
    assert error.value.details == {
        "missing_numeric_attachments": {"100:bare": 1, "8:kilo": 1},
        "unexpected_numeric_attachments": {"100:kilo": 1, "8:bare": 1},
    }
    # A magnitude rendered at the wrong Chinese scale is the same
    # defect class: 12.8 billion is not 12.8 亿.
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(
            "Traversing the 12.8 billion images seen over 32 epochs.",
            "遍历 32 个轮次中看到的 12.8 亿张图像。",
        )
    # A multiplier swapped onto a bare count inverts the claim.
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(
            "A 44x increase in compute across 36 datasets.",
            "在 44 个数据集上计算量增加 36 倍。",
        )


def test_numeric_attachment_localizations_are_faithful():
    faithful = (
        # 千/百分之 shapes keep the same binding as k and %.
        (
            "59.2% top-1 accuracy out of 100 classes for 8k celebrity images.",
            "在 8千张名人图像的 100 个类别中，top-1 准确率为百分之59.2。",
        ),
        # Letter, word, and Chinese magnitude forms are one class.
        (
            "Trained on 400M pairs, 12.8 billion images, and 840B tokens.",
            "在 400 百万对、12.8 十亿张图像和 840 十亿个词元上训练。",
        ),
        # Extraction glues the magnitude word to its noun.
        (
            "Captions from 100 millioninstructional videos, by 10 points.",
            "来自 100 百万个教学视频的字幕，提升了 10 个百分点。",
        ),
        # "by a factor of" and "times" render as 倍； "times" as 次.
        (
            "The dataset shrunk by a factor of 6 to 15 million photos.",
            "数据集规模缩小了 6 倍，仅剩 15 百万张照片。",
        ),
        (
            "Words occurring at least 100 times; 4 times more compute.",
            "至少出现 100 次的词；计算量多 4 倍。",
        ),
        # A coefficient is not a multiplier, and 次 is the measure
        # word for a bare count.
        (
            "EMA with a decay factor of 0.9999, 1,000 iterations, 39 evaluations.",
            "EMA 衰减因子为 0.9999，进行 1,000 次迭代，覆盖 39 次评估。",
        ),
        # 千米/千克 are units and the ordinal -th localizes away.
        (
            "A distance of 5 km and 3 kg at the 95th percentile.",
            "距离 5 千米、质量 3 千克，位于第 95 百分位。",
        ),
    )
    for source, translated in faithful:
        _validate_preserved_numbers(source, translated)


def test_numeric_check_handles_values_adjacent_to_cjk_and_rejects_added_values():
    source = "The measured rate is 95%."
    translated = "测得速率为95%。"
    validate_paragraph(source, translated, required=True)
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, "测得速率为95%，随后升至96%。", required=True)
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"
    assert error.value.details == {
        "missing_numeric_tokens": {},
        "unexpected_numeric_tokens": {"96%": 1},
    }


def test_glued_decimal_value_is_protected_and_validated_as_a_whole():
    # BabelDOC extraction glues the value to the next word in the real
    # BERT abstract ("(5.1point absolute improvement)"); the integer
    # part alone must never be treated as the value.
    source = (
        "SQuAD v2.0 Test F1 to 83.1 (5.1point absolute improvement) "
        "across 10tasks at 80.5%accuracy."
    )
    protected, markers = protect(source)
    assert "5.1" in markers.values()
    assert ".1point" not in protected
    _validate_preserved_numbers(
        source,
        "SQuAD v2.0 Test F1 提升至 83.1（绝对提升 5.1 个百分点），涵盖 10 项任务，准确率为 80.5%。",
    )
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            source,
            "SQuAD v2.0 Test F1 提升至 83.1（绝对提升 5 个百分点），"
            "涵盖 10 项任务，准确率为 80.5%。",
        )
    assert error.value.details["missing_numeric_tokens"] == {"5.1": 1}
    assert error.value.details["unexpected_numeric_tokens"] == {"5": 1}


def test_version_identifier_tails_are_not_standalone_values():
    protected, markers = protect("SQuAD v1.1 and v2.0 with 1.5.2 builds.")
    assert "v1.1" in markers.values()
    assert "v2.0" in markers.values()
    assert "1.5.2" in markers.values()
    _validate_preserved_numbers(
        "SQuAD v1.1 and v2.0 with 1.5.2 builds.",
        "SQuAD v1.1 与 v2.0，以及 1.5.2 构建。",
    )
    # Style runs fragment one value; validation reads the joined
    # value, and version tails must not appear as separate values.
    _validate_preserved_numbers(
        "Accuracy rose by 5</style>.1 points to 80.5%.",
        "准确率提高了 5.1 个百分点，达到 80.5%。",
    )


def test_numbered_identifier_check_ignores_sentence_period():
    _validate_preserved_numbers("See Section J.4.", "见第J.4节。")


def test_spaced_and_glued_identifier_forms_coexist():
    # One paragraph can carry both forms of a dataset name: the spaced
    # occurrence is a counted value, the glued one an identifier.
    # Re-gluing every spaced rendering made even an identical
    # rendering report the value missing (CLIP appendix A.1, where
    # "Kinetics 700" and "Kinetics700" share a paragraph).
    source = "Kinetics 700 (Carreira et al., 2019), and Kinetics700 clips"
    _validate_preserved_numbers(source, "Kinetics 700（Carreira 等，2019）和 Kinetics700 片段")
    _validate_preserved_numbers(source, "Kinetics 700（Carreira 等，2019）和 Kinetics 700 片段")
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(source, "Kinetics 701（Carreira 等，2019）和 Kinetics700 片段")
    assert error.value.details["missing_numeric_tokens"] == {"700": 1}


def test_hyphen_split_identifier_is_protected_whole():
    # Real ViT p20: "attention weights of ViT- L/16 across all heads".
    # Protecting only "L/16" left "ViT-" visible; the model dropped
    # it, every repair restored just the tail, and the identifier
    # gate rejected the paragraph deterministically.
    source = "we averaged attention weights of ViT- L/16 across all heads"
    protected, markers = protect(source)
    assert list(markers.values()) == ["ViT- L/16"]
    assert "ViT" not in protected and "L/16" not in protected
    marker = next(iter(markers))
    assert restore(f"我们平均了 {marker} 的注意力权重", markers).count("ViT- L/16") == 1
    # Ordinary hyphen-broken words carry no digit in the tail and
    # stay visible for translation.
    protected, markers = protect("informa- tion from pre- trained models")
    assert markers == {}
    assert protected == "informa- tion from pre- trained models"
    # The gate still rejects a rendering that drops the head.
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(source, "我们平均了 L/16 的注意力权重")
    assert error.value.details["missing_identifiers"] == {"ViTL/16": 1}


def test_styled_quantity_does_not_freeze_surrounding_prose():
    source = "We trained on<style>256</style>examples from each group."
    protected, markers = protect(source)
    assert "on" in protected and "examples" in protected
    assert restore(protected, markers) == source
    _validate_preserved_numbers(source, "每组使用<style>256</style>个样本训练。")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(source, "每组使用<style>265</style>个样本训练。")
    _validate_preserved_numbers("The IN<style>3</style> model", "IN3 模型")


def test_styled_references_are_not_identifiers_or_contents_entries():
    source = (
        "<style>See Table</style><style>2</style>"
        "<style>and Section</style><style>4</style>"
        "<style>before Algorithm</style><style>9</style>"
    )
    translated = (
        "<style>见表</style><style>2</style>"
        "<style>和第</style><style>4</style>"
        "<style>节，随后是算法</style><style>9</style>"
    )
    protected, markers = protect(source)
    assert "Table" in protected and "and Section" in protected
    assert restore(protected, markers) == source
    assert _render_dotted_leaders(source, translated) == translated
    _validate_preserved_numbers(source, translated)
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(source, translated.replace(">9<", ">8<"))


def test_digit_led_model_name_after_glued_caption_prose():
    source = (
        "Figure 1: The originaltextiscompressedby500xCom- pressor "
        "and utilized for downstream tasks."
    )
    visible, markers = protect(source)
    assert "originaltextiscompressedby" in visible
    assert "500xCom- pressor" in markers.values()
    _validate_preserved_numbers(source, "图 1：原文由 500xCompressor 压缩后用于下游任务。")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(source, "图 1：原文由 500xComputer 压缩后用于下游任务。")


def test_split_decimal_after_styled_conjunction_is_one_marker():
    source = "<style id='1'>and</style><style id='2'>29</style><style id='3'>.</style>7"
    _, markers = protect(source)
    assert any("29</style><style id='3'>.</style>7" in token for token in markers.values())


def test_dataset_modifier_is_translatable_without_changing_identifier():
    source = "our ImageNet- 1K-trained model"
    visible, markers = protect(source)
    assert "trained" in visible
    assert "ImageNet-1K" in markers.values()
    _validate_preserved_numbers(source, "我们在 ImageNet-1K 上训练的模型")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(source, "我们在 ImageNet-2K 上训练的模型")


def test_uppercase_title_accepts_concise_chinese_acronym_heading():
    source = "B.2 IMPLEMENTATION OFGCNII"
    assert required_han_count(source, layout_label="title") == 2
    validate_paragraph(source, "B.2 GCNII 的实现", layout_label="title")


@pytest.mark.parametrize("gap", ["", "{v35}"])
@pytest.mark.parametrize("quantity", ["100K", "4.5M", "12B"])
def test_magnitude_at_end_of_rich_run(gap, quantity):
    raw = f"<style>{quantity}</style>{gap}<style>context lengths</style>"
    source = without_engine_apparatus(raw)
    for value in (source, visible_prose(raw)):
        _validate_preserved_numbers(value, f"{quantity} 上下文长度")
        with pytest.raises(ServiceError, match="magnitude|attachment|numeric"):
            _validate_preserved_numbers(value, f"{quantity[:-1]} 上下文长度")


def test_formula_separator_does_not_attach_a_verb_to_an_identifier():
    source = without_engine_apparatus("FB15k-{v4}is the subset of FB15k.")
    translated = without_engine_apparatus("FB15k-{v4} 是 FB15k 的子集。")
    _validate_preserved_numbers(source, translated)
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(source, translated.replace("FB15k", "FB15m"))


def test_closed_class_comparator_is_not_part_of_a_decimal_value():
    source = "less than0.4% wall clock time"
    protected, values = protect(source)
    assert "less than " in protected
    assert all("than" not in token for token in values.values())
    _validate_preserved_numbers(source, "实际耗时低于 0.4%")


def test_evaluation_folds_and_improvement_factors_are_different_roles():
    _validate_preserved_numbers(
        "We report 10-fold nested cross-validation on the outer 10 folds.",
        "我们报告外层 10 折上的 10 折嵌套交叉验证结果。",
    )
    _validate_preserved_numbers("A 5-fold improvement.", "提高了 5 倍。")
    _validate_preserved_numbers(
        "For stratified 10-fold evaluation, a 5-fold speedup.",
        "在分层 10 折评估中，速度提高了 5 倍。",
    )
    _validate_preserved_numbers("Results of a 6-fold validation.", "6 折验证的结果。")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(
            "For stratified 10-fold evaluation, a 5-fold speedup.",
            "在分层 5 折评估中，速度提高了 10 倍。",
        )
    with pytest.raises(ServiceError):
        _validate_preserved_numbers("Use 5-fold cross validation.", "使用 5 倍交叉验证。")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers("A 5-fold improvement.", "提高了 5 折。")


def test_prose_counts_are_bound_and_rendered_exactly_in_chinese():
    source = (
        "From 500 million to 5 billion tokens, plus 12.8 billion images and 0.121 million pairs."
    )
    protected, markers = protect(source, translate_counts=True)
    assert protected == "From [[V1]] to [[V2]] tokens, plus [[V3]] images and [[V4]] pairs."
    assert list(markers.values()) == ["5 亿", "50 亿", "128 亿", "12.1 万"]
    result = restore("从 [[V1]] 到 [[V2]] 个词元，另有 [[V3]] 张图和 [[V4]] 对。", markers)
    _validate_preserved_numbers(source, result)
    assert numeric_tokens(source) == numeric_tokens(result)
    _validate_preserved_numbers("400 million pairs and 4 million images", "4 亿对和 400 万幅图像")
    for wrong in ("12.8 亿", "128 万", "128", "128 十亿", "1280 亿"):
        with pytest.raises(ServiceError):
            _validate_preserved_numbers(source, result.replace("128 亿", wrong))


@pytest.mark.parametrize(
    "source",
    [
        "3 to 5 million samples and 6–8 billion labels",
        "GPT-5, 32K, 400M, 7B or 128 GB",
        "Version 1.2.3 millionth, 5/8 million",
        "https://test.org/5 million",
        "$5 million$",
        "Train on 1e5 million examples.",
        "9.5-million-parameter model",
    ],
)
def test_counts_never_rewrite_shared_scales_identifiers_or_literals(source):
    protected, tokens = protect(source, translate_counts=True)
    assert restore(protected, tokens) == source


def test_compound_magnitudes_stay_attached_to_their_value():
    source = "Compare 3–7-billion-parameter models on a 2.5‑million-word corpus."
    _validate_preserved_numbers(source, "在 2.5 百万词的语料库上比较 3–7 十亿参数模型。")
    for scale in ("", "亿", "百万"):
        with pytest.raises(ServiceError):
            _validate_preserved_numbers(source, f"比较 3–7 {scale}参数模型，语料库含 2.5 百万词。")


def test_written_quantities_may_use_digits_without_loosening_attachment_checks():
    source = r"With ten languages from five families we report a 6~300\times speedup."
    _validate_preserved_numbers(source, "我们在 5 个语系的 10 种语言上获得 6~300× 的加速。")
    _validate_preserved_numbers(source, "我们在五个语系的十种语言上获得 6~300 倍的加速。")
    _validate_preserved_numbers(
        "thirty-five thousand texts from seven domains", "来自七个领域的 3.5 万篇文本"
    )
    _validate_preserved_numbers("two sets of 5 samples and two tasks", "2 组各 5 个样本和两项任务")
    for original, wrong in [
        (source, "5 个语系的 11 种语言，6~300 倍加速。"),
        (source, "5 个语系的 10 种语言，6~300 加速。"),
        ("five datasets", "5 倍数据集"),
        ("five datasets", "5 个数据集和 5 个模型"),
        ("twenty-five classes", "5 个类别"),
        ("thirty-five thousand examples", "3.5 亿个样本"),
        ("in one of the tests", "1% 的测试"),
        ("We used 8 GPUs on eight tasks.", "我们在 8 项任务中使用 9 块显卡。"),
    ]:
        with pytest.raises(ServiceError):
            _validate_preserved_numbers(original, wrong)


def test_caption_label_and_separately_styled_identifier_are_distinct():
    from scisvc.protection import protect, restore

    src = "<style id='10'>Middle two:</style><style id='12'>SA-1B </style>{v14}"
    masked, values = protect(src, translate_counts=True)
    assert "Middle two:" in masked and "SA-1B" not in masked
    assert restore(masked, values) == src
    assert "two:SA-1B" in protect("two:SA-1B")[1].values()


def test_multiplier_bound_keeps_its_scale_and_its_actual_value():
    _validate_preserved_numbers(
        "It cannot grow more than a factor of 4.", "它至多变为原来的 4 倍。"
    )
    _validate_preserved_numbers("It increases by at most a factor of 2.", "它最多增至 2 倍。")
    _validate_preserved_numbers("A decay factor of 0.8.", "衰减因子为 0.8。")
    _validate_preserved_numbers("They agree up to a factor 2.", "二者至多相差 2 倍。")
    _validate_preserved_numbers("Within a factor of 5.", "在 5 倍以内。")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers("Up to a factor 2 for each of 5 items.", "对 2 项至多为 5 倍。")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers("Less than a factor of 4 in 2 steps.", "在 4 步内小于 2 倍。")


def test_compact_label_tuples_keep_their_delimiters_together():
    masked, slots = protect("Groups (A, B, AB) and [u, v].")
    assert "(A, B, AB)" in slots.values() and "[u, v]" in slots.values()
    assert "AB" not in masked
    assert not protect("Some labels (large, small) are prose.")[1]


def test_identical_digits_cannot_mask_a_change_to_the_measured_quantity():
    source = "We report Hits@10 and MRR@k in the same column."
    _validate_preserved_numbers(source, "同一列中列出了 MRR@k 和 Hits@10。")
    for changed in ("同一列中列出了 Hits@10 和 MRR。", "我们列出了 Errors@10 和 MRR@k。"):
        with pytest.raises(ServiceError) as error:
            _validate_preserved_numbers(source, changed)
        assert error.value.code == "PROTECTED_CONTENT_MISMATCH"
        assert "Hits" not in str(error.value.details)


@pytest.mark.parametrize("gap", [" ", "\u202f", "\u00a0", "\t", "\n"])
def test_rate_unit_stays_with_its_number_across_layout_spacing(gap):
    source = f"Of 360 trials, <style id='1'>12.5</style>{gap}% failed and 3{gap}‰ timed out."
    text = "在360次试验中，12.5％失败，3‰超时。"
    assert numeric_tokens(source) == numeric_tokens(text) == ["360", "12.5%", "3‰"]
    _validate_preserved_numbers(source, text)
    _validate_preserved_numbers(
        "Of 360 trials, 12.5% failed and 3‰ timed out.",
        f"在360次试验中，12.5{gap}％失败，3{gap}‰超时。",
    )
    _validate_preserved_numbers(source, "360次试验中，百分之12.5失败，千分之3超时。")
    for other in ("12.5", "12.5 ‰", "12.6%", "13.5 %"):
        with pytest.raises(ServiceError):
            _validate_preserved_numbers(source, text.replace("12.5％", other))
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(source, "在360次试验中，12.5‰失败，3 %超时。")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers("We counted 12 cases.", "记录了12 %的病例。")


def test_final_page_must_show_the_rate_even_if_the_prose_number_is_present():
    from scisvc.inspection.quantities import final_pdf_preserves_numbers as preserved

    source = "In the held-out set 17 % did not converge."
    rendered = "独立验证集中，17\n% 未收敛。"
    docs = {"monolingual": [rendered], "bilingual": [rendered]}
    assert preserved(source, [source], docs)
    docs["bilingual"] = ["独立验证集中，17 项未收敛。"]
    assert not preserved(source, [source], docs)


@pytest.mark.parametrize(
    ("source", "inverted", "faithful"),
    [
        (
            "We retained 2 (North, East) out of the 7 sites.",
            "我们保留了 2（North、East）中的 7 个站点。",
            "我们保留了 7 个站点中的 2 个（North、East）。",
        ),
        (
            "The gain holds in 3 (A7, B2, C4) out of 12 trials.",
            "在 3 (A7, B2, C4) 个试验中的 12 个出现了增益。",
            "在 12 次试验中的 3 次（A7、B2、C4）出现了增益。",
        ),
        (
            "We selected 21 out of 27, using the original ranking.",
            "按照原始排名，我们选择了 21 个中的 27 个。",
            "按照原始排名，我们选择了 27 个中的 21 个。",
        ),
        (
            "Both runs kept 3 out of 4 seeds in May and 3 out of 4 seeds in June.",
            "两次运行都在五月保留了 4 个种子中的 3 个，在六月保留了 3 个种子中的 4 个。",
            "两次运行都在五月保留了 4 个种子中的 3 个，在六月保留了 4 个种子中的 3 个。",
        ),
    ],
)
def test_count_relation_survives_attached_examples_and_repeated_claims(source, inverted, faithful):
    _validate_preserved_numbers(source, faithful)
    with pytest.raises(ServiceError, match="part-whole"):
        _validate_preserved_numbers(source, inverted)


def test_parenthetical_material_cannot_turn_a_score_or_identifier_into_a_count():
    from scisvc.quality.numbers import _validate_part_whole_relations

    for source in (
        "A score of 7.3 (maximum) out of 8.",
        "A3 (large) out of 8 variants.",
        "We held 3 (nominal). We sampled a subset out of 8.",
        "We compared 3 (large) out of 8.5 points.",
    ):
        _validate_part_whole_relations(source, "另外 3 组中的 8 项数据另行比较。")


@pytest.mark.parametrize(
    ("source", "faithful", "wrong"),
    [
        (
            "The split (see Table <style id='2'>6</style>) has 15 scenes.",
            "这 15 个场景的划分见表格 <style id='2'>6</style>。",
            "这 15 个场景的划分为 <style id='2'>6</style>。",
        ),
        (
            "Table 5 and Ta- ble 5 use separate panels.",
            "表 5 和表 5 使用不同面板。",
            "图 5 和表 5 使用不同面板。",
        ),
        (
            "See Fig. 7 and Table 3 for ablations.",
            "消融实验见表 3 和图 7。",
            "消融实验见表 7 和图 3。",
        ),
        (
            "The measurements in Figure 6 agree with Figure 8.",
            "测量结果见图 8 和 6，两者一致。",
            "测量结果见图 8，6 次实验结果一致。",
        ),
    ],
)
def test_figures_and_tables_keep_their_own_locators(source, faithful, wrong):
    _validate_preserved_numbers(source, faithful)
    with pytest.raises(ServiceError) as problem:
        _validate_preserved_numbers(source, wrong)
    assert problem.value.code == "PROTECTED_CONTENT_MISMATCH"
    assert problem.value.details["missing_reference_count"] > 0


def test_numbered_callouts_exclude_other_quantities_and_keep_retained_captions():
    _validate_preserved_numbers("Table 4: Metrics", "Table 4: Metrics")
    _validate_preserved_numbers("Figure 2: Metrics", "图 2：指标")
    _validate_preserved_numbers("In Figure 4, 5 rows match.", "有 5 行符合条件（见图 4）。")
    _validate_preserved_numbers("The table 3.5% wider than before.", "该表比先前宽 3.5%。")
