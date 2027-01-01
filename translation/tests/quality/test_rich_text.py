import pytest

from scisvc.errors import ServiceError
from scisvc.inspection.rows import _restore_babeldoc_placeholders
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import protect, restore
from scisvc.quality.rich_text import _validate_rich_tags


def test_author_year_citations_are_protected_as_complete_spans():
    source = "Prior work (Smith et al., 2024) and (Hinton & Van Camp, 1993) supports this claim."
    protected, markers = protect(source)
    assert "Smith" not in protected
    assert "Hinton" not in protected
    assert len(markers) == 2
    assert restore(protected, markers) == source


def test_semicolon_and_narrative_author_year_citations_are_protected():
    source = (
        "Prior work (Izmailov et al., 2021b; Sommer et al., 2024) supports the result; "
        "Izmailov et al. (2021b) discuss the same behavior."
    )
    protected, markers = protect(source)
    assert "2021b" not in protected
    assert "2024" not in protected
    assert any(
        value == "(Izmailov et al., 2021b; Sommer et al., 2024)" for value in markers.values()
    )
    assert any(value == "Izmailov et al. (2021b)" for value in markers.values())
    assert restore(protected, markers) == source


def test_compact_narrative_year_suffixes_stay_as_citations():
    source = "Izmailov et al. (2021a;b) report the result."
    protected, markers = protect(source)
    assert any(value == "Izmailov et al. (2021a;b)" for value in markers.values())
    assert restore(protected, markers) == source


def test_narrative_citation_protection_spans_rich_text_boundaries():
    source = "Prior work by Izmailov et al. (2021a;<style id='1'>b</style>) supports this claim."
    protected, markers = protect(source)
    assert list(markers.values()) == ["Izmailov et al. (2021a;<style id='1'>b</style>)"]
    assert restore(protected, markers) == source


def test_rich_text_author_year_markers_can_move_with_target_word_order():
    source = "Prior evidence (Bochkina, <style id='1'>2019</style>) supports the claim."
    _protected, markers = protect(source)
    citation = next(marker for marker, value in markers.items() if "Bochkina" in value)
    restored = restore(f"该结果获得了支持 {citation}。", markers)
    assert "Bochkina" in restored and "2019" in restored


def test_balanced_rich_text_markers_can_move_with_translated_phrases():
    source = "We compare <style id='1'>bold text</style> and <style id='2'>italic text</style>."
    _protected, markers = protect(source)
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
    protected, markers = protect("Loss fell to 0.05.")
    with pytest.raises(ServiceError) as error:
        restore(protected.replace(next(iter(markers)), ""), markers)
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"


def test_protected_values_follow_translated_word_order():
    source = "Method A reaches 95% accuracy; method B reaches 30%."
    _protected, markers = protect(source)
    marker_95 = next(marker for marker, value in markers.items() if value == "95%")
    marker_30 = next(marker for marker, value in markers.items() if value == "30%")

    translated = restore(f"方法 B 的准确率为 {marker_30}，而方法 A 为 {marker_95}。", markers)

    assert translated == "方法 B 的准确率为 30%，而方法 A 为 95%。"


def test_acronyms_can_follow_target_language_word_order():
    source = "We use IMDB with BNN."
    _protected, markers = protect(source)
    imdb, bnn = markers
    restored = restore(f"{bnn} 结合 {imdb}", markers)
    assert restored == "BNN 结合 IMDB"


def test_author_year_citations_can_follow_target_language_word_order():
    source = "Prior work by Smith (2020) and Jones (2021a) supports the result."
    _protected, markers = protect(source)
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


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Step 8.<style>17: </style>Else", "Step 8. 17: Else"),
        ("步骤 8.<style>17：</style>否则", "步骤 8. 17： 否则"),
        ("0<style>.</style>05", "0.05"),
        ("2,<style>145</style>", "2,145"),
    ],
)
def test_instruction_labels_and_decimal_parts(text, expected):
    from scisvc.quality.rich_text import flatten_rich_text

    assert flatten_rich_text(text) == expected


def test_named_fields_survive_translation_outside_quotes():
    source = "Use {length_in_cm} and {height} to estimate the area of the rectangle."
    masked, markers = protect(source)
    assert "length_in_cm" not in masked and "height" not in masked
    assert "estimate the area" in masked
    assert restore(masked, markers) == source
    target = "使用 {height} 和 {length_in_cm} 来估计这个矩形的面积。"
    validate_paragraph(source, target)
    for replacement in ("", "{长度}", "{height}", "{Length_in_cm}"):
        with pytest.raises(ServiceError, match="template field"):
            validate_paragraph(source, target.replace("{length_in_cm}", replacement))


