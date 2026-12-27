import json
import re

from scisvc.classification.rows import paragraph_input
from scisvc.translation.prompts import _complete_terminal_math_quantifier
from scisvc.translation.routing import RowContext
from tests.translation.support import _translator_with_completion


def test_math_fragment_completes_a_split_terminal_universal_quantifier(monkeypatch):
    source = "{v1} for every"

    def completion(messages, *, json_mode=False):
        assert json_mode is False
        marker = re.search(r"\[\[V[1-9][0-9]*\]\]", messages[-1]["content"])
        assert marker
        return f"{marker.group()} 对"

    translator = _translator_with_completion(monkeypatch, completion)
    translator._batch_rows[source] = RowContext("fallback_line")
    try:
        translated = translator.do_translate(source)
    finally:
        translator.gateway.close()

    assert translated == "{v1} 对于每个"


def test_batched_formula_placeholders_keep_short_fallback_prose_translatable(monkeypatch):
    source = "{v1}<style id='2'>,</style>{v4}. If {v5}({v6}), n"
    prompt = (
        "Role block.\n\n## Structure Rules\nKeep row order.\n## Here is the input:\n\n"
        + json.dumps([{"id": 7, "input": source, "layout_label": "fallback_line"}])
    )

    def completion(messages, *, json_mode=False):
        assert json_mode is False
        rows = paragraph_input(messages[-1]["content"])[1]
        assert len(rows) == 1
        protected = rows[0]["input"]
        assert re.search(r"\[\[V[1-9][0-9]*\]\]", protected)
        translated = protected.replace("If ", "如果 ")
        return json.dumps([{"id": 7, "output": translated}], ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = translator.do_llm_translate(prompt, {"request_json_mode": True})
    finally:
        translator.gateway.close()

    assert json.loads(result) == [
        {"id": 7, "output": "{v1}<style id='2'>, </style>{v4}. 如果 {v5}({v6}), n"}
    ]


def test_quantifier_with_its_object_in_the_row_is_not_completed_again():
    # Adam theorem rows reach the callback as "{v1}for all {v2}"
    # (G-infinity, then theta in R^d): the object is in this row and
    # the model already translated the quantifier. Judging "terminal"
    # after stripping placeholders appended a second 对所有 after the
    # object in every such row.
    assert (
        _complete_terminal_math_quantifier("{v1}for all {v2}", "{v1}对于所有 {v2}")
        == "{v1}对于所有 {v2}"
    )
    assert (
        _complete_terminal_math_quantifier(
            "{v1}for all {v2} and distance between any {v3} is bounded",
            "{v1}对于所有 {v2}，任意 {v3} 之间的距离有界",
        )
        == "{v1}对于所有 {v2}，任意 {v3} 之间的距离有界"
    )
    # A quantifier genuinely split from its object still completes.
    assert _complete_terminal_math_quantifier("{v1}for all", "{v1} 对") == "{v1} 对所有"
    assert _complete_terminal_math_quantifier("{v1} for every", "{v1}") == "{v1} 对于每个"


def test_non_formula_fragment_does_not_infer_a_terminal_quantifier(monkeypatch):
    source = "We have evidence for every"

    def completion(_messages, *, json_mode=False):
        assert json_mode is False
        return "我们有证据"

    translator = _translator_with_completion(monkeypatch, completion)
    translator._batch_rows[source] = RowContext("fallback_line")
    try:
        translated = translator.do_translate(source)
    finally:
        translator.gateway.close()

    assert translated == "我们有证据"


def test_formula_markers_in_theorem_prose_trigger_repair_after_echo(monkeypatch):
    source = (
        "Therefore, <style id='1'>H</style>{v3}<style id='4'>H</style>{v6}with probability one."
    )
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    calls = []

    def completion(messages, *, json_mode=False):
        if json_mode:
            request = json.loads(messages[-1]["content"])
            translated = (
                request["protected_source"]
                .replace("Therefore,", "因此，")
                .replace("with probability one.", "以概率一成立。")
            )
            return json.dumps({"translation": translated}, ensure_ascii=False)
        row = paragraph_input(messages[-1]["content"])[1][0]
        calls.append(row["input"])
        return json.dumps([{"id": row["id"], "output": row["input"]}], ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translated = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()

    assert len(calls) == 1
    assert "因此" in translated[0]["output"]
    assert "以概率一成立" in translated[0]["output"]
    assert "with probability one" not in translated[0]["output"]


def test_functions_keep_arguments_punctuation_and_style_inside_one_slot():
    from scisvc.protection import protect, restore

    call = "{v1}({v2}<style id='3'>,</style>{v5})"
    equation = f"{call} {{v6}}({{v7}}, {{v8}})"
    text = f"By the inequality, {equation}. Thus, {{v9}} (the initial value) remains."
    protected, markers = protect(text)
    assert (
        protected == "By the inequality, [[V1]] [[V2]]. Thus, [[V3]] (the initial value) remains."
    )
    assert markers["[[V1]]"] == call
    assert restore(protected, markers) == text
