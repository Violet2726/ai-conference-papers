import json

import pytest

from scisvc.errors import ServiceError
from scisvc.translation.source import render_punctuation
from tests.translation.support import _batch_prompt, _batch_texts, _translator_with_completion


def test_glyph_readings_own_commas_across_style_boundaries():
    translated = "参见 {v1}<style id='2'>，以及结果</style>{v3}、各组 {v4}。"
    assert (
        render_punctuation(translated, {"{v1}": "[29, 31],", "{v3}": "β,", "{v4}": "[4],"})
        == "参见 {v1}<style id='2'>以及结果</style>{v3}各组 {v4}"
    )
    assert (
        render_punctuation(translated, {"{v1}": "[29, 31]", "{v3}": "β", "{v4}": "[4]"})
        == translated
    )
    assert render_punctuation(translated, None) == translated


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
