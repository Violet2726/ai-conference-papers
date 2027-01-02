import json

import pytest

from scisvc.errors import ServiceError
from tests.translation.support import (
    _batch_context,
    _batch_prompt,
    _batch_texts,
    _translator_with_completion,
)


def test_duplicate_and_repeated_rows_cost_one_model_row(monkeypatch):
    # A 16-page paper repeats table cells and short rows dozens of
    # times; identical (source, label) rows are sent once per batch
    # and served from the validated-row cache in later batches.
    rows = [
        {"id": 0, "input": "We study Bayesian models.", "layout_label": "plain text"},
        {"id": 1, "input": "We study Bayesian models.", "layout_label": "plain text"},
        {"id": 2, "input": "The method improves accuracy.", "layout_label": "plain text"},
    ]
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        rows
    )
    sent = []

    def completion(messages, *, json_mode=False):
        sent_rows = _batch_texts(messages[-1]["content"])
        sent.append(list(sent_rows))
        # Object keys bind results even when the response order differs.
        return json.dumps({2: "该方法提高了准确率。", 0: "我们研究贝叶斯模型。"})

    translator = _translator_with_completion(monkeypatch, completion)
    translated = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    again = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    assert [row["output"] for row in translated] == [
        "我们研究贝叶斯模型。",
        "我们研究贝叶斯模型。",
        "该方法提高了准确率。",
    ]
    assert again == translated
    assert sent == [[0, 2]]


