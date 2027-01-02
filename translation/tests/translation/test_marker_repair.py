import json
import re

import pytest

from scisvc.classification.surface import DocumentVocabulary
from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import protect, restore
from scisvc.quality.fields import ACADEMIC_CHINESE_GUIDANCE, FORMULA_PROSE_GUIDANCE
from scisvc.translation.markers import restore_boundary_styles
from scisvc.translation.recovery import repair_translation, restore_model_text
from tests.translation.support import _batch_context, _batch_texts, _translator_with_completion


@pytest.mark.parametrize("keep_opening", [True, False])
@pytest.mark.parametrize("switch", ["</style>", "</style><style id='9'>"])
def test_styled_heading_recovers_only_the_separator_before_a_body_anchor(
    monkeypatch, keep_opening, switch
):
    opening = "<style id='2'>"
    closing = "</style>" if switch.endswith("9'>") else ""
    source = opening + "Measurement protocol. " + switch + "We report the RMSE." + closing
    marked, slots = protect(source)
    body = "我们报告[[V3]]。" + ("[[V4]]" if closing else "")
    candidate = ("[[V1]]" if keep_opening else "") + "测量方案。" + body
    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    text, corrected = restore_model_text(session, candidate, marked, slots)
    assert corrected == "[[V1]]测量方案。[[V2]]" + body
    assert text == opening + "测量方案。" + switch + "我们报告RMSE。" + closing
    assert restore_model_text(session, corrected, marked, slots) == (text, corrected)


@pytest.mark.parametrize(
    "candidate",
    [
        "测量方案用于报告[[V3]]和[[V4]]。",  # merged heading
        "测量。方案。我们报告[[V3]]和[[V4]]。",  # ambiguous seam
        "测量版本1.5中报告[[V3]]和[[V4]]。",  # decimal
        "参见Fig.中报告的[[V3]]和[[V4]]。",  # abbreviation
        "测量方案。我们报告[[V4]]和[[V3]]。",  # anchors exchanged
        "[[V3]]。我们报告[[V4]]。",  # heading swallowed an operand
        "测量方案。[[V3]]和[[V4]]是两项指标。",  # no body text before the anchor
    ],
)
def test_unproven_position_cannot_assign_a_style_to_arbitrary_prose(candidate):
    marked, slots = protect(
        "<style id='1'>Measurement protocol. </style><style id='2'>We report RMSE and MSE."
    )
    missing = {tag: value for tag, value in slots.items() if tag not in candidate}
    assert restore_boundary_styles(candidate, marked, missing, slots) is None


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "A beats ANN by 2.3% on DATA-A and by over 4-6% Recall@2 on DATA-B.",
            "ANN（在 DATA-A 上的优势为 2.3%，在 DATA-B 上的 Recall@2 优势超过 4-6%）",
        ),
        (
            "The method outperforms CNN by 4% on EXP1 and by at least 7% on SET2 "
            "and by about 3.3% on EXP3.",
            "CNN（在 EXP1 上的优势为 4%，在 SET2 上的优势至少 7%，在 EXP3 上的优势约 3.3%）",
        ),
        (
            "The model surpasses MLP by 2.3% F1 on TEST1 and by 4.6% BLEU on TEST2.",
            "MLP（在 TEST1 上的 F1 优势为 2.3%，在 TEST2 上的 BLEU 优势为 4.6%）",
        ),
    ],
)
def test_parallel_gains_can_share_one_named_comparator(monkeypatch, source, expected):
    from scisvc.quality.changes import margin_alignment
    from scisvc.translation.paragraphs import validate_candidate
    from scisvc.translation.roles import marker_guidance

    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("repair"))
    marked, slots = session._protect_engine_input(source)
    assert slots == {"[[Comparator_V1]]": expected}
    assert marked.endswith(" [[Comparator_V1]].")
    assert "comparison baselines" in marker_guidance([slots])
    candidate = "该方法优于 [[Comparator_V1]]。"
    text = validate_candidate(session, source, marked, candidate, slots)
    assert text == "该方法优于 " + expected + "。"
    assert margin_alignment(source, text) is True
    assert restore_model_text(session, candidate, marked, slots) == (text, candidate)


def test_an_unreadable_operand_or_missing_formula_never_proves_a_comparison(monkeypatch):
    from scisvc.translation.roles import readings

    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("repair"))
    source = (
        "<style id='8'>The ensemble beats GNN by </style>{v4}<style id='9'>% on SYS1 "
        "and by up to 6% NDCG@20 on SYS2. We tested 50 samples.</style>"
    )
    for glyph in ("", "A", "3+7", "{v4}"):
        marked, _ = session._protect_engine_input(source, formulas={"{v4}": glyph})
        assert "Comparator_" not in marked
    glyphs = {"{v4}": "≈4.5"}
    marked, slots = session._protect_engine_input(source, formulas=glyphs, start=8)
    assert "[[Comparator_V9]]. We tested [[V10]]" in marked
    assert "[[Comparator_V9]]" not in readings(slots, glyphs)
    assert slots["[[Comparator_V9]]"] == (
        "GNN（在 SYS1 上的优势为 </style>{v4}<style id='9'>%，在 SYS2 上的 NDCG@20 优势最多 6%）"
    )
    damaged = marked.replace("[[Comparator_V9]]", "[[Comparator_V9]] 和 [[Comparator_V9]]")
    with pytest.raises(ServiceError, match="protected"):
        restore_model_text(session, damaged, marked, slots)


def test_repetition_cannot_cover_an_unproven_gain_or_an_extra_argument(monkeypatch):
    from scisvc.translation.roles import bind_measurements

    marked, slots = protect(
        "A beats ANN by 2.3% on DATA-A and by over 4-6% Recall@2 on DATA-B.",
        translate_counts=True,
    )
    draft = "在 [[V3]] 上比 [[V1]] 高出 [[V2]]，在 [[V6]] 上比 [[V1]] 高出超过 [[V4]] 的 [[V5]]。"
    for other in (
        marked.replace("beats", "does not beat"),
        marked.replace("beats", "evaluates"),
        marked.replace("and by", "or by"),
        marked.replace("beats", "beats the modified"),
        marked.replace("and by", "and a different baseline by"),
        marked.replace("by over", "by nearly as much as"),
        marked.replace("[[V6]].", "[[V6]] and two settings."),
        marked + " [[V1]]",
    ):
        assert bind_measurements(other, slots, 1) == (other, slots)
    for changed in (
        {"[[V1]]": "<style id='2'>ANN</style>"},
        {"[[V6]]": "DATA-A"},
        {"[[V2]]": "4"},
        {"[[V5]]": "{v1}"},
        {"[[V6]]": "ANN"},
    ):
        values = slots | changed
        assert bind_measurements(marked, values, 1) == (marked, values)
    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    for other in (
        draft.replace("超过", ""),
        draft.replace("超过", "至少"),
        draft.replace("超过", "将近"),
        draft.replace("高出", "下降"),
        draft.replace("，", "，也有例外，"),
        draft.replace("[[V4]]", "[[V5]]").replace("的 [[V5]]", "的 [[V4]]"),
        draft.replace("[[V4]]", "[[V2]]").replace("出 [[V2]]", "出 [[V4]]"),
        draft.replace("[[V3]]", "[[V6]]").replace("，在 [[V6]]", "，在 [[V3]]"),
        draft.replace("[[V4]]", ""),
        draft.replace("[[V4]]", "[[V4]]%"),
        draft + "[[V1]]",
        "并未" + draft,
    ):
        with pytest.raises(ServiceError) as raised:
            restore_model_text(session, other, marked, slots)
        assert raised.value.code == "PROTECTED_CONTENT_MISMATCH"


