import json
import re

import pytest
from scripts.test_support import LocalOpenAIModel, reference_papers

from scisvc.babeldoc_adapter import _render_dotted_leaders
from scisvc.content_classification import (
    _preserve_source_content,
    _should_translate,
    classify_row,
    is_author_line,
)
from scisvc.errors import ServiceError
from scisvc.glossary import _glossary_adherence, _supported_glossary_terms
from scisvc.output_inspection import _restore_babeldoc_placeholders, _unchanged_english_run
from scisvc.paragraph_validation import _paper_title_echoed, validate_paragraph
from scisvc.protection import literal_quoted_values, protect, restore
from scisvc.providers import CompletionUsage, _translate_title_abstract_with_gateway
from scisvc.text_shape import comparison_surface, without_engine_apparatus
from scisvc.translation_quality import (
    DISTRIBUTIONAL_TERM_GUIDANCE,
    TITLE_COMPLETENESS_GUIDANCE,
    _han_count,
    _repeated_cjk_term_before_enumeration,
    _untranslated_english_fragments,
    _validate_preserved_numbers,
    _validate_rich_tags,
    _validate_translation_field,
    has_unwanted_translation_prefix,
    required_han_count,
    source_was_echoed,
    space_rich_boundaries,
)


def test_formula_number_identifier_and_citation_markers_restore_exactly():
    source = "GPT-4 improves $x_1$ by 95% at 1e-5 and 3 ms, 1.25 J [12, 14]."
    protected, markers = protect(source, "a1b2c3")
    assert markers
    assert "$x_1$" not in protected
    assert "95%" not in protected
    assert "[12, 14]" not in protected
    assert "3 ms" not in protected
    assert "1.25 J" not in protected
    assert restore(protected, markers) == source


def test_fractional_guarantees_and_their_acronyms_share_one_marker():
    source = "The 1/3-MMS guarantee extends to 1/2-APS."
    protected, markers = protect(source, "a1b2c3")

    assert list(markers.values()) == ["1/3-MMS", "1/2-APS"]
    assert restore(protected, markers) == source


def test_local_reference_model_preserves_publication_and_license_footers():
    papers = reference_papers()
    model = LocalOpenAIModel(reference_papers=papers)
    try:
        for paper in papers:
            footer = f"{paper['publication_line']} Source: {paper['source_url']}"
            protected, _markers = protect(footer, "a1b2c3d4e5f60718")
            assert model._reference_translation(protected) == protected
        assert model.unmatched_sources == []
    finally:
        model.close()


def test_single_character_units_are_protected_only_after_a_measurement():
    source = "For example, e.g. BNNs outperform the baseline; the batch weighs 5 g."
    protected, markers = protect(source, "a1b2c3")

    assert "e.g." in protected
    assert list(markers.values()).count("g") == 1
    assert restore(protected, markers) == source


def test_single_character_variables_stay_protected_inside_formula_with_engine_markers():
    engine_marker = "⟪SVCa1b2c3d4-0000⟫"
    source = f"$L{engine_marker}_{{total}}=0.05$"
    protected, markers = protect(source, "a1b2c3")
    markers[engine_marker] = "{v0}"

    assert "L" not in protected
    assert engine_marker in protected
    assert "L" in markers.values()
    assert restore(protected, markers) == "$L{v0}_{total}=0.05$"


def test_acronyms_and_split_hyphenated_acronyms_are_preserved():
    source = "IMDB uses BNN and CIFAR-10 results with SGLD."
    protected, markers = protect(source, "a1b2c3")
    assert "IMDB" not in protected
    assert "BNN" not in protected
    assert "CIFAR-" not in protected
    assert "10" not in protected
    assert "SGLD" not in protected
    assert restore(protected, markers) == source


def test_capital_typeset_prose_is_not_hidden_as_acronyms():
    # A title set in capitals is prose, not a row of acronyms: hiding
    # every word behind markers left the model nothing to translate
    # and let the unchanged title pass completeness checks.
    title = "AN IMAGE IS WORTH 16X16 WORDS: TRANSFORMERS FOR IMAGE RECOGNITION AT SCALE"
    protected, markers = protect(title, "a1b2c3")
    assert "IMAGE" in protected and "TRANSFORMERS" in protected
    assert list(markers.values()) == ["16"]
    assert required_han_count(title, layout_label="title") >= 5
    assert not is_author_line(title)
    assert not _preserve_source_content(title, "title")
    assert _should_translate(title, "title")
    assert source_was_echoed(title, title + " 词")
    with pytest.raises(ServiceError):
        validate_paragraph(title, title, layout_label="title", required=True)
    validate_paragraph(
        title,
        "一张图像胜过 16X16 个词：用于大规模图像识别的 Transformer",
        layout_label="title",
        required=True,
    )
    for heading in ("ABSTRACT", "1 INTRODUCTION", "2 RELATED WORK", "EVALUATION", "SETUP"):
        protected, markers = protect(heading, "a1b2c3")
        assert not any(value.isalpha() for value in markers.values()), heading
        assert required_han_count(heading) >= 1, heading
    # Bare acronym lists and acronyms inside mixed prose stay protected.
    protected, markers = protect("CNN RNN LSTM GRU", "a1b2c3")
    assert list(markers.values()) == ["CNN", "RNN", "LSTM", "GRU"]
    protected, markers = protect("We evaluate BERT on GLUE benchmarks.", "a1b2c3")
    assert list(markers.values()) == ["BERT", "GLUE"]


def test_protect_does_not_nest_existing_service_markers():
    existing = "⟪SVCabcdef12-0000⟫"
    protected, markers = protect(f"{existing} and IMDB", "123abc")
    assert protected.startswith(existing)
    assert "⟪SVC123abc-0000⟫" in protected
    assert list(markers.values()) == ["IMDB"]


def test_quoted_prompt_template_is_one_protected_literal():
    # The literal string a paper feeds its model is a value, not
    # prose: the whole quoted span, slot included, hides behind one
    # marker so neither the wording nor the slot can be translated.
    source = (
        "<style id='17'>using “</style><style id='19'>A photo of a </style>"
        "{v21}<style id='22'>label</style>{v24}"
        "<style id='25'>, a type of pet.</style><style id='27'>” to help</style>"
    )
    protected, markers = protect(source, "a1b2c3")
    assert "photo" not in protected
    assert "label" not in protected
    assert "pet" not in protected
    assert restore(protected, markers) == source
    # The same template without style runs, and with real braces in
    # plain text, is literal by its slot morphology alone.
    for plain in (
        "such as ‘A photo of a big {v1}label{v2}” works well",
        'the prompt "a photo of a {label}." is used for every class',
    ):
        protected, markers = protect(plain, "a1b2c3")
        assert "photo" not in protected
        assert restore(protected, markers) == plain


