import json
import re

import pytest

from scisvc.classification.rows import paragraph_input
from scisvc.errors import ServiceError
from tests.translation.support import _translator_with_completion


@pytest.mark.parametrize("broken", ["", "我们研究不确定性，结果不能证\ufffd明因果效应。"])
def test_incomplete_paragraph_uses_one_targeted_repair(monkeypatch, broken):
    source = "We study uncertainty and the result does not prove a causal effect."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    modes = []

    def completion(messages, *, json_mode=False):
        modes.append(json_mode)
        if json_mode:
            return json.dumps(
                {"translation": "我们研究不确定性，结果不能证明因果效应。"}, ensure_ascii=False
            )
        rows = paragraph_input(messages[-1]["content"])[1]
        return json.dumps([{"id": rows[0]["id"], "output": broken or source}])

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert modes == [False, True]
    assert result == [{"id": 0, "output": "我们研究不确定性，结果不能证明因果效应。"}]


def test_empty_batch_paragraph_is_repaired_from_the_complete_source(monkeypatch):
    source = (
        "We find strong evidence that the method does not establish causality "
        "under sequential updates."
    )
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    repairs = []

    def completion(messages, *, json_mode=False):
        if not json_mode:
            rows = paragraph_input(messages[-1]["content"])[1]
            return json.dumps([{"id": rows[0]["id"], "output": ""}], ensure_ascii=False)
        repair_prompt = messages[0]["content"]
        repairs.append(repair_prompt)
        return json.dumps(
            {"translation": "我们发现有力证据表明，该方法在顺序更新中并不能确立因果关系。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert len(repairs) == 1
    assert "from en to zh-CN" in repairs[0]
    assert "never return an empty translation for readable prose" in repairs[0]
    assert "never return an empty string" in repairs[0]
    assert result == [
        {"id": 0, "output": "我们发现有力证据表明，该方法在顺序更新中并不能确立因果关系。"}
    ]


def test_failed_paragraph_repair_falls_back_to_sentence_decomposition(monkeypatch):
    source = (
        "The method improves accuracy to 86.7% on the benchmark. "
        "It also reduces the error by 4.6 points under the same budget."
    )
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    sentence_calls = []

    def completion(messages, *, json_mode=False):
        if not json_mode:
            rows = paragraph_input(messages[-1]["content"])[1]
            return json.dumps([{"id": rows[0]["id"], "output": ""}], ensure_ascii=False)
        if "only the part in protected_source" not in messages[0]["content"]:
            return json.dumps({"translation": ""}, ensure_ascii=False)
        request = json.loads(messages[-1]["content"])
        sentence_calls.append(request["protected_source"])
        markers = request["expected_markers"]
        if "improves accuracy" in request["protected_source"]:
            return json.dumps(
                {"translation": f"该方法将基准准确率提升至 {markers[0]}。"},
                ensure_ascii=False,
            )
        return json.dumps(
            {"translation": f"在相同预算下，它还将误差降低了 {markers[0]} 个百分点。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert len(sentence_calls) == 2
    assert result == [
        {
            "id": 0,
            "output": (
                "该方法将基准准确率提升至 86.7%。在相同预算下，它还将误差降低了 4.6 个百分点。"
            ),
        }
    ]


def test_caption_decomposition_keeps_style_pair_in_one_piece(monkeypatch):
    # A caption label's style run ends right after the label, so the
    # sentence split separates "<style>Table 4." from "</style>Percent
    # ...". Each piece then fails tag validation whatever the model
    # returns, and decomposition -- the final repair stage -- could
    # never rescue the row (CLIP Table 4 caption). Pieces must be
    # tag-balanced; when merging leaves one sentence, clause halves
    # provide the two units instead.
    source = (
        "<style id='1'>Table 4. </style>Percent accuracy on Race, Gender, "
        "and Age classification of images in FairFace categories, grouped "
        "together as one combined category for the comparison."
    )
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "table_footnote"}]
    )
    piece_calls = []

    def completion(messages, *, json_mode=False):
        if not json_mode:
            rows = paragraph_input(messages[-1]["content"])[1]
            return json.dumps([{"id": rows[0]["id"], "output": ""}], ensure_ascii=False)
        if "only the part in protected_source" not in messages[0]["content"]:
            return json.dumps({"translation": ""}, ensure_ascii=False)
        request = json.loads(messages[-1]["content"])
        piece_calls.append(request["protected_source"])
        markers = request["expected_markers"]
        if "Table" in request["protected_source"]:
            return json.dumps(
                {"translation": (f"{markers[0]}表 {markers[1]}。{markers[2]}种族、性别、")},
                ensure_ascii=False,
            )
        return json.dumps(
            {"translation": "以及年龄分类的准确率百分比，类别合并计算。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert len(piece_calls) == 2
    assert result[0]["output"].startswith("<style id='1'>表 4。 </style>种族、性别、")
    assert "以及年龄分类的准确率百分比" in result[0]["output"]


def test_failed_sentence_piece_retries_once_with_check_feedback(monkeypatch):
    # A dense paragraph once failed a whole paper when one sentence
    # piece repeated the same protected-content mismatch with no
    # feedback reaching the model, discarding every translated piece.
    source = (
        "The method improves accuracy to 86.7% on the benchmark. "
        "It also reduces the error by 4.6 points under the same budget."
    )
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    piece_prompts = []

    def completion(messages, *, json_mode=False):
        if not json_mode:
            rows = paragraph_input(messages[-1]["content"])[1]
            return json.dumps([{"id": rows[0]["id"], "output": ""}], ensure_ascii=False)
        if "only the part in protected_source" not in messages[0]["content"]:
            return json.dumps({"translation": ""}, ensure_ascii=False)
        request = json.loads(messages[-1]["content"])
        piece_prompts.append(messages[0]["content"])
        markers = request["expected_markers"]
        if "improves accuracy" in request["protected_source"]:
            return json.dumps(
                {"translation": f"该方法将基准准确率提升至 {markers[0]}。"},
                ensure_ascii=False,
            )
        if "previous attempt" not in messages[0]["content"]:
            # Invent a value the source never contained.
            return json.dumps(
                {
                    "translation": f"在相同预算下，它还将误差降低了 {markers[0]} 个百分点，"
                    "共 3 个数据集。"
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {"translation": f"在相同预算下，它还将误差降低了 {markers[0]} 个百分点。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert len(piece_prompts) == 3
    assert "added values that are not in the source: 3" in piece_prompts[2]
    assert result == [
        {
            "id": 0,
            "output": (
                "该方法将基准准确率提升至 86.7%。在相同预算下，它还将误差降低了 4.6 个百分点。"
            ),
        }
    ]
    failures = [d for d in translator.repair_diagnostics if d["stage"] == "sentence_piece_failed"]
    assert len(failures) == 1
    assert failures[0]["attempt"] == 0
    assert failures[0]["error_details"]["unexpected_numeric_tokens"] == {"3": 1}


def test_dense_list_paragraph_decomposes_by_clause_not_sentence(monkeypatch):
    # A hyperparameter list has no sentence boundary; sentence-only
    # decomposition left it whole and the repair failed at the same
    # marker density. Clause decomposition must bound markers per piece.
    source = (
        "We use Adam with learning rate 0.0001, batch size 32, warmup steps 10000, "
        "dropout rate 0.1, weight decay 0.01, epochs 3, sequence length 512, "
        "hidden size 768, layers 12, heads 12, vocabulary size 30000, and seed 42 "
        "for training the model on the full corpus."
    )
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    piece_calls = []

    def completion(messages, *, json_mode=False):
        if not json_mode:
            rows = paragraph_input(messages[-1]["content"])[1]
            return json.dumps([{"id": rows[0]["id"], "output": ""}], ensure_ascii=False)
        if "only the part in protected_source" not in messages[0]["content"]:
            return json.dumps({"translation": ""}, ensure_ascii=False)
        request = json.loads(messages[-1]["content"])
        piece_calls.append(request)

        def translate_words(part: str) -> str:
            counter = 0

            def translate_word(_match):
                nonlocal counter
                counter += 1
                return f"参数{chr(0x4E00 + counter)}"

            return re.sub(r"[A-Za-z]+", translate_word, part)

        translated = "".join(
            part if part.startswith("[[V") else translate_words(part)
            for part in re.split(r"(\[\[V[1-9][0-9]*\]\])", request["protected_source"])
        )
        return json.dumps({"translation": translated}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert len(piece_calls) >= 2
    assert all(len(call["expected_markers"]) <= 8 for call in piece_calls)
    assert all(call["paragraph_context"] for call in piece_calls)
    for value in ("0.0001", "10000", "30000", "512", "768"):
        assert value in result[0]["output"]


def test_glued_marker_spacing_is_restored_from_source_layout(monkeypatch):
    # The model dropped the space after the protected identifier,
    # producing "L2of0.01" after restoration. Source separation is
    # layout, restored deterministically instead of failing the row.
    source = "We apply L2 weight decay of 0.01 during training."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )

    def completion(messages, *, json_mode=False):
        assert not json_mode
        rows = paragraph_input(messages[-1]["content"])[1]
        markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", rows[0]["input"])
        return json.dumps(
            [
                {
                    "id": rows[0]["id"],
                    "output": f"训练期间应用{markers[0]}of{markers[1]}的权重衰减。",
                }
            ],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert result == [{"id": 0, "output": "训练期间应用 L2 of 0.01 的权重衰减。"}]
    assert translator.repair_diagnostics == []


def test_paragraph_repair_missing_marker_uses_marker_repair(monkeypatch):
    source = "Accuracy reaches 86.7% and the error falls to 4.6 points."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )

    def completion(messages, *, json_mode=False):
        if not json_mode:
            rows = paragraph_input(messages[-1]["content"])[1]
            return json.dumps([{"id": rows[0]["id"], "output": ""}], ensure_ascii=False)
        if "Repair protected markers only" in messages[0]["content"]:
            request = json.loads(messages[-1]["content"])
            first, second = request["expected_markers"]
            return json.dumps(
                {"output": f"准确率达到 {first}，误差降至 {second} 个百分点。"},
                ensure_ascii=False,
            )
        request = json.loads(messages[-1]["content"])
        first = request["expected_markers"][0]
        return json.dumps(
            {"translation": f"准确率达到 {first}，误差降至个百分点。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert result == [{"id": 0, "output": "准确率达到 86.7%，误差降至 4.6 个百分点。"}]
    assert translator.repair_diagnostics == []


def test_single_sentence_repair_failure_still_fails_closed(monkeypatch):
    source = "We find strong evidence that the method does not establish causality."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    sentence_calls = []

    def completion(messages, *, json_mode=False):
        if not json_mode:
            rows = paragraph_input(messages[-1]["content"])[1]
            return json.dumps([{"id": rows[0]["id"], "output": ""}], ensure_ascii=False)
        if "only the part in protected_source" in messages[0]["content"]:
            sentence_calls.append(messages)
        return json.dumps({"translation": ""}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        with pytest.raises(ServiceError) as raised:
            translator.do_llm_translate(prompt, {"request_json_mode": True})
    finally:
        translator.gateway.close()
    assert raised.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert sentence_calls == []