@pytest.mark.parametrize(
    ("source", "draft", "expected"),
    [
        ("Table[[V1]]", "如图 [[V1]] 所示", "如表 [[V1]] 所示"),
        ("Fig. [[V1]]", "见表格[[V1]]", "见图[[V1]]"),
        ("Figure [[V1]]", "表 [[V1]]", "图 [[V1]]"),
        ("Table [[V1]]", "见表格 [[V1]]", "见表格 [[V1]]"),
        ("Table [[V1]]", "散点图 [[V1]]", "散点图 [[V1]]"),
        ("Table [[V1]]", "如图 [[V2]]", "如图 [[V2]]"),
        ("Table [[V1]], Figure [[V2]]", "图 [[V1]]、表 [[V2]]", "图 [[V1]]、表 [[V2]]"),
        ("In [[V1]] cases", "图 [[V1]]", "图 [[V1]]"),
    ],
)
def test_numbered_reference_uses_its_own_source_kind(source, draft, expected):
    from scisvc.translation.markers import normalize_marker_context

    markers = {"[[V1]]": "</style><style id='3'> 7</style><style id='5'>", "[[V2]]": "7"}
    assert normalize_marker_context(draft, source, markers) == expected


@pytest.mark.parametrize(
    ("source", "draft", "expected"),
    [
        (
            "We report 39.82 BLEU on WMT14.",
            "在[[V1]] [[V2]]上取得了[[V3]]。",
            "在WMT14上取得了39.82 BLEU。",
        ),
        (
            "They reach 95.1% on MNIST and 85.2% on CIFAR-10.",
            "在 [[V1]] 上达到 [[V2]]，在 [[V3]] 上达到 [[V4]]。",
            "在 MNIST 上达到 95.1%，在 CIFAR-10 上达到 85.2%。",
        ),
        (
            "We measure 1.28 ms using GPU-B.",
            "在 [[V1]] [[V2]] 中测得 [[V3]]。",
            "在 GPU-B 中测得 1.28 ms。",
        ),
        (
            "These runs yield 27.3 BLEU on MT-8 and 26.2 BLEU, respectively.",
            "两次实验在 [[V1]] [[V2]] 上的分值分别为 [[V3]] 和 [[V4]] [[V5]]。",
            "两次实验在 MT-8 上的分值分别为 27.3 BLEU 和 26.2 BLEU。",
        ),
    ],
)
def test_numeric_result_and_its_named_context_cannot_trade_roles(
    monkeypatch, source, draft, expected
):
    from scisvc.quality.claims import needs_claim_review

    # Raw slots from an ungrouped sentence also need the alignment proof.
    marked, slots = protect(source)
    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    assert needs_claim_review(source, restore(draft, slots))
    text, corrected = restore_model_text(session, draft, marked, slots)
    assert text == expected
    assert not needs_claim_review(source, text)
    assert restore_model_text(session, corrected, marked, slots) == (text, corrected)


def test_no_context_swap_without_complete_plain_slots_and_a_clear_result():
    from scisvc.translation.markers import normalize_marker_context

    marked, slots = protect("We report 62.5 F1 on TASK-B.")
    for draft in (
        "在 [[V3]] 上取得了 [[V1]] [[V2]]。",
        "在 [[V1]] [[V2]] 上评估 [[V3]]。",
        "在 [[V1]] [[V2]] 上取得了 [[V3]]。[[V3]]",
        "在 [[V1]] [[V2]] 上取得了 [[V4]]。",
        "在 [[V1]] [[V2]] 上取得了更好的 [[V3]]。",
        "在 [[V1]] 上取得了 [[V3]]。",
    ):
        assert normalize_marker_context(draft, marked, slots) == draft
    draft = "在 [[V1]] [[V2]] 上达到了 [[V3]]。"
    for ambiguous in (
        {"[[V1]]": "2021"},
        {"[[V1]]": "{v3}"},
        {"[[V2]]": "<style id='8'>F1</style>"},
        {"[[V3]]": "Trial"},
        {"[[V3]]": "0.5"},
        {"[[V4]]": "unrelated"},
    ):
        assert normalize_marker_context(draft, marked, slots | ambiguous) == draft
    for source in (
        "We ran [[V1]] [[V2]] with a target of [[V3]].",
        "We measured [[V1]] [[V2]] on [[V3]] model variants.",
    ):
        assert normalize_marker_context(draft, source, slots) == draft


def test_glued_identifier_validates_against_restored_source(monkeypatch):
    # CLIP gen-0423 BiT paragraph: extraction glued "theImageNet-1k";
    # protection saw the vocabulary-restored "the ImageNet-1k" and
    # markerised only the identifier, but validation read the raw
    # row and extracted "theImageNet1k" -- every candidate, repair
    # included, failed deterministically and the paragraph fell
    # back to untranslated English. Validation must read the same
    # serialization protection and the model saw.
    source = (
        "The model was trained on theImageNet-1k and ImageNet-21k "
        "datasets for the benchmark evaluation."
    )
    requests = []

    def completion(messages, *, json_mode=False):
        requests.append(messages)
        markers = list(dict.fromkeys(re.findall(r"\[\[V[1-9][0-9]*\]\]", messages[-1]["content"])))
        assert len(markers) == 2
        return (
            f"该模型在 {markers[0]} 和 {markers[1]} 数据集上训练，"
            "用于基准评估，并取得了稳定可靠的结果。"
        )

    translator = _translator_with_completion(monkeypatch, completion)
    translator.document_vocabulary = DocumentVocabulary.from_document_text(
        "trained on the ImageNet-1k and ImageNet-21k datasets for "
        "the benchmark evaluation of the model"
    )
    translated = translator.do_translate(source)

    assert len(requests) == 1
    assert "ImageNet-1k" in translated
    assert "theImageNet" not in translated

    # The alignment is not a waiver: a translation that truly
    # changes the identifier still fails against the restored form.
    with pytest.raises(ServiceError) as raised:
        validate_paragraph(
            "The model was trained on the ImageNet-1k dataset for evaluation.",
            "该模型在 ImageNet-2k 数据集上训练，用于评估并取得了稳定结果。",
            layout_label="plain text",
            required=True,
        )
    assert raised.value.code == "PROTECTED_CONTENT_MISMATCH"