def test_typeset_quoted_literal_without_slot_is_protected():
    # A quoted string set in a distinct face from the prose carrying
    # the quote mark is a mentioned literal even without a slot.
    source = (
        "<style id='5'>we prepend the prompt “</style>"
        "<style id='7'>a photo of</style>"
        "<style id='9'>” to the description</style>"
    )
    protected, markers = protect(source, "a1b2c3")
    assert "photo" not in protected
    assert restore(protected, markers) == source
    # A faithful translation keeping the literal verbatim validates:
    # protected content is not untranslated prose.
    validate_paragraph(
        "<style id='5'>We prepend the prompt “</style><style id='7'>a photo of</style>"
        "<style id='9'>” to each description to boost zero-shot accuracy substantially.</style>",
        "<style id='5'>我们在每条描述前添加提示词“</style><style id='7'>a photo of</style>"
        "<style id='9'>”，以大幅提升零样本准确率。</style>",
        required=True,
    )


def test_ordinary_quoted_prose_stays_translatable():
    # Scare quotes and quotations in the prose face, a quotation
    # containing a citation, an unquoted italic fragment, a
    # formula-adjacent word sandwich, and a multi-sentence quotation
    # in a distinct face are all prose the model must translate;
    # protecting any of them would manufacture untranslated text.
    for source, visible in (
        ("<style id='1'>the “prompt engineering” discussion</style>", "prompt engineering"),
        ("the “robustness gap” widens under shift", "robustness gap"),
        (
            "<style id='1'>they call it “zero-shot transfer (</style>"
            "<style id='3'>Brown et al.</style><style id='5'>, 2020)” here</style>",
            "zero-shot transfer",
        ),
        (
            "<style id='31'>specifying </style><style id='33'>a type of food </style>"
            "<style id='35'>helped</style>",
            "a type of food",
        ),
        ("for any distributions {v16}and{v17}, only {v18}is available", "and"),
        (
            "<style id='1'>as noted, “</style>"
            "<style id='3'>We show that the method works. It also scales well.</style>"
            "<style id='5'>”</style>",
            "We show that the method works",
        ),
        ("the “don’t know” response was common", "don’t know"),
    ):
        protected, _markers = protect(source, "a1b2c3")
        assert visible in protected, source


def test_nested_quote_protects_only_the_inner_literal():
    source = "they write “the prompt ‘a photo of {label}’ works” in the paper"
    protected, markers = protect(source, "a1b2c3")
    assert "the prompt" in protected
    assert "photo" not in protected
    assert restore(protected, markers) == source


def test_literal_template_survives_spacing_restoration_and_validation():
    # Spacing restoration welds spaces onto engine placeholders
    # ("{v1} label {v2}") before protection reads the row; the slot
    # morphology must survive that surface or the template reaches
    # the model as prose and comes back translated, slot included.
    spaced = "using the prompt template “A photo of a {v1} label {v2}.” to be a default"
    protected, markers = protect(spaced, "a1b2c3")
    assert "photo" not in protected
    assert restore(protected, markers) == spaced

    # A faithful translation of a rich paragraph whose literal
    # template was restored inside the model's own quotes validates:
    # flattening the restored text inserts spaces at every style-run
    # boundary ("“ a satellite photo of a {v39} label {v42}. ”"), and
    # validation must not re-derive literal-ness from that surface
    # and count the protected value as untranslated English.
    source = (
        "<style id='35'>Finally, we found that on satellite image classification "
        "datasets it helped to specify the form and we use variants of “</style>"
        "<style id='37'>a satellite photo of a </style>{v39}"
        "<style id='40'>label</style>{v42}<style id='43'>.</style>"
        "<style id='45'>”.</style>"
    )
    translated = (
        "<style id='35'>最后，我们发现在卫星图像分类数据集上，说明图像属于这种"
        "形式有所帮助，我们使用</style>“"
        "<style id='37'>a satellite photo of a </style>{v39}"
        "<style id='40'>label</style>{v42}<style id='43'>.</style>"
        "”<style id='45'>的变体。</style>"
    )
    assert _untranslated_english_fragments(source, translated) == []
    validate_paragraph(source, translated, required=True)

    # The exemption is the source-side judgement, one occurrence per
    # literal value: ordinary prose left in English beside the same
    # template is still rejected.
    leaked = translated.replace(
        "说明图像属于这种形式有所帮助",
        "it helped to specify that the images were of this form",
    )
    assert _untranslated_english_fragments(source, leaked)
    with pytest.raises(ServiceError):
        validate_paragraph(source, leaked, required=True)


def test_typeset_literal_restored_in_model_quotes_validates():
    # A typeset-distinct literal without a slot is restored inside
    # the model's unstyled quotes; the typeset signal that protected
    # it in the source no longer exists on the translated surface,
    # but the retained wording is still the protected value.
    source = (
        "<style id='5'>We prepend the prompt “</style>"
        "<style id='7'>the quick brown fox</style>"
        "<style id='9'>” to each description to boost accuracy substantially.</style>"
    )
    translated = (
        "<style id='5'>我们在每条描述前添加提示词</style>“"
        "<style id='7'>the quick brown fox</style>”"
        "<style id='9'>，以大幅提升准确率。</style>"
    )
    assert _untranslated_english_fragments(source, translated) == []
    validate_paragraph(source, translated, required=True)