def test_field_names_can_span_styles_without_absorbing_nearby_text():
    value = "Report the {base_<style>rate</style>} and the average score."
    protected, markers = protect(value)
    assert "base_" not in protected and "rate" not in protected
    assert "average score" in protected
    assert restore(protected, markers) == value


def test_optimization_operator_is_one_value_even_in_a_numbered_instruction():
    from scisvc.classification.decision import classify_row

    row = "<style id='1'>15: </style>{v3}arg min{v4}"
    assert classify_row(row, "plain text").preserve
    sentence = "We select the point by computing the arg min of the losses."
    assert classify_row(sentence, "plain text").should_translate
    masked, values = protect(sentence)
    assert "arg min" not in masked
    assert restore(masked, values) == sentence


def test_citation_lists_keep_names_without_excusing_untranslated_prose():
    citation = "(Tan, Lee, and Jones 2024; van der Meer and Gómez 2025)"
    source = (
        f"We follow the protocol {citation} and measure classification accuracy on unseen data."
    )
    masked, markers = protect(source)
    assert list(markers.values()) == [citation]
    assert restore(masked, markers) == source
    target = f"我们遵循流程 {citation}，并在未见过的数据上测量分类准确率。"
    validate_paragraph(source, target, layout_label="plain text")
    with pytest.raises(ServiceError, match="untranslated English prose"):
        validate_paragraph(
            source,
            f"我们遵循流程 {citation}，并 measure classification accuracy on unseen data。",
            layout_label="plain text",
        )


def test_prices_leave_the_question_visible_next_to_mathematical_expressions():
    text = r"Pay $15.50 for one and $18.50 for another. $x < y$ and $\sim$3 trials."
    source, markers = protect(text)
    assert source == "Pay [[V1]] for one and [[V2]] for another. [[V3]] and [[V4]] trials."
    assert restore(source, markers) == text

    printed = r"First $5.\nNext ${v1}.\nTotal: $10, so $a + b$ and $2 / \text{batch size}$."
    masked, markers = protect(printed)
    assert "Next" in masked and "Total:" in masked
    assert r"$a + b$" in markers.values() and r"$2 / \text{batch size}$" in markers.values()
    assert restore(masked, markers) == printed


def test_author_math_does_not_hide_the_sentence_between_two_expressions():
    from scisvc.provider.summary import prepare_summary

    name = r"$ \mathrm{Cov}(X,Y) $"
    factor = r"$\textbf{1.75$\times$}$"
    cap = r"$\text{up to $\sqrt{x}$ steps}$"
    text = f"Consider {name}. We measure the change using {factor} and allow {cap}."
    field = prepare_summary("Estimation", text)["abstract"]
    assert "We measure the change using" in field.text
    assert list(field.markers.values()) == [name, factor, cap]
    assert restore(field.text, field.markers) == text


def test_separate_currency_from_inline_math_even_with_spacing_and_escapes():
    text = r"The price fell from $ 700 million to $ 200 million. Compare $\$40$ to $ n $."
    masked, markers = protect(text)
    assert "million to" in masked and "Compare" in masked
    assert r"$\$40$" in markers.values() and "$ n $" in markers.values()
    assert restore(masked, markers) == text


def test_masking_an_inner_expression_does_not_invent_a_new_formula():
    text = r"Obtain a $(2/3 - $\delta$)$-approximation with high probability."
    masked, markers = protect(text)
    assert any(r"$\delta$" in value for value in markers.values())
    assert restore(masked, markers) == text


@pytest.mark.parametrize("extra", [r"$a\times b$", r"\(q\)", r"$$f(x)$$", r"\[x+1\]"])
def test_restoring_all_markers_cannot_introduce_another_formula(extra):
    # An engine glyph run or a source formula already owns the notation.
    # Returning every ID once cannot legitimize a second TeX copy.
    markers = {"[[V1]]": "{v1}", "[[V2]]": r"$q$"}
    with pytest.raises(ServiceError, match="formula") as exc:
        restore(f"给定 [[V1]]{extra}，求 [[V2]]。", markers)
    assert exc.value.code == "PROTECTED_CONTENT_MISMATCH"
    assert restore("求 [[V2]]，给定 [[V1]]。", markers) == "求 $q$，给定 {v1}。"


