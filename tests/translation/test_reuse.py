import json

import pytest

from scisvc.classification.rows import paragraph_input
from scisvc.errors import ServiceError
from tests.translation.support import _batch_prompt, _translator_with_completion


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
        sent_rows = paragraph_input(messages[-1]["content"])[1]
        sent.append([row["id"] for row in sent_rows])
        outputs = {0: "我们研究贝叶斯模型。", 2: "该方法提高了准确率。"}
        return json.dumps(
            [{"id": row["id"], "output": outputs[row["id"]]} for row in sent_rows],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translated = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
        again = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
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
        sent_rows = paragraph_input(messages[-1]["content"])[1]
        sent.append([row["id"] for row in sent_rows])
        return json.dumps(
            [{"id": row["id"], "output": translated_header} for row in sent_rows],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    translator.terminology._terms = []
    try:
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
    finally:
        translator.gateway.close()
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
        sent_rows = paragraph_input(messages[-1]["content"])[1]
        sent.append([row["layout_label"] for row in sent_rows])
        output = header if len(sent) == 1 else translated_header
        return json.dumps(
            [{"id": row["id"], "output": output} for row in sent_rows],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    translator.terminology._terms = []
    try:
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
    finally:
        translator.gateway.close()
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
                [
                    {"id": 0, "output": "我们研究贝叶斯模型。"},
                    {"id": 1, "output": bad},
                ],
                ensure_ascii=False,
            )
        return "该方法显著提高了准确率。"

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        with pytest.raises(ServiceError):
            translator.do_llm_translate(prompt, {"request_json_mode": True})
        calls_after_batch = len(calls)
        assert translator.do_translate(good) == "我们研究贝叶斯模型。"
        assert len(calls) == calls_after_batch
        assert translator.do_translate(bad) == "该方法显著提高了准确率。"
        assert len(calls) == calls_after_batch + 1
    finally:
        translator.gateway.close()