def test_plain_literal_template_survives_coverage_gate_serialization():
    # CLIP p7 plain row (gen-1135): the template's only literal
    # evidence is its slot morphology, "{v1}label{v2}", in an
    # unstyled row. Batch validation reads that serialization and
    # passes; the coverage gate strips engine placeholders from both
    # sides before validating, deleting the slot, so the judgement
    # must be carried from the unstripped source and the mask must
    # tolerate the absent apparatus. The styled cross-page row
    # survived the gate on its typeset signal; this row has none.
    source = (
        "Another issue we encountered is that it is relatively rare in our "
        "pre-training dataset for the text paired with the image to be just "
        "a single word. Usually the text is a full sentence describing the "
        "image in some way. To help bridge this distribution gap, we found "
        "that using the prompt template “A photo of a {v1}label{v2}.” to be "
        "a good default that"
    )
    translated = (
        "我们遇到的另一个问题是，在我们的预训练数据集中，与图像配对的文本"
        "仅为一个词的情况相对少见。通常，文本是以某种方式描述图像的完整"
        "句子。为了弥合这种分布差异，我们发现，使用提示模板"
        "“A photo of a {v1} label {v2}.”是一个不错的默认选择，它"
    )
    assert _untranslated_english_fragments(source, translated) == []
    validate_paragraph(source, translated, required=True)

    def stripped(text):
        return re.sub(r"\{[vf]\d+\}", " ", text)

    literal_values = literal_quoted_values(source)
    assert literal_values == ["A photo of a {v1}label{v2}."]
    assert (
        _untranslated_english_fragments(
            stripped(source), stripped(translated), literal_values
        )
        == []
    )
    validate_paragraph(
        stripped(source),
        stripped(translated),
        required=True,
        literal_values=literal_values,
    )
    # The flattened serialization spells the slot with real braces,
    # spaced by restoration; the same judgement masks it too.
    flattened = translated.replace("{v1} label {v2}", "{ label }")
    assert (
        _untranslated_english_fragments(stripped(source), flattened, literal_values)
        == []
    )

    # One occurrence per literal value, in gate serialization too:
    # ordinary prose left in English beside the template, and a
    # second copy of the template wording, are still rejected.
    leaked = stripped(translated).replace(
        "通常，文本是以某种方式描述图像的完整句子。",
        "Usually the text is a full sentence describing the image.",
    )
    assert _untranslated_english_fragments(stripped(source), leaked, literal_values)
    with pytest.raises(ServiceError):
        validate_paragraph(
            stripped(source), leaked, required=True, literal_values=literal_values
        )
    doubled = stripped(translated) + " A photo of a label."
    assert _untranslated_english_fragments(stripped(source), doubled, literal_values)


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


def test_author_year_citations_are_protected_as_complete_spans():
    source = "Prior work (Smith et al., 2024) and (Hinton & Van Camp, 1993) supports this claim."
    protected, markers = protect(source, "a1b2c3")
    assert "Smith" not in protected
    assert "Hinton" not in protected
    assert len(markers) == 2
    assert restore(protected, markers) == source


def test_semicolon_and_narrative_author_year_citations_are_protected():
    source = (
        "Prior work (Izmailov et al., 2021b; Sommer et al., 2024) supports the result; "
        "Izmailov et al. (2021b) discuss the same behavior."
    )
    protected, markers = protect(source, "a1b2c3")
    assert "2021b" not in protected
    assert "2024" not in protected
    assert any(
        value == "(Izmailov et al., 2021b; Sommer et al., 2024)" for value in markers.values()
    )
    assert any(value == "Izmailov et al. (2021b)" for value in markers.values())
    assert restore(protected, markers) == source


def test_compact_narrative_year_suffixes_stay_as_citations():
    source = "Izmailov et al. (2021a;b) report the result."
    protected, markers = protect(source, "a1b2c3")
    assert any(value == "Izmailov et al. (2021a;b)" for value in markers.values())
    assert restore(protected, markers) == source


def test_narrative_citation_protection_spans_rich_text_boundaries():
    source = "Prior work by Izmailov et al. (2021a;<style id='1'>b</style>) supports this claim."
    protected, markers = protect(source, "a1b2c3")
    assert list(markers.values()) == ["Izmailov et al. (2021a;<style id='1'>b</style>)"]
    assert restore(protected, markers) == source


def test_rich_text_author_year_markers_can_move_with_target_word_order():
    source = "Prior evidence (Bochkina, <style id='1'>2019</style>) supports the claim."
    _protected, markers = protect(source, "a1b2c3")
    citation = next(marker for marker, value in markers.items() if "Bochkina" in value)
    restored = restore(f"该结果获得了支持 {citation}。", markers)
    assert "Bochkina" in restored and "2019" in restored


def test_balanced_rich_text_markers_can_move_with_translated_phrases():
    source = "We compare <style id='1'>bold text</style> and <style id='2'>italic text</style>."
    _protected, markers = protect(source, "a1b2c3")
    open_one, close_one, open_two, close_two = [
        marker for marker, value in markers.items() if value.startswith("<")
    ]
    restored = restore(
        f"{open_two}斜体文本{close_two}，再看{open_one}粗体文本{close_one}。", markers
    )
    _validate_rich_tags(source, restored)


@pytest.mark.parametrize(
    "translated",
    (
        "Proceedings of the important conference in 2025.",
        "Proceedings of the <span class='strong'>important</span> conference in 2025.",
    ),
)
def test_integrity_only_validation_preserves_rich_tags_with_arbitrary_attributes(translated):
    with pytest.raises(ServiceError) as error:
        validate_paragraph(
            "Proceedings of the <span class='emphasis'>important</span> conference in 2025.",
            translated,
            layout_label="venue",
            required=False,
            integrity_only=True,
        )
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"


@pytest.mark.parametrize(
    "translated",
    (
        "<SPAN CLASS = 'Foo Bar' DATA-ID='A'>important</span>",
        '<span data-id="A" class="Foo Bar">important</SPAN>',
    ),
)
def test_rich_tag_integrity_ignores_markup_formatting_not_attribute_values(translated):
    _validate_rich_tags(
        "<span class='Foo Bar' data-id='A'>important</span>",
        translated,
    )


@pytest.mark.parametrize(
    "translated",
    (
        "<span class='FooBar'>important</span>",
        "<span class='foo bar'>important</span>",
    ),
)
def test_rich_tag_integrity_preserves_attribute_value_whitespace_and_case(translated):
    with pytest.raises(ServiceError) as error:
        _validate_rich_tags(
            "<span class='Foo Bar'>important</span>",
            translated,
        )
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"


def test_rich_tag_integrity_compares_greater_than_inside_quoted_attributes():
    _validate_rich_tags(
        '<span title="A > B">important</span>',
        "<span title='A > B'>important</span>",
    )
    with pytest.raises(ServiceError) as error:
        _validate_rich_tags(
            '<span title="A > B">important</span>',
            '<span title="A > C">important</span>',
        )
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"


def test_rich_tag_integrity_allows_balanced_generated_tags_without_source_tags():
    _validate_rich_tags(
        "We evaluate the model output and report the result.",
        "<style id='1'>处理模型输出</style><style id='3'>并报告结果</style>",
    )


def test_marker_mismatch_is_reported_as_a_quality_error():
    protected, markers = protect("Loss fell to 0.05.", "a1b2c3")
    with pytest.raises(ServiceError) as error:
        restore(protected.replace(next(iter(markers)), ""), markers)
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"