def test_a_lowercased_acronym_next_to_a_tool_name_is_not_a_prose_pair():
    from scisvc.quality.residual import _untranslated_english_fragments

    text = "Use the DPT module in the provided <style id='1'>dpt</style> tensor environment."
    result = "在提供的 <style id='1'>dpt</style> tensor 环境中使用 DPT 模块。"
    assert not _untranslated_english_fragments(text, result)
    assert "tensor environment" in _untranslated_english_fragments(
        text, "在提供的 <style id='1'>dpt</style> tensor environment 中使用 DPT 模块。"
    )


def test_formula_reordering_allows_one_outer_style_edge_without_moving_visible_content():
    from scisvc.quality.rich_text import fit_formula_styles

    opening = "<style id='1'>"
    switch = "</style>{v3}<style id='4'>"
    src = f"{opening}Given {switch} in a batch</style> we proceed."
    out = f"{opening}给定批内</style>的{switch}，可继续。"
    fixed = fit_formula_styles(src, out)
    assert fixed == f"{opening}给定批内的{switch}</style>，可继续。"
    _validate_rich_tags(src, fixed)
    # A dropped marker and a shift across a sentence remain invalid.
    for damaged in (out.replace("{v3}", ""), out.replace("的", "。")):
        assert fit_formula_styles(src, damaged) == damaged

    src = f"Evaluate {{v1}} and {{v2}} at {{v3}}{opening} steps</style>."
    out = f"在第 {{v3}}{opening} 步计算 {{v1}} 和 {{v2}} 的值</style>。"
    fixed = fit_formula_styles(src, out)
    assert fixed == f"在第 {{v3}} 步计算 {{v1}} 和 {{v2}}{opening} 的值</style>。"
    _validate_rich_tags(src, fixed)
    assert fit_formula_styles(src, fixed) == fixed
    assert fit_formula_styles(src, out.replace("{v2}", "{v1}")) == out.replace("{v2}", "{v1}")


def test_leading_condition_keeps_its_two_expressions_before_the_reordered_subject():
    from scisvc.quality.rich_text import fit_formula_styles

    first = "<style id='1'>"
    unit = "</style>{v3}<style id='4'>"
    a = "</style>{v6}<style id='7'>"
    b = "</style>{v9}<style id='10'>"
    src = f"{first}Quantity{unit} is undefined if {a} or {b}.</style>"
    out = f"若{a}或{b}，则{first}量{unit}未定义。</style>"
    shifted = fit_formula_styles(src, out)
    assert shifted == f"{first}若{a}或{b}，则量{unit}未定义。</style>"
    _validate_rich_tags(src, shifted)
    assert fit_formula_styles(src, shifted) == shifted
    for damaged in (
        out.replace("{v9}", "{v6}"),
        out.replace("{v6}", ""),
        out.replace("，则", "。"),
        out.replace("id='7'", "id='2'"),
        out.replace(first, first + first),
        out.replace("若", "若{v13}"),
    ):
        assert fit_formula_styles(src, damaged) == damaged


def test_reordering_an_expression_subject_keeps_its_sibling_glyph_and_does_not_capture_other_tags():
    from scisvc.quality.rich_text import fit_formula_styles

    subject = "{v1}<style id='2'>"
    x = "</style>{v5}<style id='6'>"
    y = "</style>{v8}<style id='9'>"
    src = f"{subject} is zero if {x} or {y}.</style>"
    out = f"当{x}或{y}时，{subject}为零。</style>"
    fixed = fit_formula_styles(src, out)
    assert fixed == f"当{x.removeprefix('</style>')}或{y}时，</style>{subject}为零。</style>"
    _validate_rich_tags(src, fixed)
    assert fit_formula_styles(src, fixed) == fixed
    for damaged in (
        out.replace("，", "。"),
        out.replace("{v5}", "{v8}"),
        out.replace("{v1}", ""),
        out.replace("id='9'", "id='3'"),
        out.replace(subject, subject + subject),
        out.replace(subject, "{v1}等<style id='2'>"),
    ):
        assert fit_formula_styles(src, damaged) == damaged


