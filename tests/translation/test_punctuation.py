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