def test_protected_values_follow_translated_word_order():
    source = "Method A reaches 95% accuracy; method B reaches 30%."
    _protected, markers = protect(source, "a1b2c3")
    marker_95 = next(marker for marker, value in markers.items() if value == "95%")
    marker_30 = next(marker for marker, value in markers.items() if value == "30%")

    translated = restore(f"方法 B 的准确率为 {marker_30}，而方法 A 为 {marker_95}。", markers)

    assert translated == "方法 B 的准确率为 30%，而方法 A 为 95%。"


def test_acronyms_can_follow_target_language_word_order():
    source = "We use IMDB with BNN."
    _protected, markers = protect(source, "a1b2c3")
    imdb, bnn = markers
    restored = restore(f"{bnn} 结合 {imdb}", markers)
    assert restored == "BNN 结合 IMDB"


def test_author_year_citations_can_follow_target_language_word_order():
    source = "Prior work by Smith (2020) and Jones (2021a) supports the result."
    _protected, markers = protect(source, "a1b2c3")
    citations = [marker for marker, value in markers.items() if "(" in value]
    assert len(citations) == 2
    restored = restore(f"{citations[1]} 与 {citations[0]} 支持该结果。", markers)
    assert restored == "Jones (2021a) 与 Smith (2020) 支持该结果。"


def test_pdf_engine_formula_placeholders_restore_before_numeric_validation():
    source = "$L_{total}=0.05$ and [12]"
    engine_output = "$L{v1}{total}{v2}.05$ and {v3}"
    restored = _restore_babeldoc_placeholders(
        engine_output,
        [
            {"placeholder": "{v1}", "formula_chars": "_"},
            {"placeholder": "{v2}", "formula_chars": "=0"},
            {"placeholder": "{v3}", "formula_chars": "[12]"},
        ],
    )
    assert restored == source
    validate_paragraph(source, f"公式保持为 {restored}。", required=True)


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


def test_glued_decimal_value_is_protected_and_validated_as_a_whole():
    # BabelDOC extraction glues the value to the next word in the real
    # BERT abstract ("(5.1point absolute improvement)"); the integer
    # part alone must never be treated as the value.
    source = (
        "SQuAD v2.0 Test F1 to 83.1 (5.1point absolute improvement) "
        "across 10tasks at 80.5%accuracy."
    )
    protected, markers = protect(source, "a1b2c3")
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
    protected, markers = protect("SQuAD v1.1 and v2.0 with 1.5.2 builds.", "a1b2c3")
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
    _validate_preserved_numbers(
        source, "Kinetics 700（Carreira 等，2019）和 Kinetics700 片段"
    )
    _validate_preserved_numbers(
        source, "Kinetics 700（Carreira 等，2019）和 Kinetics 700 片段"
    )
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            source, "Kinetics 701（Carreira 等，2019）和 Kinetics700 片段"
        )
    assert error.value.details["missing_numeric_tokens"] == {"700": 1}


def test_url_protection_stops_at_glued_layout_placeholder():
    source = "http://example.edu/2018/04/03/attention.html{v3}In all cases we set the size."
    protected, markers = protect(source, "a1b2c3")
    # The URL and its glued placeholder are one marker; the prose
    # after the placeholder is never swallowed into it.
    assert list(markers.values()) == [
        "http://example.edu/2018/04/03/attention.html{v3}"
    ]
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
    assert required_han_count("A Bayesian Method", field="title") >= 5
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


def test_glossary_terms_carrying_protected_values_are_not_injected():
    # "ResNet-50 -> ResNet-50" can only instruct the model to write
    # the value literally beside its marker; the marker already
    # preserves it. Plain terminology entries survive.
    source = "We train ResNet-50 with multi-head attention and report the F1 score."
    terms = _supported_glossary_terms(
        [
            {"src": "ResNet-50", "tgt": "ResNet-50"},
            {"src": "F1 score", "tgt": "F1 分数"},
            {"src": "multi-head attention", "tgt": "多头注意力"},
        ],
        source,
    )
    assert terms == [{"src": "multi-head attention", "tgt": "多头注意力"}]


def test_hyphen_split_identifier_is_protected_whole():
    # Real ViT p20: "attention weights of ViT- L/16 across all heads".
    # Protecting only "L/16" left "ViT-" visible; the model dropped
    # it, every repair restored just the tail, and the identifier
    # gate rejected the paragraph deterministically.
    source = "we averaged attention weights of ViT- L/16 across all heads"
    protected, markers = protect(source, "splitseed")
    assert list(markers.values()) == ["ViT- L/16"]
    assert "ViT" not in protected and "L/16" not in protected
    marker = next(iter(markers))
    assert restore(f"我们平均了 {marker} 的注意力权重", markers).count("ViT- L/16") == 1
    # Ordinary hyphen-broken words carry no digit in the tail and
    # stay visible for translation.
    protected, markers = protect("informa- tion from pre- trained models", "splitseed")
    assert markers == {}
    assert protected == "informa- tion from pre- trained models"
    # The gate still rejects a rendering that drops the head.
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(source, "我们平均了 L/16 的注意力权重")
    assert error.value.details["missing_identifiers"] == {"ViTL/16": 1}


def test_title_abstract_prompt_states_marker_contract_and_repairs_value_duplication():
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

        def complete(self, messages, request_kind, json_mode=False):
            calls.append((request_kind, messages))
            if request_kind == "title_abstract":
                payload = json.loads(messages[1]["content"])
                markers = re.findall(r"⟪SVC[^⟫]+⟫", payload["abstract"])
                assert markers
                abstract = "该方法将误差降低了 " + markers[0] + "17.5% 。"
                return json.dumps(
                    {"title": "少步扩散采样", "abstract": abstract}, ensure_ascii=False
                ), None
            assert request_kind == "title_abstract_repair"
            payload = json.loads(messages[1]["content"])
            assert payload["validation_error"] == "PROTECTED_CONTENT_MISMATCH"
            markers = re.findall(r"⟪SVC[^⟫]+⟫", payload["source"])
            return "该方法将误差降低了 " + markers[0] + "。", None

    title, abstract, _usage = _translate_title_abstract_with_gateway(
        StubGateway(),
        "Few-Step Diffusion Sampling",
        "The method reduces the error by 17.5% on the benchmark.",
    )
    assert title == "少步扩散采样"
    assert abstract == "该方法将误差降低了 17.5%。"
    assert [kind for kind, _ in calls] == ["title_abstract", "title_abstract_repair"]
    assert "protected-content markers" in calls[0][1][0]["content"]
    assert "do not leave English prose untranslated" in calls[0][1][0]["content"]
    assert DISTRIBUTIONAL_TERM_GUIDANCE in calls[0][1][0]["content"]
    assert TITLE_COMPLETENESS_GUIDANCE in calls[0][1][0]["content"]
    assert "Translate modifier relations, not just words" in calls[0][1][0]["content"]
    assert "Actor-Critic' into natural Chinese (演员—评论家)" in calls[0][1][0]["content"]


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