def test_running_header_costs_one_translation_across_layout_labels(monkeypatch):
    # The detector labels the same running header "abandon" on one
    # page and "table_caption" on another (CLIP stub runs paid for
    # its translation twice). Label is detector output, not content
    # identity: within a batch the rows deduplicate by source, and
    # across batches the validated translation is reused after
    # passing the new label's gate.
    header = "Learning Transferable Visual Models From Natural Language Supervision"
    translated_header = "从自然语言监督中学习可迁移的视觉模型"
    sent = []

    def completion(messages, *, json_mode=False):
        sent_rows = _batch_texts(messages[-1]["content"])
        sent.append(list(sent_rows))
        return json.dumps(
            {row_id: translated_header for row_id in sent_rows},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    batch = json.loads(
        translator.do_llm_translate(
            _batch_prompt(
                [
                    {"id": 0, "input": header, "layout_label": "abandon"},
                    {"id": 1, "input": header, "layout_label": "table_caption"},
                ]
            ),
            {"request_json_mode": True},
        )
    )
    later = json.loads(
        translator.do_llm_translate(
            _batch_prompt([{"id": 0, "input": header, "layout_label": "table_caption"}]),
            {"request_json_mode": True},
        )
    )
    assert [row["output"] for row in batch] == [translated_header, translated_header]
    assert later[0]["output"] == translated_header
    assert sent == [[0]]


def test_retained_optional_row_does_not_satisfy_required_label(monkeypatch):
    # The same header under "abandon" is an optional row: when the
    # model echoes it, the source is retained and cached. Arriving
    # later as "table_caption", where translation is required, the
    # retained English must not pass as a cache hit -- the row is
    # sent again and actually translated.
    header = "Learning Transferable Visual Models From Natural Language Supervision"
    translated_header = "从自然语言监督中学习可迁移的视觉模型"
    sent = []

    def completion(messages, *, json_mode=False):
        sent_rows = _batch_texts(messages[-1]["content"])
        sent.append(
            [ref["layout_label"] for ref in _batch_context(messages[-1]["content"]).values()]
        )
        output = header if len(sent) == 1 else translated_header
        return json.dumps(
            {row_id: output for row_id in sent_rows},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    first = json.loads(
        translator.do_llm_translate(
            _batch_prompt([{"id": 0, "input": header, "layout_label": "abandon"}]),
            {"request_json_mode": True},
        )
    )
    second = json.loads(
        translator.do_llm_translate(
            _batch_prompt([{"id": 0, "input": header, "layout_label": "table_caption"}]),
            {"request_json_mode": True},
        )
    )
    assert first[0]["output"] == header
    assert second[0]["output"] == translated_header
    assert sent == [["abandon"], ["table_caption"]]


def test_one_failing_row_does_not_discard_the_batch(monkeypatch):
    # When one row fails validation and repair, BabelDOC retries the
    # whole batch row by row. Rows that already validated must be
    # cached before the error propagates, so the fallback retry only
    # pays for the row that actually failed.
    good = "We study Bayesian models."
    bad = "The method improves accuracy substantially."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [
            {"id": 0, "input": good, "layout_label": "plain text"},
            {"id": 1, "input": bad, "layout_label": "plain text"},
        ]
    )
    calls = []

    def completion(messages, *, json_mode=False):
        calls.append(messages[-1]["content"])
        if json_mode:
            return json.dumps({"translation": bad}, ensure_ascii=False)
        if "Here is the input" in messages[-1]["content"]:
            return json.dumps(
                {0: "我们研究贝叶斯模型。", 1: bad},
                ensure_ascii=False,
            )
        return "该方法显著提高了准确率。"

    translator = _translator_with_completion(monkeypatch, completion)
    with pytest.raises(ServiceError):
        translator.do_llm_translate(prompt, {"request_json_mode": True})
    calls_after_batch = len(calls)
    assert translator.do_translate(good) == "我们研究贝叶斯模型。"
    assert len(calls) == calls_after_batch
    assert translator.do_translate(bad) == "该方法显著提高了准确率。"
    assert len(calls) == calls_after_batch + 1


def test_repeated_page_title_cannot_change_the_next_batch_digest(monkeypatch):
    title = "Adaptive Feature Selection in Continual Learning"
    body = "We study Bayesian models."
    calls = []

    def complete(messages, **kw):
        calls.append(kw["request_kind"])
        if calls[-1] == "paragraph_fallback":
            return "持续学习中的自适应特征选择"
        assert _batch_texts(messages[-1]["content"]) == {1: body}
        return json.dumps({"1": "我们研究贝叶斯模型。"})

    t = _translator_with_completion(monkeypatch, complete)
    t.repeated_titles = {title.lower()}
    rows = [
        dict(id=0, input=title, layout_label="title"),
        dict(id=1, input=body, layout_label="plain text"),
    ]
    for _ in range(2):
        outputs = json.loads(t.do_llm_translate(_batch_prompt(rows), {"request_json_mode": True}))
        assert outputs[0]["output"] == "持续学习中的自适应特征选择"
    assert calls == ["paragraph_fallback", "paragraph_batch"]


def test_partial_cache_cannot_change_a_siblings_persisted_request(monkeypatch):
    def translate(cached):
        requests = []

        def answer(messages, **kwargs):
            requests.append(messages)
            return json.dumps({"3": "训练设置", "8": "我们报告 [[V1]] 次试验的结果。"})

        session = _translator_with_completion(monkeypatch, answer)
        if cached:
            session.translations.remember("Training setup", "fallback_line", "训练设置")
        rows = [
            dict(id=3, input="Training setup", layout_label="fallback_line"),
            dict(id=8, input="We report results over 32 trials.", layout_label="plain text"),
        ]
        session.do_llm_translate(_batch_prompt(rows), {"request_json_mode": True})
        assert len(requests) == 1
        return requests[0]

    assert translate(False) == translate(True)


def test_same_local_slot_numbers_with_different_math_are_distinct_rows(monkeypatch):
    from scisvc.translation.routing import plan_batch

    def row(i, reading):
        return dict(
            id=i,
            input="The bound holds for {v1}.",
            layout_label="plain text",
            formula_placeholders_hint=str({"{v1}": reading}),
        )

    session = _translator_with_completion(monkeypatch, lambda *_: pytest.fail())
    rows = [row(0, "p < 1"), row(1, "p ≥ 1"), row(2, "p < 1")]
    plan = plan_batch(session, rows)
    assert plan.duplicate_of == {2: 0}
    assert [item["id"] for item in plan.model_rows] == [0, 1]
    cache = session.translations
    cache.remember(rows[0]["input"], "plain text", "当{v1}时该界成立。", plan.contexts[0].formulas)
    assert cache.lookup(rows[1]["input"], "plain text", plan.contexts[1].formulas) is None
    assert cache.lookup(rows[2]["input"], "plain text", plan.contexts[2].formulas)
    cache.remember_continuation(rows[:2], {0: "当{v1}时成立，", 1: "当{v1}时也成立。"})
    assert cache.continuation(rows[:2])
    assert cache.continuation(rows[1:]) is None


def test_an_optional_wording_must_not_replace_a_validated_short_translation(monkeypatch):
    rows = [
        {"id": 0, "input": "as desired.", "layout_label": "plain text"},
        {
            "id": 1,
            "input": "This paragraph contains a complete argument.",
            "layout_label": "plain text",
        },
    ]

    def answer(messages, **kw):
        return json.dumps({0: "如所需。", 1: "这段话包含一项完整论证。"})

    t = _translator_with_completion(monkeypatch, answer)
    out = json.loads(t.do_llm_translate(_batch_prompt(rows), {"request_json_mode": True}))
    assert out[0]["output"] == "如所需。"
    assert t.do_translate(rows[0]["input"]) == "如所需。"


@pytest.mark.parametrize("labels", [("title", "table_cell"), ("table_cell", "title")])
def test_failed_batches_keep_the_stricter_role_for_an_untagged_callback(monkeypatch, labels):
    # A heading can also occur in a diagram. Individual callbacks omit the
    # row ID, so a late optional cell must not license an untranslated title.
    source = "Feature Map"
    calls = []

    def complete(messages, **options):
        if options["request_kind"] == "paragraph_batch":
            return "invalid"
        calls.append(options["request_kind"])
        return "特征图"

    translator = _translator_with_completion(monkeypatch, complete)
    for label in labels:
        row = {"id": 4, "input": source, "layout_label": label}
        with pytest.raises(ServiceError) as exc:
            translator.do_llm_translate(_batch_prompt([row]), {"request_json_mode": True})
        assert exc.value.code == "MODEL_OUTPUT_INVALID"
    assert translator.do_translate(source) == "特征图"
    assert translator.do_translate(source) == "特征图"
    assert calls == ["paragraph_fallback"]


def test_failed_heading_can_use_an_exact_checked_term_only(monkeypatch):
    from scisvc.translation.routing import RowContext

    def complete(messages, **options):
        assert options["request_kind"] == "paragraph_fallback"
        return "特征映射"

    translator = _translator_with_completion(monkeypatch, complete)
    heading = RowContext("title")
    source = "Feature Map"
    term = {"src": source, "tgt": "特征图"}
    translator.terminology._terms = [term]
    assert translator._single_row(source, context=heading) == "特征图"
    assert translator.terminology.heading("Feature Map Analysis") is None
    assert translator.terminology.heading("Feature map") is None
    for invalid in (
        [term, dict(term, tgt="不同的结果")],
        [dict(term, tgt=source)],
        [dict(term, tgt="特征图 2024")],
        [dict(term, tgt="特征图 [[V3]]")],
    ):
        fresh = _translator_with_completion(monkeypatch, complete)
        fresh.terminology._terms = invalid
        assert fresh._single_row(source, context=heading) == "特征映射"


def test_unidentified_fallback_cannot_inherit_another_rows_values_or_neighbour():
    from itertools import permutations

    from scisvc.translation.routing import RowContext

    source = "Feature Map {v2}"
    rows = (
        RowContext("title", frozenset({2}), "First", formulas={"{v2}": "p"}),
        RowContext("table_cell", frozenset({3}), "Second", formulas={"{v2}": "q"}),
        RowContext("plain text", frozenset({5}), "First", formulas={"{v2}": "p"}),
    )
    for a, b, c in permutations(rows):
        combined = a.combined(source, b).combined(source, c)
        assert combined == RowContext("title", frozenset({2, 3, 5}))
    assert rows[0].formulas == {"{v2}": "p"}
    assert rows[0].preceding == "First"
