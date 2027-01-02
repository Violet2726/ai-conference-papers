import json

import pytest

from scisvc.errors import ServiceError
from scisvc.translation.source import render_inline_values
from tests.translation.support import _batch_prompt, _batch_texts, _translator_with_completion


def test_glyph_readings_own_commas_across_style_boundaries():
    source = "See {v1} and the results {v3} and groups {v4}"
    translated = "参见 {v1}<style id='2'>，以及结果</style>{v3}、各组 {v4}。"
    assert (
        render_inline_values(
            source, translated, {"{v1}": "[29, 31],", "{v3}": "β,", "{v4}": "[4],"}
        )
        == "参见 {v1}<style id='2'>以及结果</style>{v3}各组 {v4}"
    )
    assert (
        render_inline_values(source, translated, {"{v1}": "[29, 31]", "{v3}": "β", "{v4}": "[4]"})
        == translated
    )
    assert render_inline_values(source, translated, None) == translated


def test_only_strip_an_immediate_spelling_of_a_verified_glyph_label():
    source = "The annotators compare {v1} and {v2} for each answer."
    labels = {"{v1}": "INPUT", "{v2}": "CLASS"}
    out = "标注员对每个回答的 {v1} INPUT 和 CLASS {v2} 进行比较。"
    assert render_inline_values(source, out, labels) == "标注员对每个回答的 {v1} 和 {v2} 进行比较。"
    assert render_inline_values(source + " INPUT and CLASS", out, labels) == out
    for other in (
        "保持 {v1} INPUTS 和 SUBCLASS {v2}",
        "保持 {v1}INPUT(x) 和 CLASS²{v2}",
        "保持 {v1}INPUTα 和 βCLASS{v2}",
        "{v1}，即 INPUT 和 CLASS。{v2}",
        "{v1} x = {v2}",
    ):
        assert render_inline_values(source, other, labels) == other
    assert render_inline_values("rate {v1}", "{v1} x", {"{v1}": "x"}) == "{v1} x"
    assert render_inline_values("rate {v1}", "{v1} INPUT", {"{v1}": "INPUT + 1"}) == "{v1} INPUT"


def test_model_echoes_of_boxed_labels_are_not_printed_twice(monkeypatch):
    requests = []

    def complete(messages, **options):
        requests.append(options["request_kind"])
        return json.dumps({"0": "标注员识别 [[V1]] INPUT 和 [[V2]] CLASS 标签来决定相关性。"})

    row = dict(
        id=0,
        input="The annotators identify {v1} and {v2} labels to determine relevance.",
        layout_label="plain text",
        formula_placeholders_hint=str({"{v1}": "INPUT", "{v2}": "CLASS"}),
    )
    translator = _translator_with_completion(monkeypatch, complete)
    data = json.loads(
        translator.do_llm_translate(_batch_prompt([row]), {"request_json_mode": True})
    )
    assert data == [{"id": 0, "output": "标注员识别 {v1} 和 {v2} 标签来决定相关性。"}]
    assert requests == ["paragraph_batch"]


def test_exact_inline_readings_are_not_extra_measurements(monkeypatch):
    def complete(messages, **options):
        assert options["request_kind"] == "paragraph_batch"
        return json.dumps(
            {"0": "我们评估 [[V1]]GraphSAGE 的前提是 [[V2]]n ≥ 17 且误差低于 [[V3]]δ。"}
        )

    row = dict(
        id=0,
        input="We evaluate {v1}<style id='2'> only when </style>{v4}"
        "<style id='5'> and the error stays below </style>{v7}.",
        formula_placeholders_hint=str({"{v1}": "GraphSAGE", "{v4}": "n ≥ 17", "{v7}": "δ"}),
    )
    translator = _translator_with_completion(monkeypatch, complete)
    result = translator.do_llm_translate(_batch_prompt([row]), {"request_json_mode": True})
    assert json.loads(result)[0]["output"] == (
        "我们评估 {v1}<style id='2'> 的前提是 </style>{v4}<style id='5'> 且误差低于 </style>{v7}。"
    )