def test_dotted_leaders_do_not_turn_page_numbers_into_decimals():
    # Table-of-contents leaders glue to the page number in extracted
    # text ("Tasks ...... 10"); the value is 10, not .10, on both sides.
    _validate_preserved_numbers("3.1 Tasks . . . . 10", "3.1 任务 ...... 10")
    _validate_preserved_numbers("the rate is .5 here", "这里的比率是 .5")
    # An ellipsis before a fraction is content, not leaders.
    _validate_preserved_numbers("the rate is ... .5 here", "这里的比率是…….5")


def test_contents_row_values_survive_style_run_boundaries():
    # Real GPT-3 contents paragraph: each entry's page number and the
    # next section number sit in adjacent style runs with no space
    # ("6</style><style>2.1"). Flattening every run boundary invented
    # the value 62.1 on the source side, and leaders glued to the
    # page number in the translation read as .82, so a faithful
    # translation failed numeric validation deterministically and the
    # repair prompt told the model to reproduce the invented values.
    source = (
        "<style id='1'>6</style><style id='3'>2.1 Model and Architectures "
        ". . . . . . . . . . </style><style id='5'>8</style>"
        "<style id='7'>2.2 Training Dataset . . . . . . . . . . </style>"
        "<style id='9'>8</style>"
    )
    translated = (
        "<style id='1'>6</style><style id='3'>2.1 模型与架构......</style>"
        "<style id='5'>8</style><style id='7'>2.2 训练数据集......</style>"
        "<style id='9'>8</style>"
    )
    _validate_preserved_numbers(source, translated)
    # Leaders are protected markers, so the model cannot drop them and
    # collapse the entry onto its page number; restored boundaries
    # carry the separation the layout rendered.
    protected, markers = protect(source, "a1b2c3")
    assert any(". . ." in original for original in markers.values())
    restored = space_rich_boundaries(restore(protected, markers))
    # The separation space sits between runs: inside the next run
    # BabelDOC's typesetting strips it and the values glue again.
    assert "6</style> <style id='3'>2.1" in restored
    assert ". . . </style><style id='5'>8" in restored
    # Wrong or glued values still fail, with the true values named.
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            source, translated.replace("<style id='9'>8</style>", "<style id='9'>9</style>")
        )
    assert error.value.details["missing_numeric_tokens"] == {"8": 1}
    assert error.value.details["unexpected_numeric_tokens"] == {"9": 1}
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            source,
            translated.replace("<style id='1'>6</style><style id='3'>2.1", "<style id='3'>62.1"),
        )
    assert error.value.details["missing_numeric_tokens"] == {"2.1": 1, "6": 1}
    assert error.value.details["unexpected_numeric_tokens"] == {"62.1": 1}


def test_contents_leaders_render_as_line_fill():
    # BabelDOC reflows a contents paragraph as prose and collapses
    # spaced dot leaders to one dot, so entries run together.
    # Fullwidth-dot fill survives typesetting; its count is the source
    # leader count adjusted for title shrink, so each entry fills
    # its line and the next entry wraps.
    source = (
        "<style id='3'>2.1 Model and Architectures " + ". " * 41 + "</style><style id='5'>8</style>"
        "<style id='7'>2.2 Training Dataset " + ". " * 46 + "</style>"
        "<style id='9'>8</style>"
    )
    translated = (
        "<style id='3'>2.1 模型与架构 " + ". " * 41 + "</style>"
        "<style id='5'>8</style>"
        "<style id='7'>2.2 训练数据集 " + ". " * 46 + "</style>"
        "<style id='9'>8</style>"
    )
    rendered = _render_dotted_leaders(source, translated)
    assert ". ." not in rendered
    assert rendered.count("．") > 41 + 46  # shrink compensated
    assert "2.1 模型与架构" in rendered and "2.2 训练数据集" in rendered
    # Numeric identity is unchanged by the fill rendering.
    _validate_preserved_numbers(source, rendered)
    # A longer translated title reduces the fill, never below three.
    long_title = translated.replace("2.1 模型与架构", "2.1 " + "模型与架构的详细说明" * 6)
    rendered_long = _render_dotted_leaders(source, long_title)
    assert rendered_long.count("．") < rendered.count("．")
    assert "．．．" in rendered_long
    # No leaders, no change; an ellipsis is content, not leaders.
    assert _render_dotted_leaders("plain", "纯文本……") == "纯文本……"


def test_contents_entries_without_leaders_render_as_line_fill():
    # Real GPT-3 appendix contents: entries carry no dotted leaders,
    # the gap to the page number is layout whitespace, and the
    # reflowed translation ran them together ("8 结论 40 A … 43 B …").
    # Alternating title/page style runs with nondecreasing pages are
    # the contents structure; each entry gets the same fill.
    source = (
        "<style id='1'>8 Conclusion </style><style id='3'>40</style>"
        "<style id='5'>A Details of Common Crawl Filtering </style><style id='7'>43</style>"
        "<style id='9'>B Details of Model Training </style><style id='11'>43</style>"
        "<style id='13'>C Details of Test Set Contamination Studies </style>"
        "<style id='15'>43</style>"
    )
    translated = (
        "<style id='1'>8 结论 </style><style id='3'>40</style> "
        "<style id='5'>A Common Crawl 筛选的详细信息 </style><style id='7'>43</style> "
        "<style id='9'>B 模型训练的详细信息 </style><style id='11'>43</style> "
        "<style id='13'>C 测试集污染研究的详细信息 </style><style id='15'>43</style>"
    )
    rendered = _render_dotted_leaders(source, translated)
    assert rendered.count("．") > 60
    for fragment in ("8 结论", "A Common Crawl 筛选的详细信息", "B 模型训练的详细信息"):
        assert fragment in rendered
    _validate_preserved_numbers(source, rendered)
    # Decreasing page numbers are not a contents block: no fill.
    prose_source = source.replace(">43</style>", ">9</style>", 1)
    prose_translated = translated.replace(">43</style>", ">9</style>", 1)
    assert _render_dotted_leaders(prose_source, prose_translated) == prose_translated
    # Fewer than three entries, or a source without the structure,
    # leaves the translation untouched.
    two_entries = translated.split("<style id='9'>")[0]
    assert _render_dotted_leaders(source, two_entries) == two_entries
    assert _render_dotted_leaders("plain source", translated) == translated


