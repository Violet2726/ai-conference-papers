import json
import re

import pytest

from scisvc.classification.rows import fixed_label
from scisvc.errors import ServiceError
from scisvc.protection import protect
from scisvc.translation.paragraphs import validate_candidate
from scisvc.translation.routing import RowContext
from tests.translation.support import _batch_prompt, _batch_texts, _translator_with_completion


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("{v1} for every", "{v1} 对于每个"),
        ("{v1}for all", "{v1} 对所有"),
        ("{v26} for each", "{v26} 对于每个"),
        ("<style id='1'>{v2}</style> for any", "<style id='1'>{v2}</style> 对于任意"),
    ],
)
def test_split_formula_quantifier_is_exact_in_both_callbacks(monkeypatch, source, target):
    translator = _translator_with_completion(
        monkeypatch, lambda *_a, **_kw: pytest.fail("dispatch")
    )
    translator._batch_rows[source] = RowContext("fallback_line")
    assert translator.do_translate(source) == target
    prompt = _batch_prompt([{"id": 7, "input": source, "layout_label": "fallback_line"}])
    batch = translator.do_llm_translate(prompt, {"request_json_mode": True})
    assert json.loads(batch) == [{"id": 7, "output": target}]


def test_batched_formula_placeholders_keep_short_fallback_prose_translatable(monkeypatch):
    source = "{v1}<style id='2'>,</style>{v4}. If {v5}({v6}), n"
    prompt = (
        "Role block.\n\n## Structure Rules\nKeep row order.\n## Here is the input:\n\n"
        + json.dumps([{"id": 7, "input": source, "layout_label": "fallback_line"}])
    )

    def completion(messages, *, json_mode=False):
        assert json_mode is False
        rows = _batch_texts(messages[-1]["content"])
        assert len(rows) == 1
        protected = rows[7]
        assert re.search(r"\[\[V[1-9][0-9]*\]\]", protected)
        translated = protected.replace("If ", "如果 ")
        return json.dumps({7: translated}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    result = translator.do_llm_translate(prompt, {"request_json_mode": True})

    assert json.loads(result) == [
        {"id": 7, "output": "{v1}<style id='2'>, </style>{v4}. 如果 {v5}({v6}), n"}
    ]


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("{v1}for all {v2}", "{v1}对于所有 {v2}"),
        (
            "{v1}for all {v2} and distance between any {v3} is bounded",
            "{v1}对于所有 {v2}，任意 {v3} 之间的距离有界",
        ),
        ("We report Recall for {v1} for all", "我们报告所有情形下 {v1} 的 Recall"),
        ("The A/B study is open for all", "所有人均可参与 A/B 研究"),
    ],
)
def test_prose_is_not_rewritten_as_a_split_quantifier(monkeypatch, source, translation):
    assert fixed_label(source) is None
    marked, slots = protect(source)
    draft = translation
    for key, raw in slots.items():
        draft = draft.replace(raw, key, 1)
    translator = _translator_with_completion(
        monkeypatch, lambda *_a, **_kw: pytest.fail("dispatch")
    )
    assert validate_candidate(translator, source, marked, draft, slots) == translation


def test_non_formula_fragment_does_not_infer_a_terminal_quantifier(monkeypatch):
    source = "We have evidence for every"

    def completion(_messages, *, json_mode=False):
        assert json_mode is False
        return "我们有证据"

    translator = _translator_with_completion(monkeypatch, completion)
    translator._batch_rows[source] = RowContext("fallback_line")
    translated = translator.do_translate(source)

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
        rows = _batch_texts(messages[-1]["content"])
        calls.append(rows[0])
        return json.dumps(rows, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    translated = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))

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


def test_function_names_and_styled_symbolic_arguments_keep_their_spelling():
    from scisvc.protection import protect, restore

    for call in (
        "<style id='1'>Map</style>({v2}<style id='3'>,</style>{v4})",
        "Cost<style id='1'>(</style>{v2}<style id='3'>)</style>",
        "Project(·, ·)",
    ):
        source = f"Apply {call} to the signal."
        masked, tokens = protect(source, formulas={"{v2}": "·", "{v4}": "θ"})
        assert masked == "Apply [[V1]] to the signal."
        assert restore(masked, tokens) == source
    assert protect("as shown({v2}).", formulas={"{v2}": "2024"})[0] == "as shown([[V1]])."