def test_equation_echo_needs_a_whole_reading_and_a_clean_boundary():
    from scisvc.translation.recovery import restore_model_text

    def recover(text, value="n ≥ 17", prefix="Test ", marked="{v1}"):
        return restore_model_text(
            None, text, prefix + "[[V1]].", {"[[V1]]": marked}, formulas={"{v1}": value}
        )[1]

    copied = "检验 [[V1]]n ≥ 17。"
    assert recover(copied) == "检验 [[V1]]。"
    assert recover(copied, prefix="Compare n ≥ 17 to ") == copied
    assert recover(copied, marked="{v1} and") == copied
    assert recover(copied, value="n ≥ 17%") == copied
    for extension in ("0", ".6", ",000", "×", "%", "ms", "+m", "–19", "(k)"):
        different = "检验 [[V1]]n ≥ 17" + extension + "。"
        assert recover(different) == different
    assert recover("[[V1]]5。", value="5") == "[[V1]]5。"
    assert recover("[[V1]] x。", value="x") == "[[V1]] x。"
    for reading in ("x(cid:23)", "n�", "™"):
        text = "{v1}" + ("TM" if reading == "™" else reading) + "。"
        assert render_inline_values("Test {v1}.", text, {"{v1}": reading}) == text


def test_reused_text_renders_with_the_citation_in_each_row(monkeypatch):
    requests = []

    def completion(messages, **_kwargs):
        texts = _batch_texts(messages[-1]["content"])
        requests.append(texts)
        return json.dumps({k: "我们使用先前的方法 [[V1]]，并报告结果。" for k in texts})

    source = "We use the previous method {v1}and report the results."
    rows = [
        dict(
            id=i,
            input=source,
            layout_label="plain text",
            formula_placeholders_hint=str({"{v1}": glyphs}),
        )
        for i, glyphs in enumerate(("[1],", "[2]"))
    ]
    translator = _translator_with_completion(monkeypatch, completion)
    outputs = json.loads(
        translator.do_llm_translate(_batch_prompt(rows), {"request_json_mode": True})
    )
    assert outputs == [
        {"id": 0, "output": "我们使用先前的方法 {v1}并报告结果。"},
        {"id": 1, "output": "我们使用先前的方法 {v1}，并报告结果。"},
    ]
    # Without a row ID neither occurrence can supply the other's reading.
    assert translator.do_translate(source) == outputs[1]["output"]
    assert translator._batch_rows[source].formulas is None
    assert len(requests) == 1


def test_one_row_callback_retains_the_source_expression(monkeypatch):
    def completion(messages, **kwargs):
        if kwargs["request_kind"] == "paragraph_batch":
            raise ServiceError("MODEL_OUTPUT_INVALID", "Missing row", 422)
        assert '"[12],"' in messages[-1]["content"]
        return "我们比较了报告的结果 [[V1]]，并重复测量。"

    source = "We compare the reported results {v3}and repeat the measurements."
    row = dict(
        id=0, input=source, layout_label="plain text", formula_placeholders_hint="{'{v3}': '[12],'}"
    )
    translator = _translator_with_completion(monkeypatch, completion)
    with pytest.raises(ServiceError, match="Missing row"):
        translator.do_llm_translate(_batch_prompt([row]), {"request_json_mode": True})
    assert translator.do_translate(source) == "我们比较了报告的结果 {v3}并重复测量。"


def test_parentheses_never_join_an_acronym_to_an_unrelated_value():
    from scisvc.protection import protect, restore

    for value in ("(Smith et al., 2024)", "{v1}", "25%"):
        raw = "This metric (ABC) " + value + " is often useful."
        marked, units = protect(raw)
        assert "([[V1]]) [[V2]]" in marked
        assert list(units.values()) == ["ABC", value]
        assert restore(marked, units) == raw


def test_chinese_prose_stops_and_pairs_across_styles():
    from scisvc.translation.source import _restore_source_surface

    src = "The term (AB) uses a prior (Smith, 2023)."
    translated = "该术语（AB) 使用先验 (Smith, 2023)。<style id='1'>。另见下文。</style>"
    assert (
        _restore_source_surface(src, translated)
        == "该术语（AB） 使用先验 (Smith, 2023)。<style id='1'>另见下文。</style>"
    )
    unchanged = "区间 (0, 1] 与 {v1}({v2})，参见 (Jones et al., 2022)。"
    assert _restore_source_surface(src, unchanged) == unchanged


