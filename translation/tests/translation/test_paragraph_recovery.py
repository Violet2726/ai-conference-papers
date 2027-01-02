import json
import re

import pytest

from scisvc.errors import ServiceError
from scisvc.translation.prompts import ACADEMIC_TRANSLATION_PROMPT
from tests.translation.support import _batch_prompt, _batch_texts, _translator_with_completion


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
        return json.dumps({0: broken or source})

    translator = _translator_with_completion(monkeypatch, completion)
    result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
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
            return json.dumps({0: ""}, ensure_ascii=False)
        repair_prompt = messages[0]["content"]
        repairs.append(repair_prompt)
        return json.dumps(
            {"translation": "我们发现有力证据表明，该方法在顺序更新中并不能确立因果关系。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    assert len(repairs) == 1
    assert "from en to zh-CN" in repairs[0]
    assert ACADEMIC_TRANSLATION_PROMPT in repairs[0] and source not in repairs[0]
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
            return json.dumps({0: ""}, ensure_ascii=False)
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
    result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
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
            return json.dumps({0: ""}, ensure_ascii=False)
        if "only the part in protected_source" not in messages[0]["content"]:
            return json.dumps({"translation": ""}, ensure_ascii=False)
        request = json.loads(messages[-1]["content"])
        piece_calls.append(request["protected_source"])
        assert not request["expected_markers"]
        assert "Table" not in request["protected_source"]
        if "Percent accuracy" in request["protected_source"]:
            return json.dumps({"translation": "种族、性别、"}, ensure_ascii=False)
        return json.dumps(
            {"translation": "以及年龄分类的准确率百分比，类别合并计算。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    assert len(piece_calls) == 2
    assert (
        result[0]["output"]
        == "<style id='1'>表 4. </style>种族、性别、以及年龄分类的准确率百分比，类别合并计算。"
    )


def test_partial_repair_keeps_only_confirmed_sentences_with_identical_context(monkeypatch):
    from scisvc.translation.sentence_repair import translate_by_sentence

    source = "We collect the samples. We evaluate the model."
    requests = []

    def complete(messages, **opts):
        assert opts["request_kind"] == "paragraph_sentence_repair"
        part = json.loads(messages[-1]["content"])["protected_source"]
        requests.append(part)
        if part.startswith("We collect"):
            return json.dumps({"translation": "我们收集样本。"})
        if len(requests) == 2:
            return json.dumps({"translation": part})
        if len(requests) == 3:
            # An unreadable structure gives no second content verdict.
            return json.dumps({"other": "没有返回要求的字段。"})
        return json.dumps({"translation": "我们评估模型。"})

    session = _translator_with_completion(monkeypatch, complete)
    assert translate_by_sentence(session, source, source, {}) is None
    assert len(requests) == 3 and not session.translations.pairs()
    assert translate_by_sentence(session, source, source, {}).text == "我们收集样本。我们评估模型。"
    assert len(requests) == 4 and requests[-1] == "We evaluate the model."
    changed = source.replace("the model", "the model again")
    translate_by_sentence(session, changed, changed, {})
    assert requests[4] == "We collect the samples."
    fresh = _translator_with_completion(monkeypatch, complete)
    translate_by_sentence(fresh, source, source, {})
    assert requests.count("We collect the samples.") == 3


@pytest.mark.parametrize(
    ("draft", "retrieved"),
    [
        ("基准准确率为 [[V1]]。用 [[V2]] 轮训练后，误差下降。", [2]),
        ("准确率为 [[V1]]，覆盖 95 个领域。用 [[V2]] 轮训练后，误差下降。", [1, 2]),
        ("准确率为 [[V1]]。用 [[V2]] 轮训练。误差下降。", [1, 2]),
        ("基准准确率为 [[V1]]。用 [[V2]] 轮训练。误差下降", [1, 2]),
        ("准确率为 [[V1]]。误差下降。", [1, 2]),
        ("准确率为 [[V1]]。用 [[V1]] 轮训练后，误差下降。", [1, 2]),
        ("准确率为 [[V2]]。用 [[V1]] 轮训练后，误差下降。", [1, 2]),
    ],
)
def test_recovery_checks_anchored_sentences_before_reusing_them(monkeypatch, draft, retrieved):
    from scisvc.translation.paragraphs import validate_candidate

    source = "Baseline accuracy is 87%. After 4 training rounds, the error drops by 2%."
    protected = (
        "Baseline accuracy is [[V1]]. After [[V2]] training rounds, the error drops by [[V3]]."
    )
    markers = {"[[V1]]": "87%", "[[V2]]": "4", "[[V3]]": "2%"}
    calls = []

    def complete(messages, **options):
        request = json.loads(messages[-1]["content"])
        if options["request_kind"] == "paragraph_repair":
            calls.append("whole")
            return json.dumps({"translation": "无法恢复完整的段落。"})
        assert options["request_kind"] == "paragraph_sentence_repair"
        if request["expected_markers"] == ["[[V1]]"]:
            calls.append(1)
            return json.dumps({"translation": "基线准确率为 [[V1]]。"})
        assert request["expected_markers"] == ["[[V2]]", "[[V3]]"]
        calls.append(2)
        return json.dumps({"translation": "经过 [[V2]] 轮训练，误差下降 [[V3]]。"})

    session = _translator_with_completion(monkeypatch, complete)
    actual = validate_candidate(session, source, protected, draft, markers)
    assert calls == ["whole", *retrieved]
    term = "基线" if 1 in retrieved else "基准"
    assert actual == f"{term}准确率为 87%。经过 4 轮训练，误差下降 2%。"
    if 1 not in retrieved:
        # The next batch has no draft. A local sentence must not displace
        # a proper repair even under identical source and glossary keys.
        calls.clear()
        fresh = validate_candidate(session, source, protected, "", markers)
        assert calls == ["whole", 1]
        assert fresh.startswith("基线准确率为 87%。")


def test_draft_matching_needs_content_anchors_and_whole_sentence_boundaries():
    from scisvc.translation.pieces import intact_sentences

    pieces = ["[[V1]]This method works[[V2]].", "Accuracy on [[V3]] reaches [[V4]]."]
    frames = [("", piece, "") for piece in pieces]
    markers = {
        "[[V1]]": "<style id='1'>",
        "[[V2]]": "</style>",
        "[[V3]]": "A1",
        "[[V4]]": "80%",
    }
    draft = "[[V1]]这种方法有效[[V2]]。在 [[V3]] 上表现很好。"
    assert not intact_sentences(frames, " ".join(pieces), markers, draft)
    markers["[[V1]]"] = "B2"
    markers["[[V2]]"] = "C1"
    assert intact_sentences(frames, " ".join(pieces), markers, draft) == {
        0: "[[V1]]这种方法有效[[V2]]。"
    }
    assert not intact_sentences(frames, " ".join(pieces).replace(". ", ", "), markers, draft)


def test_two_rejections_bound_identical_callbacks_but_allow_new_evidence(monkeypatch):
    from scisvc.translation.sentence_repair import translate_piece

    calls = []

    def complete(messages, **opts):
        calls.append(messages)
        return json.dumps({"translation": "我们检查了 20 份样本。"})

    session = _translator_with_completion(monkeypatch, complete)

    def repair(before="We shuffled the data.", draft=""):
        return translate_piece(
            session,
            "We checked 12 samples.",
            {},
            neighbours={"before": before},
            opening="",
            closing="",
            layout_label="plain text",
            piece_index=1,
            piece_count=2,
            draft=draft,
        )

    assert repair() is None
    assert len(calls) == 2 and calls[0] != calls[1]
    assert repair() is None
    assert repair(draft="我们检查了 99 份样本。") is None
    assert repair(draft="我们检查了 12 份样本。") == "我们检查了 12 份样本。"
    assert repair() is None
    assert len(calls) == 2 and not session.translations.pairs()
    assert repair("We use the test set.") is None
    assert len(calls) == 4


def test_late_rejection_cannot_erase_success_or_expand_the_repair_window(monkeypatch):
    from scisvc.translation import reuse

    monkeypatch.setattr(reuse, "_REPAIR_WINDOW", 2)
    memory = reuse.DocumentTranslations(lambda text, formulas: text)
    memory.remember_piece(b"a", "已核对")
    memory.remember_piece(b"b", None)
    memory.remember_piece(b"a", None)
    assert memory.piece(b"a") == (True, "已核对")
    assert memory.piece(b"b") == (True, None)
    memory.remember_piece(b"b", "重叠请求的有效结果")
    memory.remember_piece(b"c", None)
    assert memory.piece(b"a") == (False, None)
    assert memory.piece(b"b") == (True, "重叠请求的有效结果")


def test_repaired_sentence_cache_distinguishes_glyphs_vocabulary_and_layout(monkeypatch):
    from scisvc.translation.sentence_repair import translate_piece

    calls = []

    def complete(messages, **opts):
        calls.append(messages)
        return json.dumps({"translation": "我们估计 [[V1]] 的值。"})

    session = _translator_with_completion(monkeypatch, complete)
    params = dict(
        neighbours={},
        opening="",
        closing="",
        layout_label="plain text",
        piece_index=0,
        piece_count=2,
        formulas={"{v1}": "x"},
    )

    def repair():
        return translate_piece(
            session, "We estimate the value of [[V1]].", {"[[V1]]": "{v1}"}, **params
        )

    assert repair() == repair() == "我们估计 {v1} 的值。"
    assert len(calls) == 1
    params["formulas"]["{v1}"] = "y"
    repair()
    params["layout_label"] = "caption"
    repair()
    session.terminology._terms = [{"src": "estimate", "tgt": "估算"}]
    repair()
    assert len(calls) == 4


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
            return json.dumps({0: ""}, ensure_ascii=False)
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
    result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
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
            return json.dumps({0: ""}, ensure_ascii=False)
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
    result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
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
        rows = _batch_texts(messages[-1]["content"])
        markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", rows[0])
        return json.dumps(
            {0: f"训练期间应用{markers[0]}of{markers[1]}的权重衰减。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    assert result == [{"id": 0, "output": "训练期间应用 L2 of 0.01 的权重衰减。"}]
    assert translator.repair_diagnostics == []


def test_a_single_clause_still_missing_a_value_after_revision_cannot_be_delivered(monkeypatch):
    source = "Accuracy reaches 86.7% and the error falls to 4.6 points."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )

    calls = []

    def completion(messages, **options):
        calls.append(options["request_kind"])
        if not options["json_mode"]:
            return json.dumps({0: ""}, ensure_ascii=False)
        request = json.loads(messages[-1]["content"])
        first = request["expected_markers"][0]
        return json.dumps(
            {"translation": f"准确率达到 {first}，误差降至个百分点。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    with pytest.raises(ServiceError) as error:
        translator.do_llm_translate(prompt, {"request_json_mode": True})
    assert error.value.code == "PROTECTED_CONTENT_MISMATCH"
    assert calls == ["paragraph_batch", "paragraph_repair"]
    assert not translator.translations.pairs()


def test_single_sentence_repair_failure_still_fails_closed(monkeypatch):
    source = "We find strong evidence that the method does not establish causality."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    sentence_calls = []

    def completion(messages, *, json_mode=False):
        if not json_mode:
            return json.dumps({0: ""}, ensure_ascii=False)
        if "only the part in protected_source" in messages[0]["content"]:
            sentence_calls.append(messages)
        return json.dumps({"translation": ""}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    with pytest.raises(ServiceError) as raised:
        translator.do_llm_translate(prompt, {"request_json_mode": True})
    assert raised.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert sentence_calls == []


@pytest.mark.parametrize("response", ["corrected", "same", "dropped", "empty", "provider_error"])
def test_link_copy_does_not_prove_the_sentence_is_complete(monkeypatch, response):
    from scisvc.quality.language import incomplete_clause
    from scisvc.translation.paragraphs import validate_candidate

    calls = []
    src = "All model weights and assessment scripts will be released at https://example.org/test."
    initial = "所有模型权重和评估脚本将在 [[V1]]。"

    def complete(messages, **options):
        calls.append(options["request_kind"])
        assert "web addresses" in messages[0]["content"]
        assert "https://" not in str(messages)
        if response == "provider_error":
            raise ServiceError("PROVIDER_TIMEOUT", "unknown", 504)
        value = dict(
            corrected="所有模型权重和评估脚本将在 [[V1]] 发布。",
            same=initial,
            dropped="评估脚本将发布。",
            empty="",
        )[response]
        return json.dumps({"translation": value})

    session = _translator_with_completion(monkeypatch, complete)
    masked, markers = session._protect_engine_input(src)
    assert list(markers.values()) == ["https://example.org/test"]
    if response == "provider_error":
        with pytest.raises(ServiceError, match="unknown"):
            validate_candidate(session, src, masked, initial, markers)
    else:
        t = validate_candidate(session, src, masked, initial, markers)
        assert "https://example.org/test" in t
        assert incomplete_clause(src, t) == (response != "corrected")
        assert ("发布" in t) == (response == "corrected")
    assert calls == ["paragraph_repair"]


def test_complete_link_predicates_and_source_ellipses_do_not_trigger_an_edit():
    from scisvc.quality.language import incomplete_clause

    address = "https://example.org/test"
    src = "Public artifacts are provided at " + address + "."
    for left, right in (
        ("所有材料将在", "发布。"),
        ("材料可从", "下载。"),
        ("材料已托管在", "。"),
        ("详见", "。"),
    ):
        assert not incomplete_clause(src, left + "<style>" + address + "</style>" + right)
    assert incomplete_clause(src, "材料可以从<style>" + address + "</style>。")
    assert incomplete_clause("We publish all data.", "我们……所有数据。")
    assert not incomplete_clause("We ... all data.", "我们……所有数据。")
    assert not incomplete_clause("Positions 1 to 5.", "第 1，2，…，5 个位置。")


def test_adjacent_font_runs_do_not_identify_independent_emphasis():
    from scisvc.quality.language import incomplete_clause

    src = "Each <style id='5'>reference</style><style id='7'> table</style> has a key."
    out = "每张<style id='5'></style><style id='7'>参考表</style>都有一个键。"
    assert not incomplete_clause(src, out)
    assert not incomplete_clause(
        "We <style id='7'>also</style> compare two runs.",
        "我们<style id='5'></style>还比较了两次运行。",
    )


def test_unfinished_quoted_sentence_is_reviewable_not_an_invitation_to_invent_an_ending(
    monkeypatch,
):
    from scisvc.quality.language import incomplete_clause
    from scisvc.translation.paragraphs import validate_candidate

    def complete(*args, **kwargs):
        pytest.fail("An incomplete quotation has no evidence for a paid completion.")

    session = _translator_with_completion(monkeypatch, complete)
    source = "The system generated a name for."
    candidate = "系统为……生成了一个名称。"
    assert incomplete_clause(source, candidate)
    assert validate_candidate(session, source, source, candidate, {}) == candidate


def test_relative_clause_repair_keeps_the_subject_and_its_description(monkeypatch):
    from scisvc.translation.recovery import repair_translation

    def complete(messages, **kwargs):
        assert "pronoun" in messages[0]["content"] and "QC-NET" not in messages[0]["content"]
        return json.dumps({"translation": "我们测评 [[V1]]。该模型包括两个模块。"})

    session = _translator_with_completion(monkeypatch, complete)
    answer = repair_translation(
        session,
        "We evaluate [[V1]], which includes two modules.",
        "我们测评 [[V1]]。[[V1]] 包括两个模块。",
        {"[[V1]]": "QC-NET"},
    )
    assert answer == "我们测评 [[V1]]。该模型包括两个模块。"


@pytest.mark.parametrize(
    ("source", "draft"),
    [
        ("We stop when the error starts to decrease.", "当误差开始增大时停止。"),
        ("We reduce generation latency.", "我们提高生成速度。"),
        ("This increases the processing time.", "这降低了处理速度。"),
    ],
)
def test_opposite_verbs_alone_never_authorize_a_change_of_direction(monkeypatch, source, draft):
    from scisvc.quality.claims import needs_claim_review
    from scisvc.translation.paragraphs import validate_candidate

    # A genuine error and a valid change of measure trigger the same warning.
    # A second model answer about a verb cannot establish which one we have.
    calls = []

    def complete(*args, **kwargs):
        calls.append(kwargs)
        return json.dumps({"replacement": "提高" if "降低" in draft else "降低"})

    session = _translator_with_completion(monkeypatch, complete)
    src = f"We use 16 bins. {source} We then evaluate the model."
    masked, markers = session._protect_engine_input(src)
    claim = f"我们使用 [[V1]] 个区间。{draft}随后评估模型。"
    result = validate_candidate(session, src, masked, claim, markers)
    assert result == f"我们使用 16 个区间。{draft}随后评估模型。"
    assert needs_claim_review(src, result)
    assert not calls


@pytest.mark.parametrize(
    ("source_metric", "output_metric", "verb"),
    [
        ("response latency", "响应时延", "提升"),
        ("character error rate", "字符错误率", "提高"),
        ("perplexity", "困惑度", "增加"),
        ("failure rate", "故障率", "增大"),
    ],
)
def test_improvement_has_a_unique_neutral_reading_without_a_second_request(
    monkeypatch, source_metric, output_metric, verb
):
    from scisvc.quality.claims import needs_claim_review
    from scisvc.translation.paragraphs import validate_candidate

    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    src = f"We collected 5 samples. The kernel significantly improves {source_metric}."
    masked, markers = session._protect_engine_input(src)
    claim = f"我们采集了 [[V1]] 个样本。该内核显著{verb}了{output_metric}。"
    assert "quality_change" in session.terminology.context(masked, markers)
    result = validate_candidate(session, src, masked, claim, markers)
    assert result == f"我们采集了 5 个样本。该内核显著改善了{output_metric}。"
    assert not needs_claim_review(src, result)


def test_only_one_unambiguous_unqualified_improvement_can_be_restored():
    from scisvc.quality.claims import neutral_improvement

    for original, candidate in (
        ("The error may decrease.", "误差可能升高。"),
        ("The score did not decrease.", "分数提高了。"),
        ("Duration fell as accuracy rose.", "准确率提高，时长上升。"),
        ("Yield is non-decreasing.", "产量递增。"),
        ("Revenue is higher than the baseline.", "基准低于这一收入。"),
        ("Output decreases with delay.", "输出随延迟的增加而变化。"),
        ("One rose. Two fell.", "第一个降低。第二个提高。"),
        ("The error fell. We retested.", "我们复测后误差升高。"),
        ("The error fell. The error rose.", "误差升高。误差升高。"),
        ("The update may improve failure rate.", "更新提高了失败率。"),
        ("We did not improve latency.", "我们没有提高延迟。"),
        ("We improve latency prediction.", "我们提高了延迟预测的精度。"),
        ("We increased latency intentionally.", "我们有意增加了延迟。"),
        ("We improve inference latency.", "我们提高了推理速度。"),
        ("We improve latency and increase cost.", "我们提高了延迟，也增加了成本。"),
        ("We improve latency.", "我们提升了准确率，增加了延迟。"),
        (
            "[[V1]] improves word error rate. [[V2]] does not.",
            "[[V2]] 提高了词错误率。[[V1]] 并未如此。",
        ),
    ):
        assert neutral_improvement(original, candidate) is None


@pytest.mark.parametrize(
    "reply,swap",
    [
        ({"english_context": "[[V2]]", "chinese_context": "[[V1]]"}, True),
        ({"english_context": "[[V1]]", "chinese_context": "[[V2]]"}, False),
        ({"english_context": "[[V2]]", "chinese_context": "[[V1]]", "translation": "新增"}, False),
        ({}, False),
    ],
)
def test_confirm_context_exchange_without_accepting_any_new_prose(monkeypatch, reply, swap):
    from scisvc.translation.paragraphs import validate_candidate

    calls = []

    def complete(messages, **opts):
        calls.append(opts)
        assert json.loads(messages[-1]["content"])["markers"] == ["[[V1]]", "[[V2]]"]
        return json.dumps(reply)

    session = _translator_with_completion(monkeypatch, complete)
    source = "We compute the probability of {v1} given {v2}. No data is discarded."
    masked, markers = session._protect_engine_input(source)
    out = "给定[[V1]]，我们计算[[V2]]的概率。没有舍弃任何数据。"
    result = validate_candidate(session, source, masked, out, markers)
    a, b = ("{v2}", "{v1}") if swap else ("{v1}", "{v2}")
    assert result == f"给定{a}，我们计算{b}的概率。没有舍弃任何数据。"
    assert calls == [{"request_kind": "paragraph_repair", "json_mode": True}]


def test_sentence_checks_span_pdf_runs_without_leaking_surrounding_markers(monkeypatch):
    from scisvc.translation.sentence_repair import translate_by_sentence

    calls = []

    def complete(messages, **opts):
        data = json.loads(messages[-1]["content"])
        assert opts["request_kind"] == "paragraph_sentence_repair"
        assert "[[" not in json.dumps(data["paragraph_context"])
        calls.append(data["expected_markers"])
        return json.dumps(
            {
                "translation": [
                    "检索结果。",
                    "我们在 [[V3]] 个数据集上测量了召回率。",
                    "输出在 [[V4]] 次试验中保持稳定。",
                ][len(calls) - 1]
            },
            ensure_ascii=False,
        )

    session = _translator_with_completion(monkeypatch, complete)
    src = (
        "<style id='1'>Search results. </style><style id='3'>We measured recall on 16 datasets. "
        "The output is stable across 5 trials.</style>"
    )
    masked, markers = session._protect_engine_input(src)
    out = translate_by_sentence(session, src, masked, markers)
    assert calls == [[], ["[[V3]]"], ["[[V4]]"]]
    assert out.text == (
        "<style id='1'>检索结果。</style><style id='3'>我们在 16 个数据集上测量了召回率。"
        "输出在 5 次试验中保持稳定。</style>"
    )


def test_paragraph_layout_never_hides_a_formula_or_visible_value(monkeypatch):
    from scisvc.translation.markers import model_prose

    session = _translator_with_completion(monkeypatch, None)
    src = (
        "<style id='2'>Compare Table</style><style id='4'>6</style>"
        "<style id='5'> with Table</style><style id='8'>8</style><style id='10'> here.</style>"
    )
    masked, markers = session._protect_engine_input(src)
    span = model_prose(masked, markers)
    assert list(span.markers) == ["[[Table_V2]]", "[[Table_V3]]"]
    assert span.wrap(span.text) == masked
    assert span.wrap("  ") == ""
    assert span.wrap("此处比较两张表格。“") == span.wrap("此处比较两张表格。")
    assert span.wrap("“此处比较两张表格。”").endswith("。”" + span.right)
    assert model_prose("The example begins: “", {}).wrap("示例。“") == "示例。“"
    for formula in ("{v3}", "</style>{v2}<style id='7'>", "7", "<style id='9'>3</style>"):
        value = model_prose("[[V1]] here [[V2]]", {"[[V1]]": formula, "[[V2]]": "</style>"})
        assert not value.left and not value.right
        assert value.text == "[[V1]] here [[V2]]"


@pytest.mark.parametrize("batch", [True, False])
def test_both_routes_withhold_fixed_style_edges_and_restore_the_original_tags(monkeypatch, batch):
    from tests.translation.support import _batch_prompt

    src = "<style id='1'>We test 16 sequences over 3 datasets.</style>"

    def complete(messages, **opts):
        user = messages[-1]["content"]
        assert "[[V1]]" not in user and "[[V4]]" not in user
        assert "[[V2]]" in user and "[[V3]]" in user
        result = "我们在 [[V3]] 个数据集上测试了 [[V2]] 个序列。"
        return json.dumps({"0": result}) if batch else result

    session = _translator_with_completion(monkeypatch, complete)
    if batch:
        prompt = _batch_prompt([{"id": 0, "input": src, "layout_label": "plain text"}])
        value = json.loads(session.do_llm_translate(prompt, {"request_json_mode": True}))[0][
            "output"
        ]
    else:
        value = session._single_row(src)
    assert value == "<style id='1'>我们在 3 个数据集上测试了 16 个序列。</style>"


def test_sentence_repair_keeps_local_notation_and_checks_condition_direction(monkeypatch):
    from scisvc.translation.sentence_repair import translate_by_sentence

    calls = []

    def complete(messages, **opts):
        data = json.loads(messages[-1]["content"])
        calls.append(opts["request_kind"])
        if opts["request_kind"] == "paragraph_repair":
            assert "observed_" not in str(data) and "context_" not in str(data)
            assert data["markers"] == ["[[V1]]", "[[V2]]"]
            assert "given [[V2]]" in data["source"] and "给定[[V1]]" in data["translation"]
            return json.dumps({"english_context": "[[V2]]", "chinese_context": "[[V1]]"})
        if data["expected_markers"] == [event, given]:
            assert data["notation"] == {event[2:-2]: "X", given[2:-2]: "Y"}
            assert data["relation"] == {"observed": event[2:-2], "context": given[2:-2]}
            return json.dumps({"translation": f"给定{event}，我们计算{given}的概率。"})
        assert data["notation"] == {extra[2:-2]: "Z"} and "relation" not in data
        return json.dumps({"translation": f"我们还测量{extra}。"})

    session = _translator_with_completion(monkeypatch, complete)
    source = "We compute the probability of {v1} given {v2}. We also measure {v3}."
    masked, markers = session._protect_engine_input(source)
    event, given, extra = markers
    result = translate_by_sentence(
        session, source, masked, markers, formulas={"{v1}": "X", "{v2}": "Y", "{v3}": "Z"}
    )
    assert result.text == "给定{v2}，我们计算{v1}的概率。我们还测量{v3}。"
    assert calls == ["paragraph_sentence_repair", "paragraph_repair", "paragraph_sentence_repair"]


@pytest.mark.parametrize(
    "revision,accepted",
    [
        (
            "使用 [[V4]] 时，每个 iteration 耗时 [[V3]] 分钟。"
            "使用 [[V2]] 时，每个 epoch 耗时 [[V1]] 小时。",
            True,
        ),
        (
            "使用 [[V2]] 时，每个 iteration 耗时 [[V1]] 小时。"
            "使用 [[V4]] 时，每个 epoch 耗时 [[V3]] 分钟。",
            False,
        ),
        ("训练 [[V4]] 和 [[V2]]，总时间为 [[V1]] 小时和 [[V3]] 分钟。", False),
        ("使用 [[V2]] 时，每个 epoch 耗时 [[V1]] 小时。训练 [[V4]] 共需 [[V3]] 分钟。", False),
    ],
)
def test_timing_repair_must_prove_each_method_duration_and_basis(monkeypatch, revision, accepted):
    from scisvc.quality.claims import needs_claim_review
    from scisvc.translation.paragraphs import validate_candidate

    calls = []

    def complete(messages, **opts):
        calls.append(opts)
        data = json.loads(messages[-1]["content"])
        assert data["time_by_method"] == {
            "V2": "V1 hours per epoch",
            "V4": "V3 minutes per iteration",
        }
        return json.dumps({"translation": revision})

    session = _translator_with_completion(monkeypatch, complete)
    source = (
        "Training takes 3 hours per epoch with CNN. It takes 14 minutes per iteration with MLP."
    )
    protected, markers = session._protect_engine_input(source)
    claim = (
        "使用 [[V4]] 时，每个 epoch 耗时 [[V1]] 小时。使用 [[V2]] 时，每次迭代耗时 [[V3]] 分钟。"
    )
    result = validate_candidate(session, source, protected, claim, markers)
    assert len(calls) == 1
    assert needs_claim_review(source, result) != accepted
    assert result.startswith(
        "使用 MLP 时，每个 iteration" if accepted else "使用 MLP 时，每个 epoch"
    )


@pytest.mark.parametrize(
    ("revision", "accepted"),
    [
        ("该编码器在图像上比 [[V1]] 提高了 [[V2]]。", True),
        ("该编码器在图像上与 [[V1]] 比较结果是 [[V2]]。", False),
        ("该编码器在图像上比 [[V1]] 提高至 [[V2]]。", False),
        ("该编码器在图像上提高了 [[V2]]。", False),
        ("该编码器在图像上比 [[V1]] 提高了 99%。", False),
        ("", False),
    ],
)
def test_margin_repair_has_one_attempt_and_needs_an_explicit_gain(monkeypatch, revision, accepted):
    from scisvc.quality.claims import needs_claim_review
    from scisvc.translation.paragraphs import validate_candidate

    calls = []

    def complete(messages, **opts):
        calls.append(opts)
        data = json.loads(messages[-1]["content"])
        assert data["improvement_over_baseline"] == ["V2"]
        assert data["candidate"] == ""
        return json.dumps({"translation": revision})

    session = _translator_with_completion(monkeypatch, complete)
    source = "The encoder outperforms BASE by 7% on images."
    protected, markers = session._protect_engine_input(source)
    candidate = "该编码器在图像上的 [[V1]] 优于 [[V2]]。"
    result = validate_candidate(session, source, protected, candidate, markers)
    assert len(calls) == 1
    assert needs_claim_review(source, result) != accepted
    assert result == (
        "该编码器在图像上比 BASE 提高了 7%。" if accepted else "该编码器在图像上的 BASE 优于 7%。"
    )


@pytest.mark.parametrize(("limit", "accepted"), [("至多", True), ("至少", False), ("", False)])
def test_limit_revision_needs_both_a_correct_role_and_a_preserved_bound(
    monkeypatch, limit, accepted
):
    from scisvc.translation.paragraphs import validate_candidate

    calls = []

    def complete(messages, **opts):
        calls.append(opts["request_kind"])
        data = json.loads(messages[-1]["content"])
        assert data["candidate"] == "" and data["decrease_by"] == ["V1"]
        return json.dumps({"translation": f"该算法{limit}可将延迟降低 [[V1]]。"})

    session = _translator_with_completion(monkeypatch, complete)
    source = "The algorithm reduces latency by up to 19%."
    protected, markers = session._protect_engine_input(source)
    result = validate_candidate(session, source, protected, "该算法将延迟降至 [[V1]]。", markers)
    assert len(calls) == 1
    assert result == ("该算法至多可将延迟降低 19%。" if accepted else "该算法将延迟降至 19%。")


def test_complete_rate_lists_are_indivisible_from_the_first_dispatch(monkeypatch):
    from scisvc.quality.measurements import timing_alignment

    rows = [
        "We compared 2 configurations.",
        "Training took around 3 hours per epoch with MLP and 7 minutes per iteration with Algo-B. "
        "Preprocessing took 14 minutes with Algo-B.",
        "We evaluated 18 examples.",
    ]
    calls = []

    def complete(messages, **options):
        calls.append(options["request_kind"])
        assert "complete timings" in messages[0]["content"]
        assert "time_by_method" not in messages[1]["content"]
        assert _batch_texts(messages[1]["content"]) == {
            0: "We compared [[V1]] configurations.",
            1: "Training took around [[Rate_V2]] and [[Rate_V3]]. "
            "Preprocessing took [[V4]] minutes with Algo-B.",
            2: "We evaluated [[V5]] examples.",
        }
        return json.dumps(
            {
                0: "我们比较了 [[V1]] 种配置。",
                1: "训练用时约为 [[Rate_V2]] 和 [[Rate_V3]]。使用 Algo-B 预处理耗时 [[V4]] 分钟。",
                2: "我们评估了 [[V5]] 个样本。",
            }
        )

    session = _translator_with_completion(monkeypatch, complete)
    prompt = _batch_prompt(
        [{"id": i, "input": text, "layout_label": "plain text"} for i, text in enumerate(rows)]
    )
    result = json.loads(session.do_llm_translate(prompt, {"request_json_mode": True}))
    assert calls == ["paragraph_batch"]
    assert timing_alignment(rows[1], result[1]["output"]) is True
    assert "MLP（每个 epoch 3 小时）" in result[1]["output"]
    assert "Algo-B（每次迭代 7 分钟）" in result[1]["output"]
    assert "预处理耗时 14 分钟" in result[1]["output"]
    assert "18" in result[2]["output"]


def test_sentence_recovery_keeps_an_indivisible_rate_with_its_subject(monkeypatch):
    from scisvc.quality.measurements import timing_alignment
    from scisvc.translation.paragraphs import validate_candidate

    source = (
        "We measured execution time. "
        "Inference takes 9 seconds per batch with CPU and 12 ms per image with GPU."
    )
    damaged = "推理耗时 [[Rate_V1]]、[[Rate_V2]] 和 [[Rate_V1]]。"
    calls = []

    def complete(messages, **options):
        calls.append(options["request_kind"])
        payload = json.loads(messages[-1]["content"])
        if len(calls) == 1:
            return json.dumps({"translation": damaged})
        if len(calls) == 2:
            return json.dumps({"translation": "我们测量了执行时间。"})
        assert payload["expected_markers"] == ["[[Rate_V1]]", "[[Rate_V2]]"]
        assert "complete timings" in messages[0]["content"]
        return json.dumps({"translation": "推理用时分别为 [[Rate_V2]] 和 [[Rate_V1]]。"})

    session = _translator_with_completion(monkeypatch, complete)
    protected, markers = session._protect_engine_input(source)
    result = validate_candidate(session, source, protected, damaged, markers)
    assert calls == ["paragraph_repair", "paragraph_sentence_repair", "paragraph_sentence_repair"]
    assert timing_alignment(source, result) is True
    assert result.startswith("我们测量了执行时间。")


@pytest.mark.parametrize("revision", ["correct", "missing", "unresolved", "conflicting"])
def test_sentence_recovery_reviews_the_actual_reconstructed_rates(monkeypatch, revision):
    from scisvc.quality.measurements import timing_alignment
    from scisvc.translation.paragraphs import validate_candidate

    source = (
        "We measured execution time. "
        "Inference takes 9 seconds per batch with CPU but needs 12 ms per image with GPU."
    )
    calls = []

    damaged = (
        "使用 [[V5]] 时，每个 batch [[V1]] 秒，使用 [[V2]] 时每张图像 "
        "耗时 [[V3]] [[V4]] 和 [[V1]] 秒。"
    )

    def complete(messages, **opts):
        payload = json.loads(messages[-1]["content"])
        calls.append(opts["request_kind"])
        if len(calls) == 1:
            text = damaged
        elif len(calls) == 2:
            text = "我们测量了执行时间。"
        elif len(calls) == 3:
            text = (
                "使用 [[V5]] 时，推理时间约为每个 batch [[V1]] 秒，"
                "使用 [[V2]] 时每张图像耗时 [[V3]] [[V4]]。"
            )
        else:
            assert payload["candidate"] == ""
            assert payload["expected_markers"] == list(markers)
            assert payload["protected_source"] == protected.split(". ", 1)[1]
            assert payload["paragraph_context"] == {"before": "We measured execution time."}
            assert payload["time_by_method"] == {
                "V2": "V1 seconds per batch",
                "V5": "V3 V4 per image",
            }
            text = (
                "使用 [[V2]] 时，每个批次耗时 [[V1]] 秒。"
                "使用 [[V5]] 时，每张图像耗时 [[V3]] [[V4]]。"
            )
            if revision == "missing":
                text = text.split("。")[0] + "。"
            elif revision == "unresolved":
                text = "我们对 [[V2]] 和 [[V5]] 进行了测量，结果为 [[V1]] 秒和 [[V3]] [[V4]]。"
            elif revision == "conflicting":
                text = (
                    text.replace("[[V2]]", "X").replace("[[V5]]", "[[V2]]").replace("X", "[[V5]]")
                )
        return json.dumps({"translation": text})

    session = _translator_with_completion(monkeypatch, complete)
    protected, markers = session._protect_engine_input(source)
    result = validate_candidate(session, source, protected, damaged, markers)
    assert calls == [
        "paragraph_repair",
        "paragraph_sentence_repair",
        "paragraph_sentence_repair",
        "paragraph_repair",
    ]
    assert timing_alignment(source, result) is (revision == "correct")
    assert result.startswith("我们测量了执行时间。")
    assert result.count("我们测量了执行时间。") == 1
    if revision != "correct":
        assert "推理时间约为" in result


def test_recovered_markers_do_not_hide_reassigned_measurements(monkeypatch):
    from scisvc.quality.measurements import timing_alignment
    from scisvc.translation.paragraphs import validate_candidate

    source = "Inference takes 9 seconds per batch with CPU but needs 12 ms per image with GPU."
    swapped = "使用 [[V5]] 时，推理时间约为每个 batch [[V1]] 秒，每张图像 [[V2]] 和 [[V3]] [[V4]]。"
    corrected = (
        "使用 [[V5]] 时，每张图像推理耗时 [[V3]] [[V4]]。"
        "使用 [[V2]] 时，每个批次推理耗时 [[V1]] 秒。"
    )
    calls = []

    def complete(messages, **opts):
        payload = json.loads(messages[-1]["content"])
        calls.append(opts["request_kind"])
        if len(calls) == 1:
            return json.dumps({"translation": swapped})
        assert payload["candidate"] == ""
        assert "missing_markers" not in payload
        assert payload["expected_markers"] == list(markers)
        assert payload["protected_source"] == protected
        assert payload["time_by_method"] == {"V2": "V1 seconds per batch", "V5": "V3 V4 per image"}
        return json.dumps({"translation": corrected})

    session = _translator_with_completion(monkeypatch, complete)
    protected, markers = session._protect_engine_input(source)
    result = validate_candidate(session, source, protected, swapped + " [[V2]]", markers)
    assert calls == ["paragraph_repair", "paragraph_repair"]
    assert timing_alignment(source, result) is True
    assert (
        timing_alignment(source, "使用 GPU 和 CPU，推理时间约为每个 batch 9 秒，另一个为 12 ms。")
        is None
    )
    assert (
        timing_alignment(
            source, "比较 CPU 和 GPU 时，推理时间取决于硬件，每个 batch 9 秒或 12 ms。"
        )
        is None
    )


@pytest.mark.parametrize(
    ("first", "second"),
    [("GPU", "GPU"), ("[2]", "[4]"), ("7", "12"), ("CPU", "{v3}")],
)
def test_opaque_slots_cannot_prove_distinct_timing_subjects(first, second):
    from scisvc.quality.measurements import timing_alignment
    from scisvc.translation.translator import BoundedOpenAITranslator

    session = BoundedOpenAITranslator("test", "en", "zh-CN", None)
    source = f"Training takes 2 seconds per step on {first} and 4 seconds per batch on {second}."
    text, markers = session._protect_engine_input(source)
    # The layout, the model and the final reviewer must all abstain.
    assert "[[Rate_" not in text
    assert "time_by_method" not in session.terminology.context(text, markers)
    assert (
        timing_alignment(source, f"使用 {first} 时，每个批次 4 秒。用 {second} 时，每步 2 秒。")
        is None
    )


def test_indivisible_rates_preserve_surrounding_claim_and_reject_ambiguous_groups():
    from scisvc.protection import restore
    from scisvc.quality.measurements import timing_alignment, timing_roles
    from scisvc.translation.roles import bind_measurements

    source = (
        "It took [[V1]] seconds per image on [[V2]] and [[V3]] [[V4]] per step on Algo-B. "
        "Evaluation took [[V5]] minutes on Algo-B."
    )
    markers = {"[[V1]]": "1.5", "[[V2]]": "GPU", "[[V3]]": "23", "[[V4]]": "ms", "[[V5]]": "4"}
    assert timing_roles(source, markers) == {
        "V2": "V1 seconds per image",
        "Algo-B": "V3 V4 per step",
    }
    reduced, slots = bind_measurements(source, markers, 1)
    assert (
        reduced == "It took [[Rate_V1]] and [[Rate_V2]]. Evaluation took [[V3]] minutes on Algo-B."
    )
    text = restore("耗时为 [[Rate_V2]] 和 [[Rate_V1]]。用 Algo-B 评估耗时 [[V3]] 分钟。", slots)
    original = restore(source, markers)
    assert (
        text
        == "耗时为 Algo-B（每步 23 毫秒） 和 GPU（每张图像 1.5 秒）。用 Algo-B 评估耗时 4 分钟。"
    )
    assert timing_alignment(original, text) is True
    assert timing_alignment(original, text.replace("每步", "每张图像")) is False
    with pytest.raises(ServiceError, match="protected"):
        restore("[[Rate_V1]] [[Rate_V1]] [[V3]]", slots)
    for ambiguous in (
        source.replace("step", "job"),
        source.replace("Algo-B.", "Algo-B Large."),
        source.replace(" and ", " with memory and "),
        source.replace("[[V3]]", "[[V1]]"),
        source.replace("It took", "It took [[V8]] to"),
        source.replace("It took", "It took <"),
        source.replace("Algo-B.", "Algo-B.1."),
    ):
        assert bind_measurements(ambiguous, markers, 1) == (ambiguous, markers)
    for key, value in (("[[V4]]", "kg"), ("[[V1]]", "1–2"), ("[[V2]]", "Algo-B")):
        changed = markers | {key: value}
        assert not timing_roles(source, changed)
        assert bind_measurements(source, changed, 1) == (source, changed)


@pytest.mark.parametrize("repeat", [True, False])
def test_neighbour_gaps_cannot_replace_a_complete_sentence_or_enter_the_cache(monkeypatch, repeat):
    from scisvc.translation.sentence_repair import translate_piece

    requests = []
    neighbours = {
        "before": "The taller trees grew … faster than the seedlings.",
        "after": "Shade was a possible cause.",
    }
    piece = "We could not distinguish this effect from a sampling error."
    leaked = "较高的树比幼苗……长得更快。可能的原因是遮荫。"
    target = "我们无法区分这种效应和抽样误差。"

    def complete(messages, **opts):
        assert opts["request_kind"] == "paragraph_sentence_repair"
        data = json.loads(messages[-1]["content"])
        requests.append(data)
        return json.dumps({"translation": leaked if len(requests) == 1 or repeat else target})

    session = _translator_with_completion(monkeypatch, complete)
    for _ in range(2):
        translated = translate_piece(
            session,
            piece,
            {},
            neighbours=neighbours,
            opening="",
            closing="",
            layout_label="plain text",
            piece_index=1,
            piece_count=3,
        )
        assert translated == (None if repeat else target)
    assert [q["protected_source"] for q in requests] == [piece, piece]
    assert [q["paragraph_context"] for q in requests] == [neighbours, {}]
    assert "trees" not in str(requests[1])


def test_ellipsis_in_the_requested_sentence_still_belongs_to_the_author(monkeypatch):
    from scisvc.translation.sentence_repair import translate_piece

    calls = []
    quoted = "受访者回答说：“我觉得……已经太晚了。”"

    def complete(messages, **opts):
        calls.append(messages)
        return json.dumps({"translation": quoted})

    session = _translator_with_completion(monkeypatch, complete)
    translated = translate_piece(
        session,
        "The participant replied, “I think ... it is too late.”",
        {},
        neighbours={"before": "The interview took … minutes."},
        opening="",
        closing="",
        layout_label="plain text",
        piece_index=1,
        piece_count=2,
    )
    assert translated == quoted and len(calls) == 1