def test_touching_protected_spans_merge_into_one_marker():
    # BERT's GLUE paragraph carried 26 markers -- style tags directly
    # against URLs, acronyms and years -- and repair repeatedly
    # dropped or glued them. Touching spans are one layout unit and
    # merge; visible text between spans is never hidden.
    source = (
        "<style id='1'>Our GLUE results are obtained from </style>"
        "<style id='7'>https://gluebenchmark.com/ leaderboard</style>"
        "<style id='9'>and </style>"
        "<style id='11'>https://blog.example.com/paper</style>"
        "<style id='13'>.</style>"
    )
    protected, markers = protect(source, "seed1234")
    assert len(markers) == 4
    assert "leaderboard" not in protected
    assert restore(protected, markers) == source


def test_space_split_urls_are_protected_whole():
    # PDF extraction splits URLs with a space; protecting only the
    # first fragment left the rest visible and the model rewrote the
    # URL, dropping the marker (BERT appendix GLUE paragraph).
    source = (
        "obtained from https://gluebenchmark.com/ leaderboard</style> and "
        "https://blog. openai.com/language-unsupervised</style>. "
        "Data at http://image-net.org/challenges/LSVRC/2015/ and the rest."
    )
    protected, markers = protect(source, "seed1234")
    assert "leaderboard" not in protected
    assert "openai.com" not in protected
    assert "and the rest" in protected
    assert restore(protected, markers) == source
    # A footnote URL whose slug breaks at hyphens twice: the visible
    # slug words made the row impossible (echo fails the language
    # gate, translating them breaks the identifier gate) and failed
    # a full-paper run at the coverage gate.
    footnote = (
        "{v1}https://cloudplatform.googleblog.com/2018/06/Cloud- "
        "TPU-now-offers-preemptible-pricing-and-global- availability.html"
    )
    protected, markers = protect(footnote, "seed1234")
    assert "availability" not in protected
    assert "preemptible" not in protected
    assert restore(protected, markers) == footnote
    # A hyphen break before ordinary prose does not swallow the prose.
    prose = "see https://example.com/paper- and the following discussion."
    protected, markers = protect(prose, "seed1234")
    assert "and the following discussion" in protected
    assert restore(protected, markers) == prose


def test_url_protection_and_validation_leave_chinese_sentence_punctuation_outside():
    source = "Our code is at https://bitbucket.org/jkdeng/2sudf/."
    translated = "代码见 https://bitbucket.org/jkdeng/2sudf/.。"
    _validate_preserved_numbers(source, translated)

    cjk_source = "代码地址：https://bitbucket.org/jkdeng/2sudf/。"
    protected, markers = protect(cjk_source, "seed1234")
    assert "。" in protected
    assert "https://bitbucket.org/jkdeng/2sudf/" in markers.values()
    assert restore(protected, markers) == cjk_source

    # Chinese brackets around a link are typesetting, not URL content:
    # extraction used to read ".../datasets）提供" as the URL, so the
    # faithful translation failed as a changed URL on every attempt --
    # batch, whole-paragraph repair and sentence pieces alike, since
    # the protected marker itself restored correctly (DDPM appendix).
    source = (
        "CIFAR10 and CelebA-HQ were loaded as provided by TensorFlow "
        "Datasets (https://www.tensorflow.org/datasets), and LSUN was "
        "prepared using code from StyleGAN."
    )
    translated = (
        "CIFAR10 和 CelebA-HQ 均按 TensorFlow Datasets"
        "（https://www.tensorflow.org/datasets）提供的数据加载，"
        "LSUN 则使用 StyleGAN 的代码准备。"
    )
    _validate_preserved_numbers(source, translated)
    # The same boundary in protection: the bracket stays visible prose
    # and only the URL itself is hidden behind the marker.
    protected, markers = protect(translated, "seed1234")
    assert "https://www.tensorflow.org/datasets" in markers.values()
    assert "（" in protected and "）提供" in protected
    assert restore(protected, markers) == translated
    # Other CJK brackets/quotes and prose glued straight onto the
    # restored value terminate the URL the same way, for DOIs too.
    _validate_preserved_numbers(
        "See https://example.com/paper and doi: 10.1000/xyz123 for details.",
        "见【https://example.com/paper】与（doi: 10.1000/xyz123）了解详情。",
    )
    # A genuinely changed URL inside Chinese brackets still fails.
    with pytest.raises(ServiceError) as error:
        _validate_preserved_numbers(
            source,
            translated.replace("/datasets", "/dataset"),
        )
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"
    assert error.value.details == {
        "missing_url_count": 1,
        "unexpected_url_count": 1,
    }


def test_email_addresses_are_protected_markers():
    source = "Contact llion@google.com or aidan@cs.toronto.edu for details."
    protected, markers = protect(source, "a1b2c3")
    assert "llion@google.com" not in protected
    assert "aidan@cs.toronto.edu" not in protected
    assert restore(protected, markers) == source


def test_glossary_adherence_counts_renderings_without_gating():
    glossary = [
        {"src": "diffusion model", "tgt": "扩散模型"},
        {"src": "denoising", "tgt": "去噪"},
        {"src": "CIFAR-10", "tgt": "CIFAR-10"},
        {"src": "absent term", "tgt": "缺席术语"},
    ]
    rows = [
        ("The diffusion model improves denoising.", "扩散模型改善了降噪。"),
        ("A diffusion model is trained.", "训练了一个扩散模型。"),
        # Synonym rendering: counted as not rendered, never rejected.
        ("The diffusion model samples quickly.", "该生成模型采样很快。"),
        ("Denoising steps matter.", "降噪步骤很重要。"),
        ("Denoising is repeated.", "反复降噪。"),
        ("Denoising again here.", "此处再次降噪。"),
        ("Results on CIFAR-10 improve.", "CIFAR-10 上的结果有所改善。"),
        # Retained unchanged rows are not translations and must not
        # count for or against adherence.
        ("The diffusion model reference.", "The diffusion model reference."),
    ]
    adherence = _glossary_adherence(glossary, rows)
    assert adherence == {
        "terms_evaluated": 3,
        "terms_without_translated_source_rows": 1,
        "source_rows": 8,
        "rendered_rows": 3,
        "row_adherence": round(3 / 8, 4),
        "han_rendering_terms": 2,
        "han_source_rows": 7,
        "han_rendered_rows": 2,
        "han_row_adherence": round(2 / 7, 4),
        "terms_never_rendered": 1,
        "terms_never_rendered_frequent": 1,
        # Named for the quality review: denoising recurs in four rows
        # and its glossary rendering appears in none, while diffusion
        # model (two of three rows) is ordinary variation.
        "low_adherence_term_count": 1,
        "low_adherence_terms": [
            {"src": "denoising", "tgt": "去噪", "source_rows": 4, "rendered_rows": 0}
        ],
    }
    assert _glossary_adherence([], rows) is None