def test_marked_prose_is_distinct_from_math_and_affiliations():
    from scisvc.classification.decision import classify_row

    for note in (
        "<style id='1'>* </style>Shared supervision",
        "† Initial experiments",
        "1 Public resources.",
    ):
        assert classify_row(note, "abandon").should_translate
    for row in ("* University of Somewhere", "* x + y", "* X. Smith", "* John Lee"):
        assert not classify_row(row, "abandon").should_translate


def test_caption_name_is_not_part_of_the_number_and_a_lost_reference_needs_prose_repair():
    from scisvc.protection import protect, restore
    from scisvc.translation.recovery import restore_model_text

    text = "Table 5: </style><style id='2'>FPR values as in Table 2."
    protected, markers = protect(text)
    assert list(markers.values())[0] == "5"
    assert restore(protected, markers) == text
    with pytest.raises(ServiceError) as failure:
        restore_model_text(None, "样本对比。", "See Table [[Table_V1]].", {"[[Table_V1]]": "2"})
    assert failure.value.code == "PROTECTED_CONTENT_MISMATCH"


def test_variable_repair_removes_only_a_glued_unsupported_spelling():
    forms = {"{v3}": "𝑃"}
    for expression in ("{v3} P", "{v3}PLOT", "{v3}P(y)", "{v3}P·X", "{v3} P + X"):
        assert render_inline_values("For {v3} now", expression, forms) == expression
    assert render_inline_values("For {v3} now", "对于 {v3}P，现在", forms) == "对于 {v3}，现在"
    assert render_inline_values("For {v3}P now", "对于 {v3}P，现在", forms) == "对于 {v3}P，现在"


def test_keep_a_section_sign_with_its_label_across_a_style_boundary():
    from scisvc.protection import protect, restore

    source = "See §<style id='2'>5.3</style> and [14, §2.1]."
    masked, markers = protect(source)
    assert "§" not in masked
    assert "[14, §2.1]" in markers.values()
    assert restore(masked, markers) == source


def test_typed_lists_keep_source_punctuation_without_blocking_prose():
    from scisvc.protection import protect, restore

    raw = "The grid [-1, -0.6, 0, 1] covers (A, B, C) and (training, testing)."
    protected, markers = protect(raw)
    assert "training, testing" in protected
    assert {"[-1, -0.6, 0, 1]", "(A, B, C)"} <= set(markers.values())
    assert restore(protected, markers) == raw


def test_displaced_mark_is_not_an_introductory_clause():
    text = "{v1}where the input is recorded"
    rendered = "{v1}，其中输入已记录"
    assert render_inline_values(text, rendered, {"{v1}": "ˆ"}) == "{v1}其中输入已记录"
    assert render_inline_values(text, rendered, {"{v1}": "α"}) == rendered
    assert (
        render_inline_values("{v1}, where the input is recorded", rendered, {"{v1}": "ˆ"})
        == rendered
    )


def test_caption_suffix_stays_after_a_reference_spanning_two_owned_rows():
    from scisvc.translation.routing import RowContext
    from scisvc.translation.source import close_caption_references

    rows = [
        {"id": 2, "input": "Measurements using {v8}"},
        {"id": 7, "input": "{v1}. Details below."},
    ]
    contexts = {
        2: RowContext("figure_caption", formulas={"{v8}": "Suite-30 [12,"}),
        7: RowContext("figure_caption", formulas={"{v1}": "34]"}),
    }

    def run(first, last="{v1}。下文列出详情。"):
        outputs = [{"output": first}, {"output": last}]
        close_caption_references(rows, outputs, contexts)
        return [a["output"] for a in outputs]

    assert run("在 {v8} 上的测量") == ["在 {v8}", "{v1}上的测量。下文列出详情。"]
    original = "在 {v8} 上的测量"
    assert run("在 {v8} 上的 {v3}")[0].endswith("{v3}")
    assert run(original, "独立 {v1}")[0] == original
    contexts[7].formulas = {"{v1}": "[34]"}
    assert run(original)[0] == original