@pytest.mark.parametrize(
    ("source", "candidate", "expected"),
    [
        (
            "A field (with <style id='4'>coefficient</style>{v3}) is given.",
            "给定一个场（系数为</style>{v3} 的<style id='4'>向量场）。",
            "给定一个场（系数为{v3} 的<style id='4'>向量场</style>）。",
        ),
        (
            "Consider the case [{v3}<style id='4'>-level</style> tree].",
            "考虑【级别</style>为{v3}<style id='4'>的树】。",
            "考虑【<style id='4'>级别</style>为{v3}的树】。",
        ),
    ],
)
def test_styled_expression_can_reverse_order_inside_an_aside(source, candidate, expected):
    from scisvc.quality.rich_text import fit_formula_styles
    from scisvc.text_shape import RICH_TAG_PATTERN

    fixed = fit_formula_styles(source, candidate)
    assert fixed == expected
    assert RICH_TAG_PATTERN.sub("", fixed) == RICH_TAG_PATTERN.sub("", candidate)
    _validate_rich_tags(source, fixed)
    assert fit_formula_styles(source, fixed) == fixed


def test_multiple_independent_formula_phrases_are_repaired_together_or_not_at_all():
    from scisvc.quality.rich_text import fit_formula_styles
    from scisvc.text_shape import RICH_TAG_PATTERN

    source = (
        "Compare two fields (with <style id='1'>weight</style>{v1}) "
        "and [with <style id='2'>power</style>{v2}]."
    )
    candidate = (
        "比较两个场（权重为</style>{v1}的<style id='1'>场）"
        "和【功率为</style>{v2}的<style id='2'>场】。"
    )
    fixed = fit_formula_styles(source, candidate)
    _validate_rich_tags(source, fixed)
    assert RICH_TAG_PATTERN.sub("", fixed) == RICH_TAG_PATTERN.sub("", candidate)
    assert fit_formula_styles(source, fixed) == fixed
    broken = candidate.replace("【", "（")
    assert fit_formula_styles(source, broken) == broken


def test_enclosed_style_requires_a_unique_intact_phrase_and_sibling_formula():
    from scisvc.quality.rich_text import fit_formula_styles

    source = "A field (with <style id='4'>coefficient</style>{v3}) is given."
    candidate = "给定一个场（系数为</style>{v3} 的<style id='4'>向量场）。"
    for damaged in (
        candidate.replace("{v3}", "{v8}"),
        candidate.replace("{v3}", ""),
        candidate.replace("</style>", ""),
        candidate.replace("id='4'", "id='7'"),
        candidate.replace("向量场", ""),
        candidate.replace("）", "]"),
        candidate.replace("（", ""),
        candidate.replace(" 的", "。这是"),
        candidate.replace(" 的", "，得到"),
    ):
        assert fit_formula_styles(source, damaged) == damaged
        with pytest.raises(ServiceError):
            _validate_rich_tags(source, damaged)
    for ambiguous in ("{v3}", "{v9}", "<a href='a'>x</a>", "<i>x</i>"):
        src = source.replace("with", ambiguous)
        out = candidate.replace(" 的", ambiguous)
        assert fit_formula_styles(src, out) == out
    src = source.replace("coefficient", "coefficient{v3}").replace("</style>{v3}", "</style>")
    assert fit_formula_styles(src, candidate) == candidate


def test_invented_parentheses_do_not_double_wrap_a_citation_or_render_an_empty_pair():
    from scisvc.translation.markers import unwrap_marker_echoes

    markers = {
        "[[V1]]": "(</style><style id='5'>Sun, 2019</style><style id='7'>)",
        "[[V2]]": "</style>",
        "[[V3]]": "（a）",
        "[[V4]]": "(a) and (b)",
        "[[V5]]": "{v3}",
    }
    source = "Prior work [[V1]].[[V2]] Compare ([[V3]]) and [[V4]] with [[V5]]."
    out = "已有研究（ [[V1]] ）。（[[V2]]）比较（[[V3]]）和（[[V4]]）与([[V5]])。"
    assert unwrap_marker_echoes(out, source, markers) == (
        "已有研究[[V1]]。[[V2]]比较（[[V3]]）和（[[V4]]）与([[V5]])。"
    )
    for malformed in ("（[[V1]])", "（[[V7]]）", "(see [[V1]])"):
        assert unwrap_marker_echoes(malformed, source, markers) == malformed