def test_low_adherence_terms_grade_minority_rendering_only():
    glossary = [
        {"src": "tractable", "tgt": "可解"},
        {"src": "variational bound", "tgt": "变分界"},
        {"src": "rare term", "tgt": "罕见术语"},
        {"src": "AdamW", "tgt": "AdamW"},
    ]
    rows = [
        # tractable: three rows, three renderings, none the glossary
        # one -- the inconsistency the review must name.
        ("The posterior is tractable.", "该后验分布是可处理的。"),
        ("Tractable inference helps.", "可计算的推断有帮助。"),
        ("It remains tractable here.", "此处仍可估计。"),
        # variational bound: half the rows use the rendering; a
        # pronominalised or synonymous other half is not flagged.
        ("The variational bound tightens.", "变分界收紧。"),
        ("The variational bound is loose.", "该界较松。"),
        ("A variational bound follows.", "由此得到变分界。"),
        ("The variational bound holds.", "该下界成立。"),
        # rare term: never rendered, but only two rows -- one
        # pronominalisation explains it, so it stays unflagged.
        ("A rare term appears.", "出现了一个词。"),
        ("The rare term returns.", "该词再次出现。"),
        # Proper names kept in the source language are not the
        # consistency signal that can fail.
        ("AdamW optimizes.", "优化器进行优化。"),
        ("AdamW converges.", "优化器收敛。"),
        ("AdamW restarts.", "优化器重启。"),
    ]
    adherence = _glossary_adherence(glossary, rows)
    assert adherence["low_adherence_term_count"] == 1
    assert adherence["low_adherence_terms"] == [
        {"src": "tractable", "tgt": "可解", "source_rows": 3, "rendered_rows": 0}
    ]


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


@pytest.mark.parametrize(
    ("source", "partial", "translated", "residual"),
    [
        (
            "Δp ← LLM k-shot predictions(x,j) // Call",
            "Δp ← LLM k-shot predictions(x,j) // Call",
            "Δp ← LLM k-shot predictions(x,j) // 调用",
            "call",
        ),
        (
            "max_confidence ← confidence // Keep track",
            "max_confidence ← confidence // Keep 跟踪",
            "max_confidence ← confidence // 跟踪",
            "keep",
        ),
        (
            "max_confidence ← confidence // Keep track",
            "max_confidence ← confidence // 保持 track",
            "max_confidence ← confidence // 持续跟踪",
            "track",
        ),
    ],
)
def test_inline_pseudocode_comment_residue_is_translated_without_changing_code(
    source, partial, translated, residual
):
    classification = classify_row(source, "fallback_line")

    assert classification.evidence == "short_fragment"
    assert classification.should_translate
    with pytest.raises(ServiceError):
        validate_paragraph(source, source, layout_label="fallback_line")
    assert _untranslated_english_fragments(source, partial) == [residual]
    with pytest.raises(ServiceError):
        validate_paragraph(source, partial, layout_label="fallback_line")
    validate_paragraph(source, translated, layout_label="fallback_line")


def test_translating_inline_comment_preserves_pseudocode_expression():
    source = "max_confidence ← confidence // Keep track"
    changed_expression = "max_confidence ← confidence + 1 // 跟踪"

    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, changed_expression, layout_label="fallback_line")
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"


def test_parenthetical_annotation_is_translated_without_changing_expression():
    # The assignment is notation and stays verbatim; the trailing
    # parenthetical is prose and must translate -- the same
    # ownership the // comment shape already had.
    source = "m0 ←0 (Initialize 1st moment vector)"
    classification = classify_row(source, "plain text")
    assert classification.evidence == "short_fragment"
    assert classification.should_translate
    validate_paragraph(
        source, "m0 ←0 (初始化第 1 阶矩向量)", layout_label="plain text", required=True
    )
    with pytest.raises(ServiceError):
        validate_paragraph(source, source, layout_label="plain text", required=True)
    with pytest.raises(ServiceError):
        validate_paragraph(
            source,
            "m0 ←1 (初始化第 1 阶矩向量)",
            layout_label="plain text",
            required=True,
        )


def test_styled_caption_parenthetical_is_prose_not_inline_annotation():
    # The ``id=`` inside a style tag is layout apparatus, not an
    # assignment: a styled caption ending in a prose parenthetical
    # (CLIP Table 4) translates whole, and no faithful rendering can
    # keep an English "expression" prefix byte-identical. Operator
    # evidence is judged on the plain surface; a styled true
    # annotation and a placeholder-only prefix still isolate.
    source = (
        "<style id='1'>Table 4. </style>Percent accuracy on Race, Gender, andAge "
        "classification of images in FairFace categories ‘Black,’ ‘Indian,’ "
        "‘East Asian,’ ‘Southeast Asian,’ ‘Middle Eastern,’ and ‘Latino’ "
        "(grouped to- gether as FairFace category ‘Non-White’)"
    )
    classification = classify_row(source, "table_footnote")
    assert classification.should_translate
    assert classification.evidence != "short_fragment"
    validate_paragraph(
        source,
        "<style id='1'>表 4。</style>FairFace 类别‘Black’、‘Indian’、‘East Asian’、"
        "‘Southeast Asian’、‘Middle Eastern’和‘Latino’中图像的种族、性别和年龄"
        "分类准确率百分比（合并为 FairFace 类别‘Non-White’）",
        layout_label="table_footnote",
        required=True,
    )
    styled_annotation = "<style id='1'>m0 ←0</style> (Initialize 1st moment vector)"
    assert classify_row(styled_annotation, "plain text").evidence == "short_fragment"
    validate_paragraph(
        styled_annotation,
        "<style id='1'>m0 ←0</style> (初始化第 1 阶矩向量)",
        layout_label="plain text",
        required=True,
    )
    with pytest.raises(ServiceError):
        validate_paragraph(
            styled_annotation,
            "<style id='1'>m0 ←1</style> (初始化第 1 阶矩向量)",
            layout_label="plain text",
            required=True,
        )
    placeholder_prefix = "α {v1} (learning rate schedule for training)"
    assert classify_row(placeholder_prefix, "plain text").evidence == "short_fragment"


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
        "<style id='11'>K</style>{v13}<style id='14'>arkk</style>"
        "{v16}<style id='17'>ainen</style>",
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
                    without_engine_apparatus(
                        source.format(name=source_form), style_tags=True
                    ),
                    without_engine_apparatus(
                        translated.format(name=output_form), style_tags=True
                    ),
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
        "本节中，using bias probes inspired by those outlined in "
        "K¨ arkk¨ ainen & Joo。",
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
    assert _paper_title_echoed(
        "4.3. Results on ImageNet-LT", "4.3. Results on ImageNet-LT"
    )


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