def test_only_an_adjacent_echo_of_the_same_styled_glossary_phrase_is_folded():
    from scisvc.translation.source import fold_style_echo

    terms = [{"src": "context windows", "tgt": "上下文窗口"}]
    original = "<style id='1'>the context window</style> determines"
    translation = "在上下文窗口 <style id='1'>上下文窗口 </style>内"
    assert fold_style_echo(original, translation, terms) == "在<style id='1'>上下文窗口 </style>内"
    assert fold_style_echo(original, translation, []) == translation
    assert fold_style_echo(original + " the context window", translation, terms) == translation
    other = translation.replace("在上下文窗口", "在上下文窗口之外，")
    assert fold_style_echo(original, other, terms) == other


def test_cross_reference_lists_move_as_one_without_losing_the_individual_link_runs():
    from scisvc.protection import protect, restore

    source = (
        "<style id='1'>Results appear in Figure</style><style id='2'>2</style>"
        "<style id='3'>,</style><style id='4'>4</style><style id='5'>, and </style>"
        "<style id='6'>8</style><style id='7'>.</style>"
    )
    protected, values = protect(source, translate_counts=True)
    assert protected == "[[V1]]Results appear in Figure[[V2]].[[V3]]"
    assert restore("[[V1]]结果见图[[V2]]。[[V3]]", values) == (
        "<style id='1'>结果见图</style><style id='2'>2</style>"
        "<style id='3'>、</style><style id='4'>4</style><style id='5'> 和 </style>"
        "<style id='6'>8</style><style id='7'>。</style>"
    )
    # Protection outside the Chinese translation path stays reversible.
    assert restore(*protect(source)) == source


def test_a_reference_series_has_one_owner_and_does_not_bind_measurements():
    from scisvc.protection import protect, restore

    for label, series, expected in (
        ("Tables", "3, 5 and 9", "3、5 和 9"),
        ("Sections", "2.1, 2.4 or 3.2", "2.1、2.4 或 3.2"),
        ("Eqs.", "(2), (4), and (6)", "(2)、(4) 和 (6)"),
    ):
        source = f"Consult {label} {series}."
        protected, values = protect(source, translate_counts=True)
        assert protected == f"Consult {label} [[V1]]."
        assert list(values.values()) == [expected]
    for source in (
        "The scores were 3, 5 and 9.",
        "Figure 2 and 3 experiments were completed.",
        "Figure 3, Table 5 and Theorem 9.",
        "In Table 3, 5 and 9% are outliers.",
        "In Figure 1, 3 and 5 models agree.",
        "<style id='2'>Table 1, 3 and 5 trials</style> had matching results.",
        "In Table <style id='4'>7</style>, 3 and 5 samples were selected.",
        "Tables 1,234 and 3,456 records.",
        'The prompt says "Tables 3, 5 and 9".',
        "https://example.org/Tables3,5 and 9",
    ):
        assert restore(*protect(source, translate_counts=True)) == source


def test_dimensional_notation_keeps_both_the_number_and_letter_in_one_slot():
    from scisvc.protection import protect, restore
    from scisvc.translation.roles import readings

    source = "Compare 2D points with 16D features and 256x256 patches."
    projected, markers = protect(source, translate_counts=True)
    assert list(markers.values()) == ["2D", "16D", "256x256"]
    assert readings(markers, {}) == markers
    assert restore(projected, markers) == source


def test_only_a_single_styled_abbreviation_between_the_same_punctuation_loses_an_echo():
    from scisvc.translation.source import fold_style_echo

    tag = "<style id='13'>"
    original = "The alternatives, " + tag + "e.g</style>., are"
    rendered = "这些选项，例如 " + tag + "例如</style>，包括"
    assert fold_style_echo(original, rendered, []) == "这些选项，" + tag + "例如</style>，包括"
    for s in [
        original.replace("e.g", "text"),
        original.replace("13", "21"),
        original.replace(", ", " "),
    ]:
        assert fold_style_echo(s, rendered, []) == rendered
    for t in [rendered.replace("选项，", "选项"), rendered.replace("例如 ", "举例来说 ")]:
        assert fold_style_echo(original, t, []) == t