def test_batched_pseudocode_comment_is_sent_without_code_expression(monkeypatch):
    source = "max_confidence ← confidence // Keep track"
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "fallback_line"}], ensure_ascii=False
    )
    requests = []

    def completion(messages, *, json_mode=False):
        request = messages[-1]["content"]
        requests.append(request)
        input_rows = _batch_texts(request)
        assert input_rows == {0: "Keep track"}
        assert _batch_context(request)[0]["layout_label"] == "fallback_line"
        return json.dumps({0: "持续跟踪"}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    response = translator.do_llm_translate(prompt, {"request_json_mode": True})

    assert len(requests) == 1
    assert json.loads(response) == [{"id": 0, "output": "max_confidence ← confidence // 持续跟踪"}]


def test_batched_parenthetical_annotation_is_sent_without_expression(monkeypatch):
    source = "m0 ←0 (Initialize moment vector)"
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}], ensure_ascii=False
    )
    requests = []

    def completion(messages, *, json_mode=False):
        request = messages[-1]["content"]
        requests.append(request)
        input_rows = _batch_texts(request)
        assert input_rows == {0: "Initialize moment vector"}
        assert _batch_context(request)[0]["layout_label"] == "plain text"
        return json.dumps({0: "初始化矩向量"}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    response = translator.do_llm_translate(prompt, {"request_json_mode": True})

    assert len(requests) == 1
    assert json.loads(response) == [{"id": 0, "output": "m0 ←0 (初始化矩向量)"}]


def test_batched_translation_reorders_protected_values_without_repair(monkeypatch):
    source = "We measure 95% accuracy for method A and 30% for method B."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    calls = []

    def completion(messages, *, json_mode=False):
        calls.append(json_mode)
        assert json_mode is False
        rows = _batch_texts(messages[-1]["content"])
        markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", rows[0])
        assert len(markers) == 2
        return json.dumps(
            {0: f"方法 B 的准确率为 {markers[1]}，方法 A 为 {markers[0]}。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    translated = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))

    assert translated == [{"id": 0, "output": "方法 B 的准确率为 30%，方法 A 为 95%。"}]
    assert calls == [False]


def test_marker_contract_reaches_batch_and_repair_prompts(monkeypatch):
    # BabelDOC's own prompts never explain the adapter's [[V1]] markers.
    # Without the contract the model guesses and writes each value
    # literally beside its marker, so restoration doubles every number
    # (2015 -> 20152015) and dense paragraphs fail deterministically.
    # Repair requests must not hand the model the literal values
    # either; they name only the copies the candidate already wrote.
    systems = []
    user_contents = []

    def completion(messages, *, json_mode=False):
        systems.append(messages[0]["content"])
        user_contents.append(messages[-1]["content"])
        if "duplicated_literals" in messages[-1]["content"]:
            request = json.loads(messages[-1]["content"])
            markers = request["expected_markers"]
            return json.dumps(
                {"translation": f"该方法在 {markers[1]} 年达到 {markers[0]}。"},
                ensure_ascii=False,
            )
        rows = _batch_texts(messages[-1]["content"])
        markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", rows[0])
        return json.dumps(
            {0: f"该方法在 {markers[1]} 年达到 {markers[0]}。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    source = "The method reached 95% accuracy in 2015."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    translated = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    assert translated[0]["output"] == "该方法在 2015 年达到 95%。"
    protected, markers = protect(source)
    marker_list = list(markers)
    candidate = f"该方法在 {marker_list[1]} 年（2015 年）达到 {marker_list[0]}。"
    repaired = repair_translation(translator, protected, candidate, markers)
    assert "[[V" in repaired

    assert len(systems) == 2
    for system in systems:
        assert "protected-content markers" in system
        assert "Never write the value a marker represents" in system
        assert ACADEMIC_CHINESE_GUIDANCE in system
        assert FORMULA_PROSE_GUIDANCE in system
        assert "even if extraction splits the following noun" in system
    # The repair request names the literal copy to remove, and no
    # request lists the values behind the markers for copying.
    repair_request = json.loads(user_contents[1])
    assert repair_request["duplicated_literals"] == ["2015"]
    assert "dangling fragment" in systems[1]
    assert all("expected_numeric_tokens" not in content for content in user_contents)


def test_paragraph_boundaries_restore_formatting_without_another_request(monkeypatch):
    source, markers = protect(
        "<style id='1'>Table </style>{v1}<style id='4'> reports accuracy by group.</style>"
    )
    opening, value, closing = markers
    translator = _translator_with_completion(monkeypatch, lambda *_args, **_kw: pytest.fail())
    prose = f"表 {value} 给出了各组的准确率。"
    for candidate in (prose, opening + prose, prose + closing):
        result, marked = restore_model_text(translator, candidate, source, markers)
        assert marked == opening + prose + closing
        assert result == "<style id='1'>表 </style>{v1}<style id='4'> 给出了各组的准确率。</style>"


@pytest.mark.parametrize(
    ("source", "candidate"),
    [
        ("<style id='1'>Results</style> for each class.", "[[V1]]各类结果。"),
        ("{v2}<style id='3'> is an observed value.</style>", "为观测值。[[V2]]"),
        ("<style id='2'>The difference is </style>{v3}", "[[V1]]差值为"),
        ("<style id='2'>Observed values</style>", " "),
    ],
)
def test_internal_tags_values_and_blank_prose_cannot_be_inferred_from_edges(
    monkeypatch, source, candidate
):
    def completion(*_args, **_kwargs):
        pytest.fail("unverified markers must fail local restoration")

    translator = _translator_with_completion(monkeypatch, completion)
    with pytest.raises(ServiceError) as failure:
        restore_model_text(translator, candidate, *protect(source))
    assert failure.value.code == "PROTECTED_CONTENT_MISMATCH"


@pytest.mark.parametrize(
    ("candidate", "issue"),
    [("我们比较了多种热处理方案。", "missing"), ("我们比较了多种热处理方案。[[V1]]", "detached")],
)
def test_count_needs_its_clause_and_classifier_with_one_correction(monkeypatch, candidate, issue):
    from scisvc.translation.paragraphs import validate_candidate

    source = "We compared 73 different heat treatments."
    protected, markers = protect(source)
    calls = []

    def completion(messages, **options):
        calls.append(messages)
        # A misattached count already has exactly one marker. An omitted
        # count cannot recover its classifier by inserting a marker alone.
        assert "measure word" in messages[0]["content"]
        assert "73" not in str(messages)
        return json.dumps({"translation": "我们比较了 [[V1]] 种不同的热处理方案。"})

    translator = _translator_with_completion(monkeypatch, completion)
    assert validate_candidate(translator, source, protected, candidate, markers) == (
        "我们比较了 73 种不同的热处理方案。"
    )
    assert len(calls) == 1, issue


def test_inverted_subset_names_the_relationship_without_printing_hidden_values(monkeypatch):
    from scisvc.translation.paragraphs import validate_candidate

    source = "We retained 41 out of the 73 experimental sites."
    protected, markers = protect(source)
    calls = []

    def completion(messages, **options):
        calls.append(options["request_kind"])
        assert "subset" in messages[0]["content"] and "total" in messages[0]["content"]
        assert "41" not in str(messages) and "73" not in str(messages)
        return json.dumps({"translation": "我们保留了 [[V2]] 个实验站点中的 [[V1]] 个。"})

    translator = _translator_with_completion(monkeypatch, completion)
    draft = "我们保留了 [[V1]] 个实验站点中的 [[V2]] 个。"
    assert validate_candidate(translator, source, protected, draft, markers) == (
        "我们保留了 73 个实验站点中的 41 个。"
    )
    assert calls == ["paragraph_repair"]


@pytest.mark.parametrize(
    ("source", "draft"),
    [
        ("The values are 95% and 30%.", "数值分别为[[V2]]和。"),
        ("The gain was 12%.", "若温度 < 0，改善幅度为。"),
        ("The gain was 12%.", "基线为 −2，改善幅度为。"),
        ("The gain was 12%.", "阈值为 0.25，改善幅度为。"),
        ("The gain was 12%.", "第一组提高 12%，第二组没有。"),
        ("We used the GPU.", "我们使用了。"),
        ("A result (Smith et al., 2024).", "一个结果。"),
        ("Only <style id='2'>validation</style> data.", "仅使用验证数据。"),
    ],
)
def test_an_unlocated_value_or_style_is_never_inserted_into_frozen_prose(
    monkeypatch, source, draft
):
    marked, slots = protect(source)
    assert slots
    session = _translator_with_completion(monkeypatch, lambda *_a, **_k: pytest.fail("dispatch"))
    for _ in range(2):
        with pytest.raises(ServiceError) as error:
            restore_model_text(session, draft, marked, slots)
        assert error.value.code == "PROTECTED_CONTENT_MISMATCH"
        assert not session.translations.pairs()


def test_spelled_identifier_keeps_original_punctuation_without_a_paid_edit(monkeypatch):
    source_request, markers = protect("(a) ResNet-50 improves this Bayesian method.")
    candidate = "(a) ResNet-50 改进了这种贝叶斯方法."

    def completion(*_args, **_kwargs):
        pytest.fail("The literal already has an exact source position.")

    translator = _translator_with_completion(monkeypatch, completion)
    translated, protected = restore_model_text(translator, candidate, source_request, markers)

    assert translated == candidate
    assert protected == "(a) [[V1]] 改进了这种贝叶斯方法."


def test_single_paragraph_fallback_uses_the_same_bounded_repair(monkeypatch):
    request_kinds = []

    def completion(messages, *, json_mode=False):
        content = messages[-1]["content"]
        try:
            request = json.loads(content)
        except json.JSONDecodeError:
            markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", content)
            assert len(markers) == 2
            request_kinds.append("paragraph_fallback")
            return f"数值分别为{markers[0]}和。"

        request_kinds.append("paragraph_repair")
        assert json_mode is True
        markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", request["protected_source"])
        return json.dumps(
            {"translation": f"数值分别为{markers[0]}和{markers[1]}。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    translated = translator.do_translate("The values are 95% and 30%.")

    assert request_kinds == ["paragraph_fallback", "paragraph_repair"]
    assert translated == "数值分别为 95% 和 30%。"


def test_empty_repair_for_a_rejected_draft_starts_a_distinct_source_only_request(monkeypatch):
    source = "The evidence remains uncertain and does not establish causality."
    calls = []

    def completion(messages, **options):
        calls.append(options["request_kind"])
        if not options["json_mode"]:
            return source
        request = json.loads(messages[-1]["content"])
        translation = "证据仍不确定，且无法确立因果关系。" if "candidate" not in request else ""
        return json.dumps({"translation": translation}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    translated = translator.do_translate(source)

    assert calls == ["paragraph_fallback", "paragraph_repair", "paragraph_short_line_repair"]
    assert translated == "证据仍不确定，且无法确立因果关系。"


def test_recover_the_missing_predicate_with_its_subject_in_one_revision(monkeypatch):
    from scisvc.translation.paragraphs import validate_candidate

    markers = {"[[V1]]": "{v1}", "[[label_V2]]": "{v2}", "[[sample_V3]]": "{v3}"}
    source = "Model [[V1]] predicts a label [[label_V2]] for each sample [[sample_V3]]."
    candidate = "每个样本[[sample_V3]]有一个标签[[label_V2]]。"
    calls = []

    def complete(messages, **options):
        calls.append(options["request_kind"])
        request = json.loads(messages[-1]["content"])
        assert request["protected_source"] == source
        assert request["missing_markers"] == ["[[V1]]"]
        return json.dumps(
            {"translation": "模型[[V1]]为每个样本[[sample_V3]]预测标签[[label_V2]]。"}
        )

    session = _translator_with_completion(monkeypatch, complete)
    text = validate_candidate(session, restore(source, markers), source, candidate, markers)
    assert text == "模型{v1}为每个样本{v3}预测标签{v2}。"
    assert calls == ["paragraph_repair"]


def test_extra_marker_must_be_retranslated_with_its_clause(monkeypatch):
    from scisvc.translation.paragraphs import validate_candidate

    source = "Without CNN the model outperforms the model with CNN."
    protected, markers = protect(source)
    a, b = markers
    candidate = f"不含 {a} 的不使用 {a} 的模型优于使用 {b} 的模型。"
    calls = []

    def completion(messages, *, request_kind, json_mode=False, **kwargs):
        calls.append(request_kind)
        request = json.loads(messages[-1]["content"])
        assert request["extra_markers"] == [a]
        assert request["candidate"] == candidate
        return json.dumps({"translation": f"不使用 {a} 的模型优于使用 {b} 的模型。"})

    translator = _translator_with_completion(monkeypatch, completion)
    assert validate_candidate(translator, source, protected, candidate, markers) == (
        "不使用 CNN 的模型优于使用 CNN 的模型。"
    )
    assert calls == ["paragraph_repair"]


@pytest.mark.parametrize(
    ("lead", "printed", "separator", "rendered"),
    [
        ("{v7}", "◦", " ", " "),
        ("{v7}<style id='4'>S12</style>", "▪S12", ": ", "："),
        ("{v7}<style id='8'>A4</style>", "•A4", ": ", ": "),
    ],
)
def test_list_glyph_and_styled_label_rebind_once_without_a_model_call(
    monkeypatch, lead, printed, separator, rendered
):
    def unexpected(*args, **kwargs):
        pytest.fail("An exact, anchored copy needs no provider repair")

    session = _translator_with_completion(monkeypatch, unexpected)
    source = lead + separator + "Which method is more reliable?"
    glyphs = {"{v7}": printed[0]}
    marked, markers = protect(source, formulas=glyphs, translate_counts=True)
    draft = printed + rendered + "哪种方法更可靠？"
    text, rebound = restore_model_text(session, draft, marked, markers, formulas=glyphs)
    assert text == lead + rendered + "哪种方法更可靠？"
    assert restore_model_text(session, rebound, marked, markers, formulas=glyphs) == (text, rebound)


def test_a_list_label_cannot_borrow_a_number_glyph_or_punctuation_boundary():
    from scisvc.translation.markers import restore_spelled_identifiers as bind

    source = "[[V1]]: Which method?"
    markers = {"[[V1]]": "{v3}<style id='4'>P9</style>"}
    glyphs = {"{v3}": "•"}
    for draft in ("•P8：哪种方法？", "•P91：哪种方法？", "说明•P9：方法", "•P9，方法", "•P9：•P9"):
        assert bind(draft, source, markers, markers, formulas=glyphs) is None
    for missing in ({}, {"{v3}": "●"}, {"{v3}": "α"}):
        assert bind("•P9：哪种方法？", source, markers, markers, formulas=missing) is None
    assert bind("•P9：哪种方法？", "See " + source, markers, markers, formulas=glyphs) is None


def test_printed_glyphs_and_names_can_be_proven_together_without_another_call(monkeypatch):
    from scisvc.translation.markers import restore_spelled_identifiers as bind

    first, method, symbol, group = ("[[V8]]", "[[V9]]", "[[V10]]", "[[V11]]")
    source = f"{first}: How does {method} use {symbol} in {group}?"
    markers = {
        first: "{v1}<style id='1'>Q8</style>",
        method: "AbCD",
        symbol: "{v2}",
        group: "SU(2)",
    }
    formulas = {"{v1}": "▪", "{v2}": "β"}
    draft = "▪Q8：AbCD 怎样在 SU(2) 中使用β？"
    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    text, protected = restore_model_text(session, draft, source, markers, formulas=formulas)
    assert protected == f"{first}：{method} 怎样在 {group} 中使用{symbol}？"
    assert text == "{v1}<style id='1'>Q8</style>：AbCD 怎样在 SU(2) 中使用{v2}？"
    for old, new in (
        ("▪Q8", "▪Q9"),
        ("AbCD", "AbCD-X"),
        ("SU(2)", "SU(3)"),
        ("β", "ß"),
        ("β", "ββ"),
        ("β", "xβ"),
        ("β", "β₁"),
        ("β", "β 和 β"),
    ):
        assert bind(draft.replace(old, new), source, markers, markers, formulas=formulas) is None
    # A printed variable cannot also be part of another expression in the source.
    more = {**markers, "[[V12]]": "{v3}"}
    assert (
        bind(
            draft + "[[V12]]",
            source + " [[V12]]",
            markers,
            more,
            formulas={**formulas, "{v3}": "1−β"},
        )
        is None
    )


def test_spelled_acronym_is_rebound_without_a_repair_or_punctuation_change(monkeypatch):
    from scisvc.translation.markers import restore_spelled_identifiers

    source, markers = protect("(a) IMDB improves this Bayesian method.")
    candidate = "(a) IMDB 改进了这种贝叶斯方法."

    def completion(*a, **kw):
        pytest.fail("No request is necessary to reproduce an exact source acronym.")

    session = _translator_with_completion(monkeypatch, completion)
    assert restore_model_text(session, candidate, source, markers)[0] == candidate
    for bad in ("IMDB IMDB", "IMDB2", "aIMDB", "[[IMDB]]", "imdb"):
        assert restore_spelled_identifiers(bad, source, markers, markers) is None
    assert restore_spelled_identifiers(candidate, source + " IMDB", markers, markers) is None
    assert (
        restore_spelled_identifiers(candidate, source, markers, {**markers, "[[V2]]": "IMDB"})
        is None
    )


def test_identical_plain_acronyms_restore_in_place_but_counts_and_styles_must_match():
    from scisvc.translation.markers import restore_spelled_identifiers

    source = "The [[V1]] starts, then [[V2]] runs, finally [[V3]] stops."
    tokens = {"[[V1]]": "CPU", "[[V2]]": "CPU", "[[V3]]": "CPU"}
    text = "CPU 启动，然后 [[V2]] 运行，最后 CPU 停止。"
    missing = {k: tokens[k] for k in ("[[V1]]", "[[V3]]")}
    assert restore_spelled_identifiers(text, source, missing, tokens) == (
        "[[V1]] 启动，然后 [[V2]] 运行，最后 [[V3]] 停止。"
    )
    for partial in (text.replace("CPU 启", "启"), text + "CPU", text.replace("CPU 启", "CPU2 启")):
        assert restore_spelled_identifiers(partial, source, missing, tokens) is None
    tagged = {**tokens, "[[V4]]": "<style>CPU</style>"}
    assert restore_spelled_identifiers(text, source, missing, tagged) is None


def test_rebinding_numeric_identifiers_requires_exact_spelling_and_a_heading_anchor():
    from scisvc.translation.markers import restore_spelled_identifiers as bind

    markers = {"[[V2]]": "ML", "[[V3]]": "Model-7B"}
    source = "[[V2]]-Bench scored by [[V3]]."
    assert bind("由 Model-7B 评估 ML-Bench。", source, markers, markers) == (
        "由 [[V3]] 评估 [[V2]]-Bench。"
    )
    assert bind("由 Model-7B2 评估 ML-Bench。", source, markers, markers) is None
    n = {"[[V4]]": "2.3"}
    assert bind("2.3. 结果", "[[V4]]. Results", n, n) == "[[V4]]. 结果"
    assert bind("温度为 2.3。", "Temperature is [[V4]].", n, n) is None


def test_only_a_missing_cue_on_a_unique_marker_id_can_be_rebound(monkeypatch):
    session = _translator_with_completion(monkeypatch, lambda *_: pytest.fail())
    markers = {"[[probability_V1]]": "{v1}", "[[event_V2]]": "{v2}"}
    source = "The probability [[probability_V1]] of the event [[event_V2]]."
    restored, _ = restore_model_text(session, "事件 [[V2]] 的概率为 [[V1]]。", source, markers)
    assert restored == "事件 {v2} 的概率为 {v1}。"
    for candidate in (
        "事件 [[event_V2]] 的概率为 [[event_V1]]。",
        "事件 [[event_V2]] 的概率为 [[V2]]。",
        "事件 [[V3]] 的概率为 [[V1]]。",
    ):
        with pytest.raises(ServiceError):
            restore_model_text(session, candidate, source, markers)


def test_a_dropped_final_bracket_is_recoverable_only_with_the_full_inventory(monkeypatch):
    from scisvc.protection import restore
    from scisvc.translation.markers import normalize_marker_context

    source = "We report [[Score_V13]] on [[V14]] and [[V15]]."
    markers = {"[[Score_V13]]": "4.7", "[[V14]]": "CTX", "[[V15]]": "IDX"}
    draft = "我们在 [[V14] 和 [[V15]] 上报告了 [[Score_V13]。"
    session = _translator_with_completion(monkeypatch, lambda *_: pytest.fail("model call"))
    translated, protected = restore_model_text(session, draft, source, markers)
    assert translated == "我们在 CTX 和 IDX 上报告了 4.7。"
    assert protected == "我们在 [[V14]] 和 [[V15]] 上报告了 [[Score_V13]]。"
    for bad in (
        draft + "[[V14]]",
        draft + "[[V16]",
        draft.replace("[[V14]", ""),
        draft.replace("[[V14]", "[[V15]"),
        draft.replace("[[V14]", "[V14]"),
        draft.replace("[[Score_V13]", "[[Setting_V13]"),
        draft.replace("[[Score_V13]", "[[Score_V1]"),
    ):
        assert normalize_marker_context(bad, source, markers) == bad
        with pytest.raises(ServiceError):
            restore(bad, markers)


@pytest.mark.parametrize(("left", "right"), [("【", "】"), ("［", "］")])
def test_localized_closing_fence_and_real_bracketed_prose_are_distinct(monkeypatch, left, right):
    from scisvc.translation.markers import normalize_marker_context

    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    source = "Support from [[V1]] (grant [[V2]])."
    markers = {"[[V1]]": "NRC", "[[V2]]": "A-2025-2012"}
    draft = f"{left}资助{right}来自[[V1]]（编号：[[V2]{right}）。"
    translated, fixed = restore_model_text(session, draft, source, markers)
    assert translated == f"{left}资助{right}来自NRC（编号：A-2025-2012）。"
    assert fixed == f"{left}资助{right}来自[[V1]]（编号：[[V2]]）。"
    assert normalize_marker_context(fixed, source, markers) == fixed
    balanced = f"来自[[V1]{left}编号：[[V2]{right}。"
    assert restore_model_text(session, balanced, source, markers)[0] == (
        f"来自NRC{left}编号：A-2025-2012{right}。"
    )
    both = f"来自[[V1]{right}（编号：[[V2]{right}）。"
    assert restore_model_text(session, both, source, markers)[0] == "来自NRC（编号：A-2025-2012）。"
    for bad in (both.replace("V2", "V1"), both.replace("V1", "V10"), both + "[[V1]]"):
        assert normalize_marker_context(bad, source, markers) == bad


def test_hyphenated_names_rebind_as_whole_values_and_never_as_substrings(monkeypatch):
    from scisvc.translation.markers import restore_spelled_identifiers as bind

    src, markers = protect("We train QA-NET, DATA and DAT1 with the MS-ENC backbone.")
    candidate = "我们使用 MS-ENC 骨干网络训练 QA-NET、DATA 和 DAT1。"
    assert len(markers) == 4
    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail())
    assert restore_model_text(session, candidate, src, markers)[0] == candidate
    for bad in ["QA-NET-XL", "M-QA-NET", "QA-net", "QA-NET3"]:
        assert bind(candidate.replace("QA-NET", bad), src, markers, markers) is None


def test_cited_compound_rebinds_only_as_the_exact_source_identifier(monkeypatch):
    from scisvc.translation.markers import restore_spelled_identifiers as bind
    from scisvc.translation.roles import readings

    source, slots = protect("We compare QA-Long [7] with QA-Short [8].")
    assert source == "We compare [[V1]] [[V2]] with [[V3]] [[V4]]."
    assert readings(slots, {}) == {"[[V1]]": "QA-Long", "[[V3]]": "QA-Short"}
    draft = "我们比较了 QA-Long [[V2]] 和 QA-Short [[V4]]。"
    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail())
    assert (
        restore_model_text(session, draft, source, slots)[0]
        == "我们比较了 QA-Long [7] 和 QA-Short [8]。"
    )
    missing = {t: v for t, v in slots.items() if t not in draft}
    for bad in ["QA-", "QA-Short", "QA-Long-Mini", "New-QA-Long"]:
        assert bind(draft.replace("QA-Long", bad), source, missing, slots) is None


def test_piece_retry_contains_evidence_for_repeated_subjects_without_relaxing_counts(monkeypatch):
    from scisvc.translation.sentence_repair import translate_piece

    prompts = []

    def complete(messages, **options):
        assert options["request_kind"] == "paragraph_sentence_repair"
        prompts.append(messages)
        if len(prompts) == 1:
            return json.dumps({"translation": "我们使用 [[V4]]，而 [[V4]] 仅有两个步骤。"})
        return json.dumps({"translation": "我们使用 [[V4]]，该方法仅有两个步骤。"})

    session = _translator_with_completion(monkeypatch, complete)
    translated = translate_piece(
        session,
        "We use [[V4]], which requires only two steps.",
        {"[[V4]]": "ABC"},
        neighbours={},
        opening="",
        closing="",
        layout_label="plain text",
        piece_index=0,
        piece_count=2,
    )
    assert len(prompts) == 2
    assert "pronoun" in prompts[1][0]["content"] and "ABC" not in prompts[1][0]["content"]
    assert json.loads(prompts[1][-1]["content"])["extra_markers"] == ["[[V4]]"]
    assert translated == "我们使用 ABC，该方法仅有两个步骤。"


def test_compound_names_leave_no_ambiguous_standalone_copies():
    from scisvc.translation.markers import restore_spelled_identifiers as bind

    names = {"[[V1]]": "QA", "[[V2]]": "QA-NET", "[[V3]]": "NET", "[[V4]]": "QA"}
    source = "[[V1]] and [[V2]] use [[V3]] for [[V4]]."
    draft = "QA-NET 和 QA 都使用 NET 完成 QA。"
    expected = "[[V2]] 和 [[V1]] 都使用 [[V3]] 完成 [[V4]]。"
    assert bind(draft, source, names, names) == expected
    missing = {key: value for key, value in names.items() if key != "[[V2]]"}
    assert bind(draft.replace("QA-NET", "[[V2]]"), source, missing, names) == expected
    for bad in ("QA-NET-XL", "QA-Net", "QA-NET NET", "[[V1]]-NET", "QA 和 NET"):
        assert bind(draft.replace("QA-NET", bad), source, names, names) is None
    for bad in ("QA-NET 和 QA 完成 QA。", "QA-NET 和 NET 完成 QA。"):
        assert bind(bad, source, names, names) is None
    styled = {**names, "[[V2]]": "<style id='1'>QA-NET</style>"}
    assert bind(draft.replace("QA-NET", "[[V2]]"), source, missing, styled) is None
    short = {"[[V1]]": "QA"}
    assert bind("QA-Ben。", "[[V1]]-Bench.", short, short) is None


def test_rebinding_compound_stems_requires_both_original_edges_even_after_reordering():
    from scisvc.translation.markers import restore_spelled_identifiers as bind

    source, names = protect("We train Coastal-BaseNET, BaseNET and Salt-BaseNET-Large.")
    assert list(names.values()) == ["BaseNET"] * 3
    draft = "我们训练了Salt-BaseNET-Large模型、BaseNET和Coastal-BaseNET。"
    rebound = bind(draft, source, names, names)
    assert rebound == "我们训练了Salt-[[V3]]-Large模型、[[V2]]和Coastal-[[V1]]。"
    assert restore(rebound, names) == draft
    for invalid in (
        "BaseNET",
        "BaseNET-Large",
        "Salt-BaseNET",
        "Coastal-BaseNET",
        "Salt-BaseNET-Larger",
        "New-Salt-BaseNET-Large",
        "Salt-BaseNET-Large-X",
    ):
        assert bind(draft.replace("Salt-BaseNET-Large", invalid), source, names, names) is None


@pytest.mark.parametrize(
    "reply",
    [
        "研究人员在7个城市调查了32所学校。",
        "研究人员在32个城市调查了7所学校。",
        "研究人员在7个城市调查了学校。",
        "研究人员在7个城市调查了32所学校和32所高校。",
        "研究人员在7个城市调查了32%的学校。",
        "研究人员在7个城市调查了[32]所学校。",
        "研究人员在7个城市调查了32所学校。A7",
        "研究人员在7个城市调查了32B所学校。",
        "研究人员在7个城市调查了[[V2]]所学校。",
        "研究人员在7个城市调查了学校。32。",
    ],
)
def test_missing_prose_count_uses_the_last_attempt_with_exact_numbers(monkeypatch, reply):
    from scisvc.translation.sentence_repair import translate_piece

    requests = []

    def complete(messages, **opts):
        assert opts["request_kind"] == "paragraph_sentence_repair"
        data = json.loads(messages[-1]["content"])
        requests.append(data)
        if len(requests) == 1:
            return json.dumps({"translation": "研究人员在城市中调查了[[V2]]所学校。"})
        assert "32" not in messages[0]["content"]
        return json.dumps({"translation": reply})

    session = _translator_with_completion(monkeypatch, complete)
    source = "Researchers visited [[V3]] cities and surveyed [[V2]] schools."
    # The input dictionary can have a different order from the printed sentence.
    text = translate_piece(
        session,
        source,
        {"[[V2]]": "32", "[[V3]]": "7"},
        neighbours={"before": "Surveys ran locally."},
        opening="",
        closing="",
        layout_label="plain text",
        piece_index=1,
        piece_count=2,
    )
    assert len(requests) == 2
    assert requests[0]["protected_source"] == source
    assert (
        requests[1]["protected_source"] == "Researchers visited 7 cities and surveyed 32 schools."
    )
    assert requests[1]["expected_markers"] == []
    assert requests[1]["paragraph_context"] == requests[0]["paragraph_context"]
    assert text == (reply if reply == "研究人员在7个城市调查了32所学校。" else None)


@pytest.mark.parametrize("first", ["我们用FFT评估了流域。", "我们评估了[[V7]]个流域。"])
@pytest.mark.parametrize(
    "answer",
    [
        "我们用FFT评估了7个流域。",
        "我们用Fft评估了7个流域。",
        "我们用[[FFT]]评估了7个流域。",
        "我们用FFT和FFT评估了7个流域。",
        "我们用FFT评估了6个流域。",
        "我们评估了7个流域。",
    ],
)
def test_count_retry_rechecks_every_acronym_and_count(monkeypatch, first, answer):
    from scisvc.translation.sentence_repair import translate_piece

    requests = []

    def complete(messages, **opts):
        requests.append(json.loads(messages[-1]["content"]))
        assert "FFT" not in messages[0]["content"]
        return json.dumps({"translation": first if len(requests) == 1 else answer})

    session = _translator_with_completion(monkeypatch, complete)
    result = translate_piece(
        session,
        "We evaluated [[V7]] watersheds using [[V1]].",
        {"[[V1]]": "FFT", "[[V7]]": "7"},
        neighbours={},
        opening="",
        closing="",
        layout_label="plain text",
        piece_index=1,
        piece_count=2,
    )
    assert len(requests) == 2
    assert requests[1]["protected_source"] == "We evaluated 7 watersheds using FFT."
    assert requests[1]["expected_markers"] == []
    assert result == (answer if answer == "我们用FFT评估了7个流域。" else None)


def test_count_retry_never_opens_opaque_or_mixed_content():
    from scisvc.translation.markers import Prose
    from scisvc.translation.sentence_repair import _printable_counts

    for text, markers in (
        ("Test [[V2]] examples.", {"[[V2]]": "2023"}),
        ("Test [[V2]] examples.", {"[[V2]]": "7%"}),
        ("Test [[source_V2]] examples.", {"[[source_V2]]": "7"}),
        ("Test [[V2]] examples with [[V3]].", {"[[V2]]": "7", "[[V3]]": "{v1}"}),
        ("Test [[V2]] examples from part 2.", {"[[V2]]": "7"}),
        ("Test [[V2]] examples [[V3]].", {"[[V2]]": "7", "[[V3]]": "[3]"}),
        ("Test [[V2]] examples with [[V3]].", {"[[V2]]": "7", "[[V3]]": "GPU-2"}),
        ("Test [[V2]] examples with [[V3]].", {"[[V2]]": "7", "[[V3]]": "ID-"}),
        ("Test [[V2]] examples with [[Role_V3]].", {"[[V2]]": "7", "[[Role_V3]]": "CPU"}),
        ("Test [[V3]].", {"[[V3]]": "CPU"}),
    ):
        assert not _printable_counts(Prose(text, markers))


def test_piece_retry_reports_the_slots_missing_from_the_first_translation(monkeypatch):
    from scisvc.translation.sentence_repair import translate_piece

    requests = []

    def complete(messages, **opts):
        data = json.loads(messages[-1]["content"])
        assert opts["request_kind"] == "paragraph_sentence_repair"
        requests.append(data)
        if len(requests) == 1:
            return json.dumps({"translation": "我们通过 [[input_V3]] 预测目标。"})
        return json.dumps({"translation": "我们通过输入 [[input_V3]] 预测目标 [[target_V8]]。"})

    session = _translator_with_completion(monkeypatch, complete)
    text = translate_piece(
        session,
        "We predict the target [[target_V8]] from input [[input_V3]].",
        {"[[target_V8]]": "{v2}", "[[input_V3]]": "{v4}"},
        neighbours={},
        opening="",
        closing="",
        layout_label="plain text",
        piece_index=0,
        piece_count=2,
        formulas={"{v2}": "y", "{v4}": "x"},
    )
    assert "omitted_markers" not in requests[0]
    assert requests[1]["omitted_markers"] == ["[[target_V8]]"]
    assert text == "我们通过输入 {v4} 预测目标 {v2}。"


def test_literal_variable_regains_its_own_pdf_glyph_only_with_identical_anchors(monkeypatch):
    from scisvc.translation.markers import restore_spelled_identifiers

    token = "[[size_V3]]"
    slot = "</style>{v4}<style id='5'>"
    source = f"The batch size ({token}) affects convergence."
    markers = {token: slot}
    formulas = {"{v4}": "β"}
    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail())
    candidate = "收敛情况取决于批大小（β）。"
    text, protected = restore_model_text(session, candidate, source, markers, formulas=formulas)
    assert protected == candidate.replace("β", token)
    assert text == candidate.replace("β", slot)
    for wrong in ["（ß）", "（β²）", "β", "（β）和（β）", "（α）", "[β]"]:
        assert (
            restore_spelled_identifiers(wrong, source, markers, markers, formulas=formulas) is None
        )
    for other in [source.replace("(", ""), source + " At β = 1."]:
        assert (
            restore_spelled_identifiers(candidate, other, markers, markers, formulas=formulas)
            is None
        )
    assert (
        restore_spelled_identifiers(
            candidate,
            source,
            markers,
            {**markers, "[[V6]]": "{v7}"},
            formulas={**formulas, "{v7}": "2β"},
        )
        is None
    )


def test_literal_example_spelling_keeps_its_layout_after_reordering():
    from scisvc.translation.markers import restore_spelled_identifiers
    from scisvc.translation.roles import label_expressions, readings

    data = {
        "[[V1]]": "</style>{v2}<style id='5'>",
        "[[V2]]": "</style><style id='8'>bank</style><style id='9'>",
    }
    source, markers = label_expressions("frequency [[V1]] of the word [[V2]]", data)
    score, specimen = markers
    assert score == "[[frequency_V1]]" and specimen == "[[word_V2]]"
    assert readings(markers, {"{v2}": "f"}) == {score: "f", specimen: "bank"}
    missing = {specimen: markers[specimen]}
    assert (
        restore_spelled_identifiers(f'单词 "bank" 的频率为{score}', source, missing, markers)
        == f'单词 "{specimen}" 的频率为{score}'
    )
    for candidate in ["banker", "bank bank", "Bank", "bank-card"]:
        assert restore_spelled_identifiers(candidate, source, missing, markers) is None
    assert (
        restore_spelled_identifiers(f"bank {score}", source + " or bank", missing, markers) is None
    )


def test_first_styled_abbreviation_has_a_distinct_position_from_its_body_copy(monkeypatch):
    source = "<style id='2'>ABC.</style><style id='3'> We train ABC jointly.</style>"
    marked, markers = protect(source)
    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    for draft in (
        "ABC。[[V2]]我们联合训练ABC。[[V4]]",
        "ABC.[[V2]]我们联合训练 [[V3]]。[[V4]]",
    ):
        text, candidate = restore_model_text(session, draft, marked, markers)
        assert candidate.startswith("[[V1]]")
        assert candidate.count("[[V3]]") == 1
        assert text.startswith("<style id='2'>ABC") and text.endswith("。</style>")
        assert text.count("ABC") == 2


def test_abbreviation_rebinding_cannot_guess_the_heading_or_drop_a_citation():
    from scisvc.translation.markers import restore_spelled_identifiers as bind

    source = "<style id='2'>ABC.</style><style id='3'> We train ABC jointly.</style>"
    marked, markers = protect(source)
    for draft in (
        "ABC。我们联合训练ABC。[[V4]]",
        "ABC。[[V2]]我们联合训练ABC并比较ABC。[[V4]]",
        "ABC。[[V2]]我们联合训练ABC-2。[[V4]]",
        "ABC。[[V2]]我们联合训练。[[V4]]",
        "ABC-2。[[V2]]我们联合训练ABC。[[V4]]",
    ):
        missing = {k: v for k, v in markers.items() if k not in draft}
        assert bind(draft, marked, missing, markers) is None
    citation = {**markers, "[[V5]]": "(Doe et al., 2024)"}
    draft = "ABC。[[V2]]我们联合训练ABC。[[V4]]"
    missing = {k: v for k, v in citation.items() if k not in draft}
    assert bind(draft, marked + " [[V5]]", missing, citation) is None


@pytest.mark.parametrize(("opening", "closing"), [("(", ")"), ("（", "）"), ("【", "】")])
@pytest.mark.parametrize("missing", [(2,), (3,), (2, 3)])
def test_restore_style_edges_only_at_matching_named_formula_anchors(
    monkeypatch, opening, closing, missing
):
    from scisvc.quality.rich_text import fit_formula_styles

    left, right = ("[", "]") if opening == "【" else ("(", ")")
    source = f"Use [[V1]]-regular [[V2]]{left}with a [[V3]]Gaussian kernel of width [[V4]]{right}."
    markers = {
        "[[V1]]": "{v1}<style id='2'>",
        "[[V2]]": "</style>",
        "[[V3]]": "<style id='4'>",
        "[[V4]]": "</style>{v5}",
    }
    full = f"使用[[V1]]正则[[V2]]{opening}具有宽度为[[V4]]的[[V3]]Gaussian核{closing}。"
    draft = full
    for index in missing:
        draft = draft.replace(f"[[V{index}]]", "")
    session = _translator_with_completion(
        monkeypatch, lambda *args, **kw: pytest.fail("model call")
    )
    restored, fixed = restore_model_text(session, draft, source, markers)
    assert fixed == full
    raw = restore(source, markers)
    translated = fit_formula_styles(raw, restored)
    assert translated == (
        f"使用{{v1}}<style id='2'>正则</style>{opening}具有宽度为{{v5}}的"
        f"<style id='4'>Gaussian核</style>{closing}。"
    )
    validate_paragraph(raw, translated, layout_label="plain text")
    assert restore_model_text(session, full, source, markers) == (restored, fixed)


@pytest.mark.parametrize(
    "candidate",
    [
        "使用[[V1]]正则（宽度为[[V4]]的核）。",
        "使用[[V1]]正则（宽度为[[V4]]的Kernelized核）。",
        "使用[[V1]]正则（宽度为[[V4]]的Kernel-Net核）。",
        "使用[[V1]]正则（宽度为[[V4]]的Kernel 核和 Kernel 模型）。",
        "使用[[V1]]正则（宽度为[[V4]]的Kernel核】。",
        "使用[[V1]]正则【宽度为[[V4]]的Kernel核】。",
        "使用[[V1]]正则（宽度为[[V4]]。另一个Kernel核）。",
        "使用[[V1]]正则（宽度为[[V4]]）的Kernel核。",
        "使用[[V1]]正则（Kernel核）且宽度为[[V4]]。",
        "使用（宽度为[[V4]]的Kernel核）和[[V1]]正则。",
        "使用[[V1]]正则。另见（宽度为[[V4]]的Kernel核）。",
        "使用[[V1]]（宽度为[[V4]]的Kernel核）。",
        "使用[[V1]]正则（宽度为[[V4]]的Kernel核）和[[V4]]。",
    ],
)
def test_unmatched_style_anchor_keeps_strict_marker_recovery(candidate):
    source = "Use [[V1]]-regular [[V2]](with a [[V3]]Kernel of width [[V4]])."
    markers = {
        "[[V1]]": "{v1}<style id='2'>",
        "[[V2]]": "</style>",
        "[[V3]]": "<style id='4'>",
        "[[V4]]": "</style>{v5}",
    }
    missing = {m: v for m, v in markers.items() if m not in candidate}
    assert restore_boundary_styles(candidate, source, missing, markers) is None


def test_unique_printed_identifier_can_recover_its_pdf_slot_without_guessing(monkeypatch):
    from scisvc.translation.markers import restore_spelled_identifiers

    token, slot = "[[metric_V2]]", "{v4}"
    markers = {token: slot}
    source = f"We compute {token} for each trial."
    formulas = {slot: "MeanSNR"}
    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail())
    for text in ("逐次计算MeanSNR。", "每次都计算 MeanSNR。"):
        result, draft = restore_model_text(session, text, source, markers, formulas=formulas)
        assert result == text.replace("MeanSNR", slot)
        assert draft == text.replace("MeanSNR", token)
    for text in (
        "计算 SNR。",
        "另一项 MeanSNR²。",
        "计算MeanSNR-2。",
        "计算MeanSNR(x)。",
        "MeanSNR 与 MeanSNR。",
        "计算[[MeanSNR]]。",
        "计算MeanSNRα。",
    ):
        assert (
            restore_spelled_identifiers(text, source, markers, markers, formulas=formulas) is None
        )
    for other in ("MeanSNR", "2MeanSNR", "{v5}"):
        assert (
            restore_spelled_identifiers(
                "仅计算MeanSNR。",
                source + " See [[V3]].",
                markers,
                {**markers, "[[V3]]": other},
                formulas={**formulas, "{v5}": "(MeanSNR)"},
            )
            is None
        )


@pytest.mark.parametrize("metric", ["MAP@7", "Hit@5/10", "R@1:5"])
def test_spelled_metrics_require_a_complete_matching_cutoff_and_each_name(monkeypatch, metric):
    from scisvc.translation.markers import restore_spelled_identifiers as bind

    session = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    original = f"We report {metric} for River-NET and LAB3."
    source, slots = protect(original)
    assert slots == {"[[V1]]": metric, "[[V2]]": "NET", "[[V3]]": "LAB3"}
    answer = f"我们报告了 River-NET 和 LAB3 的 {metric}。"
    text, rebound = restore_model_text(session, answer, source, slots)
    assert text == answer and rebound == "我们报告了 River-[[V2]] 和 [[V3]] 的 [[V1]]。"
    for other in (
        metric.lower(),
        metric + "2",
        metric + "/20",
        metric + ":3",
        metric + ".5",
        "/" + metric,
        "e" + metric,
        "[[" + metric + "]]",
        metric + " 和 " + metric,
    ):
        assert bind(answer.replace(metric, other), source, slots, slots) is None
    assert bind(answer.replace("River-NET", "NET"), source, slots, slots) is None


def test_translated_modifier_requires_the_exact_whole_term_and_unambiguous_id(monkeypatch):
    session = _translator_with_completion(
        monkeypatch, lambda *_a, **_k: pytest.fail("unexpected call")
    )
    text, names = protect("We measured energy consumption on Desktop-TPU.")
    assert list(names.values()) == ["TPU"]
    approved = {"src": "Desktop-TPU", "tgt": "桌面端 TPU"}
    candidate = "我们测量了桌面端 TPU 的能耗。"
    session.terminology._terms = [approved]
    restored, bound = restore_model_text(session, candidate, text, names)
    assert restored == candidate
    assert bound == candidate.replace("TPU", "[[V1]]")
    assert restore_model_text(session, bound, text, names) == (restored, bound)
    for terms, draft in [
        ([], candidate),
        ([approved], candidate.replace("桌面端", "移动端")),
        ([approved], candidate.replace("TPU", "TPU-XL")),
        ([approved], candidate.replace("TPU", "TPU TPU")),
        ([dict(approved, tgt="TPU")], candidate),
        ([dict(approved, src="Mobile-TPU")], candidate),
        ([approved, dict(approved, tgt="台式 TPU")], candidate),
    ]:
        session.terminology._terms = terms
        with pytest.raises(ServiceError) as failure:
            restore_model_text(session, draft, text, names)
        assert failure.value.code == "PROTECTED_CONTENT_MISMATCH"