def test_protection_keeps_residual_prose_prefix_visible():
    protected, markers = protect("corresponding2D representation", "test-marker")

    assert "corresponding" in protected
    assert "corresponding" not in " ".join(markers.values())
    assert "2" in markers.values()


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
    protected, markers = protect(source, "test-marker")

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
    protected, markers = protect(source, "test-marker")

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


def test_glossary_renderings_are_canonical_and_measured_fairly():
    # Parenthetical glosses and slash alternatives are not one
    # rendering; the supported glossary keeps the main form only,
    # while a slash mirroring the source term is one rendering.
    source = "Low-rank adaptation adapts RoBERTa with an encoder/decoder stack."
    terms = _supported_glossary_terms(
        [
            {"src": "Low-rank adaptation", "tgt": "低秩适配（LoRA）"},
            {"src": "encoder/decoder", "tgt": "编码器/解码器"},
        ],
        source,
    )
    assert terms == [
        {"src": "Low-rank adaptation", "tgt": "低秩适配"},
        {"src": "encoder/decoder", "tgt": "编码器/解码器"},
    ]
    # Spacing around Latin fragments and a dropped gloss are
    # typesetting, not inconsistency; a synonym still misses.
    glossary = [
        {"src": "adaptation", "tgt": "低秩适配（LoRA）"},
        {"src": "RoBERTa model", "tgt": "RoBERTa 模型"},
        {"src": "fine-tuning", "tgt": "微调"},
    ]
    rows = [
        ("The adaptation works.", "低秩适配有效。"),
        ("The RoBERTa model wins.", "RoBERTa模型胜出。"),
        ("Fine-tuning helps.", "精细调整有帮助。"),
    ]
    adherence = _glossary_adherence(glossary, rows)
    assert adherence["han_rendered_rows"] == 2
    assert adherence["han_source_rows"] == 3
    assert adherence["terms_never_rendered_frequent"] == 0


def test_glossary_rendering_form_rules_reject_unusable_shapes():
    # Renderings whose shape cannot be used at every mention are
    # dropped or canonicalised before injection, deterministically:
    # a lone acronym expanded into Han (the body keeps the acronym,
    # so the entry manufactures the inconsistency adherence then
    # reports), a proper name with a category noun glued on, and a
    # trailing modifier particle. Composite acronym renderings are
    # compositional, not expansions, and survive for model review.
    source = (
        "OCR and AI help; ZS CLIP transfers. The Youtube-BB split and "
        "the pre-trained encoder are evaluated."
    )
    terms = _supported_glossary_terms(
        [
            {"src": "OCR", "tgt": "光学字符识别"},
            {"src": "AI", "tgt": "人工智能"},
            {"src": "ZS CLIP", "tgt": "零样本CLIP"},
            {"src": "Youtube-BB", "tgt": "YouTube-BB 数据集"},
            {"src": "pre-trained", "tgt": "预训练的"},
        ],
        source,
    )
    assert terms == [
        {"src": "ZS CLIP", "tgt": "零样本CLIP"},
        {"src": "Youtube-BB", "tgt": "Youtube-BB"},
        {"src": "pre-trained", "tgt": "预训练"},
    ]


def test_glossary_filter_shares_classification_affiliation_vocabulary():
    # The glossary filter and row routing must agree on what an
    # affiliation is: accented and academy affiliations are retained
    # untranslated by classification, so they must not enter the
    # glossary as terms either. Ordinary terms still pass.
    source = (
        "Researchers at Université de Montréal and the Chinese Academy "
        "of Sciences study attention mechanisms in depth."
    )
    terms = _supported_glossary_terms(
        [
            {"src": "Université de Montréal", "tgt": "蒙特利尔大学"},
            {"src": "Chinese Academy of Sciences", "tgt": "中国科学院"},
            {"src": "attention mechanisms", "tgt": "注意力机制"},
        ],
        source,
    )
    assert terms == [{"src": "attention mechanisms", "tgt": "注意力机制"}]


def test_styled_quantity_does_not_freeze_surrounding_prose():
    source = "We trained on<style>256</style>examples from each group."
    protected, markers = protect(source, "abcdef")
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
    protected, markers = protect(source, "abcdef")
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
    visible, markers = protect(source, "abcd")
    assert "originaltextiscompressedby" in visible
    assert "500xCom- pressor" in markers.values()
    _validate_preserved_numbers(source, "图 1：原文由 500xCompressor 压缩后用于下游任务。")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(source, "图 1：原文由 500xComputer 压缩后用于下游任务。")


def test_split_decimal_after_styled_conjunction_is_one_marker():
    source = "<style id='1'>and</style><style id='2'>29</style><style id='3'>.</style>7"
    _, markers = protect(source, "abcd")
    assert any("29</style><style id='3'>.</style>7" in token for token in markers.values())


def test_dataset_modifier_is_translatable_without_changing_identifier():
    source = "our ImageNet- 1K-trained model"
    visible, markers = protect(source, "abcd")
    assert "trained" in visible
    assert "ImageNet-1K" in markers.values()
    _validate_preserved_numbers(source, "我们在 ImageNet-1K 上训练的模型")
    with pytest.raises(ServiceError):
        _validate_preserved_numbers(source, "我们在 ImageNet-2K 上训练的模型")


def test_uppercase_title_accepts_concise_chinese_acronym_heading():
    source = "B.2 IMPLEMENTATION OFGCNII"
    assert required_han_count(source, layout_label="title") == 2
    validate_paragraph(source, "B.2 GCNII 的实现", layout_label="title")