def test_reference_ranges_across_colored_slots_keep_all_delimiters_inside_one_value():
    from scisvc.protection import protect, restore

    slots = (
        "{v1}<style id='2'>–</style><style id='4'>18</style>"
        "<style id='6'>, </style><style id='8'>34</style><style id='10'>,</style>{v12}"
    )
    row = f"Compared with {slots} under matched conditions."
    text, values = protect(row, formulas={"{v1}": "[5,12", "{v12}": "42,51]"})
    assert list(values.values()) == [slots]
    assert text == "Compared with [[V1]] under matched conditions."
    assert restore(text, values) == row
    for left, right in (("[5]", "[43]"), ("[a", "b]"), ("[5,12", "missing")):
        _, raw = protect(row, formulas={"{v1}": left, "{v12}": right})
        assert slots not in raw.values()
    text, _ = protect(
        "For {v1}, measure the response in {v2}", formulas={"{v1}": "[1,3", "{v2}": "5]"}
    )
    assert "measure the response" in text


def test_a_reference_number_and_the_equation_introduced_by_its_clause_are_distinct_values():
    from scisvc.protection import protect

    text, tokens = protect("By Theorem 5,{v2} follows.")
    assert list(tokens.values()) == ["5", "{v2}"]
    assert "Theorem [[V1]],[[V2]]" in text
    _, coordinates = protect("Compare (5,{v2}) on both axes.")
    assert any("5,{v2}" in value for value in coordinates.values())


def test_results_stay_with_their_own_model_when_a_styled_comma_has_lost_a_space():
    from scisvc.protection import protect, restore

    raw = "<style id='1'>on Alpha-8B/12B,</style>{v7}<style id='5'>.2 on Beta-9B</style>"
    request, tokens = protect(raw, formulas={"{v7}": "+5"})
    assert any("Alpha-8B/12B" in s and "{v7}" not in s for s in tokens.values())
    assert any("{v7}" in s and ".2" in s for s in tokens.values())
    assert restore(request, tokens) == raw


def test_ordered_list_and_caption_use_label_separators_not_sentence_stops():
    from scisvc.translation.source import _prose_punctuation as fix

    assert fix("Two factors: 1. Age: X. 2. Cost: Y.", "因素：1。年龄：甲。 2。成本：乙。") == (
        "因素：1. 年龄：甲。 2. 成本：乙。"
    )
    assert fix("Figure 31. Example.", "图 31。示例。") == "图 31.示例。"
    assert fix("See Figure 31. Example.", "见图 31。示例。") == "见图 31。示例。"
    assert fix("Two cases: 1. First case. 2. Second case.", "两种情况：1。第一种。2。第二种。") == (
        "两种情况：1. 第一种。2. 第二种。"
    )
    assert fix("Mean: 1. Median: 3.", "均值：1。中位数：3。") == "均值：1。中位数：3。"


def test_a_typeset_field_owns_the_underscore_and_surrounding_letters(monkeypatch):
    from scisvc.protection import restore
    from scisvc.translation.source import render_inline_values

    session = _translator_with_completion(monkeypatch, lambda *_: pytest.fail())
    raw = "The instruction uses {text{v1}in} as an input."
    hints = {"{v1}": "_"}
    request, markers = session._protect_engine_input(raw, formulas=hints)
    assert request == "The instruction uses [[V1]] as an input."
    value = restore("输入为 [[V1]]。", markers)
    assert render_inline_values(raw, value, hints) == "输入为 {text{v1}in}。"
    assert render_inline_values(raw, value, {"{v1}": "+"}) == value


def test_a_reference_noun_cannot_be_echoed_outside_its_unique_styled_locator():
    from scisvc.translation.source import _restore_source_surface

    src = "<style id='1'>As shown in </style><style id='4'>Theorem 3.2</style>"
    text = "<style id='1'>如定理 </style><style id='4'>定理 3.2</style>"
    expected = "<style id='1'>如</style><style id='4'>定理 3.2</style>"
    assert _restore_source_surface(src, text) == expected
    for other in [
        src.replace("3.2", "3.1"),
        src.replace("Theorem", "Lemma"),
        src + src,
        src.replace("As shown", "The main theorem is proved"),
    ]:
        assert _restore_source_surface(other, text) == text
    # A short noun can also be the end of the preceding word.
    short = text.replace("如定理", "示意图").replace("定理", "图")
    assert _restore_source_surface(src.replace("Theorem", "Figure"), short) == short