def test_compact_symbols_keep_their_own_integer_even_when_prose_reorders():
    from scisvc.protection import protect, restore
    from scisvc.quality.fields import validate_text_integrity
    from scisvc.translation.roles import readings

    source = "We compare SE(3) with SO(2) and O(1)."
    masked, tokens = protect(source, translate_counts=True)
    assert masked == "We compare [[V1]] with [[V2]] and [[V3]]."
    assert readings(tokens, {}) == tokens
    assert restore(masked, tokens) == source
    validate_text_integrity(source, "我们将 O(1) 和 SO(2) 与 SE(3) 比较。")
    for changed in ("SE(2) 与 SO(3)", "SE(3) 与 SE(2)", "SO(3) 与 SE(2)"):
        with pytest.raises(ServiceError, match="identifier"):
            validate_text_integrity(source, f"我们比较 {changed} 与 O(1)。")

    styled = "SL(<style id='2'>4</style>)"
    text = f"Apply {styled}-equivariant maps."
    masked, tokens = protect(text)
    assert masked == "Apply [[V1]]-equivariant maps."
    assert restore(masked, tokens) == text
    assert readings(tokens, {}) == {"[[V1]]": "SL(4)"}
    # Neither the start of a list nor a year or a suffix of a word.
    for prose in ("ABC (1) tests (2) compares", "ABC(2020)", "shown(2)", "mixedABC(2)"):
        assert not any("(" in v and v.endswith(")") for v in protect(prose)[1].values())


def test_clause_final_number_moves_with_the_name_even_across_a_link():
    from scisvc.protection import protect, restore
    from scisvc.quality.fields import validate_text_integrity
    from scisvc.translation.roles import readings

    linked = "QP (<style id='4'>12</style>)"
    source = f"We use the group {{v1}}-penalty in {linked}. Compare LP (3), which is simpler."
    masked, slots = protect(source)
    assert masked == "We use the group [[V1]]-penalty in [[V2]]. Compare [[V3]], which is simpler."
    assert readings(slots, {}) == {"[[V2]]": "QP (12)", "[[V3]]": "LP (3)"}
    assert restore(masked, slots) == source
    target = f"我们在 {linked} 中使用组 {{v1}} 惩罚。比较更简单的 LP (3)。"
    validate_text_integrity(source, target)
    validate_text_integrity(source, target.replace("LP (3)", "LP（3）"))
    validate_text_integrity(source, target.replace("LP (3)", "LP(3)"))
    for invalid in (
        target.replace("QP", "TMP").replace("LP", "QP").replace("TMP", "LP"),
        target.replace(
            f"{linked} 中使用组 {{v1}} 惩罚", "QP 中使用组 {v1} 惩罚 (<style id='4'>12</style>)"
        ),
    ):
        with pytest.raises(ServiceError, match="identifier"):
            validate_text_integrity(source, invalid)
    for text in ["SQL (1) reads (2) updates", "R (5).", "See DB (1), (2).", "BetaDB (3)."]:
        assert not any("(" in token and token.endswith(")") for token in protect(text)[1].values())


def test_symbolic_label_is_not_retranslated_without_its_glyphs(monkeypatch):
    from scisvc.classification.decision import classify_row

    def unexpected(*args, **kwargs):
        raise AssertionError("a protected symbol needs no translation")

    text = "Scale<style id='1'>(</style>{v3}<style id='4'>)</style>"
    row = dict(
        id=0, input=text, layout_label="fallback_line", formula_placeholders_hint="{'{v3}': '·'}"
    )
    translator = _translator_with_completion(monkeypatch, unexpected)
    prompt = "## Here is the input:\n" + json.dumps([row])
    result = translator.do_llm_translate(prompt, {"request_json_mode": True})
    assert json.loads(result) == [{"id": 0, "output": text}]
    assert translator.do_translate(text) == text
    assert classify_row("Scale(·)", "fallback_line").preserve
    assert classify_row(
        "Scale the result by the estimated factor.", "fallback_line"
    ).should_translate
