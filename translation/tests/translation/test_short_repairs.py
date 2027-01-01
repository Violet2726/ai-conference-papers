import json
import re

import pytest

from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.translation.recovery import repair_translation
from scisvc.translation.routing import RowContext
from tests.translation.support import _translator_with_completion


def test_repair_names_added_and_missing_values(monkeypatch):
    # A candidate that enumerates a list with a "1" the source never
    # contained, or completes a fragment with an identifier from
    # memory, failed repair and sentence decomposition identically
    # because the repair prompt never named the added value. Added
    # values are the candidate's own text and are named; missing
    # values are counted without listing what hides behind markers.
    systems = []
    requests = []

    def completion(messages, *, json_mode=False):
        systems.append(messages[0]["content"])
        requests.append(json.loads(messages[-1]["content"]))
        return json.dumps({"translation": "我们测量该方法的准确率。"}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    repair_translation(
        translator,
        "We measure the accuracy of the method.",
        "1. 我们测量该方法的准确率 arXiv:1810.04805。",
        {},
        validation_details={
            "unexpected_numeric_tokens": {"1": 1},
            "unexpected_identifiers": {"arXiv:1810.04805": 1},
            "missing_numeric_tokens": {"95": 1},
        },
    )
    assert "arXiv:1810.04805" not in systems[0]
    assert requests[0]["added_values"] == ["1", "arXiv:1810.04805"]
    assert "drops 1 value(s)" in systems[0]
    assert "95" not in systems[0]


def test_language_mismatch_repair_names_the_echo(monkeypatch):
    # An echoed paragraph (all-capital typesetting, words glued by
    # extraction) previously reached repair with no named cause, so
    # the repair could echo again and sentence decomposition then
    # failed on the same piece. The mismatch is now named in the
    # validation details and in the repair prompt.
    source = "We train the model with thebatchsize described in the appendix."
    with pytest.raises(ServiceError) as error:
        validate_paragraph(source, source, layout_label="plain text", required=True)
    assert error.value.code == "MODEL_LANGUAGE_MISMATCH"
    assert error.value.details == {"language_mismatch": True}

    systems = []

    def completion(messages, *, json_mode=False):
        systems.append(messages[0]["content"])
        return json.dumps(
            {"translation": "我们使用附录中所述的批大小训练该模型。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    repaired = repair_translation(
        translator, source, source, {}, validation_details={"language_mismatch": True}
    )
    assert "批大小" in repaired
    assert "left the source untranslated" in systems[0]
    assert "glued together by extraction" in systems[0]


def test_short_untranslated_fragment_enters_bounded_repair_flow(monkeypatch):
    request_kinds = []

    def completion(messages, *, json_mode=False):
        content = messages[-1]["content"]
        if not json_mode:
            markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", content)
            assert len(markers) == 2
            request_kinds.append("paragraph_fallback")
            return f"该概率为 {markers[0]} versus {markers[1]}。"
        request = json.loads(content)
        markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", request["protected_source"])
        request_kinds.append("paragraph_repair")
        assert len(markers) == 2
        assert "versus" not in messages[0]["content"]
        assert "versus" in request["untranslated_fragments"]
        assert "A protected marker or adjacent identifier" in messages[0]["content"]
        return json.dumps(
            {"translation": f"该概率为 {markers[0]} 与 {markers[1]}。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    translated = translator.do_translate("The chance is .10 versus .20.")

    assert request_kinds == ["paragraph_fallback", "paragraph_repair"]
    assert translated == "该概率为 .10 与 .20。"


def test_untranslated_camelcase_fragment_enters_generic_repair_flow(monkeypatch):
    request_kinds = []

    def completion(messages, *, json_mode=False):
        content = messages[-1]["content"]
        if not json_mode:
            markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", content)
            assert len(markers) == 1
            request_kinds.append("paragraph_fallback")
            return f"{markers[0]} 监督式 RankCutoff"
        request = json.loads(content)
        markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", request["protected_source"])
        assert len(markers) == 1
        # No sample-specific gloss: the generic fragment instruction names
        # the untranslated fragment and requires translating it in context.
        assert "rankcutoff" in request["untranslated_fragments"]
        assert "rankcutoff" not in messages[0]["content"]
        assert "RankCutoff means" not in messages[0]["content"]
        request_kinds.append("paragraph_repair")
        return json.dumps({"translation": f"{markers[0]} 监督式排序截断"}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    translated = translator.do_translate("3.3 Supervised Rank Cutoff")

    assert request_kinds == ["paragraph_fallback", "paragraph_repair"]
    assert translated == "3.3 监督式排序截断"


def test_short_heading_echo_gets_bounded_second_repair_without_candidate(monkeypatch):
    requests = []

    def completion(messages, *, json_mode=False):
        requests.append((json_mode, messages))
        if not json_mode:
            return "Scope of the converse."
        if len(requests) == 2:
            return json.dumps({"translation": "Scope of the converse."})
        return json.dumps({"translation": "逆命题的适用范围。"}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    translated = translator.do_translate("Scope of the converse.")

    assert translated == "逆命题的适用范围。"
    assert len(requests) == 3
    third_request = json.loads(requests[2][1][-1]["content"])
    assert "candidate" not in third_request
    assert "must contain Han characters" in requests[2][1][0]["content"]


def test_short_heading_triple_echo_still_fails_closed(monkeypatch):
    calls = 0

    def completion(messages, *, json_mode=False):
        nonlocal calls
        calls += 1
        if not json_mode:
            return "Scope of the converse."
        return json.dumps({"translation": "Scope of the converse."})

    translator = _translator_with_completion(monkeypatch, completion)
    with pytest.raises(ServiceError) as error:
        translator.do_translate("Scope of the converse.")

    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert calls == 3


@pytest.mark.parametrize("success", [True, False])
def test_empty_row_and_blank_repair_reach_the_short_line_stage_once(monkeypatch, success):
    from scisvc.translation.paragraphs import validate_candidate

    source = "Each pair of indices represents the preference pair."
    requests = []

    def completion(messages, **options):
        assert options["json_mode"]
        requests.append(options["request_kind"])
        request = json.loads(messages[-1]["content"])
        assert request["protected_source"] == source
        if requests[-1] == "paragraph_short_line_repair":
            assert "candidate" not in request
            if success:
                return json.dumps({"translation": "每一对索引代表一个偏好对。"}, ensure_ascii=False)
        return json.dumps({"translation": "  "})

    translator = _translator_with_completion(monkeypatch, completion)
    if success:
        assert validate_candidate(translator, source, source, "", {}) == (
            "每一对索引代表一个偏好对。"
        )
    else:
        with pytest.raises(ServiceError) as err:
            validate_candidate(translator, source, source, "", {})
        assert err.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert requests == ["paragraph_repair", "paragraph_short_line_repair"]


def test_long_paragraph_language_mismatch_skips_short_line_repair(monkeypatch):
    source = (
        "The proposed method improves the estimation accuracy under "
        "distribution shift in every evaluated setting"
    )
    assert len(source) > 80
    calls = 0

    def completion(messages, *, json_mode=False):
        nonlocal calls
        calls += 1
        if not json_mode:
            return source
        return json.dumps({"translation": source})

    translator = _translator_with_completion(monkeypatch, completion)
    with pytest.raises(ServiceError) as error:
        translator.do_translate(source)

    assert error.value.code == "MODEL_LANGUAGE_MISMATCH"
    assert calls == 2


def test_split_residual_fragment_reaches_translation_fallback(monkeypatch):
    calls = []

    def completion(_messages, *, json_mode=False):
        calls.append(json_mode)
        return "在。"

    translator = _translator_with_completion(monkeypatch, completion)
    translated = translator.do_translate("a t")

    assert translated == "在。"
    assert calls == [False]


def test_incomplete_fallback_preserves_the_markers_in_the_targeted_repair(monkeypatch):
    source = "F.2. GDRO with χ2- divergence"
    calls = []

    def completion(messages, **options):
        calls.append(options["request_kind"])
        if not options["json_mode"]:
            return "[[V1]]"
        request = json.loads(messages[-1]["content"])
        markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", request["protected_source"])
        assert len(markers) == 3
        assert request["missing_markers"] == markers[1:]
        return json.dumps({"translation": f"{markers[0]} {markers[1]} 与 χ{markers[2]} 散度"})

    translator = _translator_with_completion(monkeypatch, completion)
    translator._batch_rows[source] = RowContext("fallback_line")
    translated = translator.do_translate(source)

    assert calls == ["paragraph_fallback", "paragraph_repair"]
    assert translated == "F.2. GDRO 与 χ2 散度"


def test_partial_translation_of_split_word_gets_whole_row_repair(monkeypatch):
    calls = []
    repair_prompts = []

    def completion(messages, *, json_mode=False):
        calls.append(json_mode)
        if not json_mode:
            return "一个 t"
        repair_prompts.append(messages[0]["content"])
        return json.dumps({"translation": "在"}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    translated = translator.do_translate("a t")

    assert translated == "在"
    assert calls == [False, True]
    assert "two layout-split glyphs" in repair_prompts[0]


@pytest.mark.parametrize(
    ("source", "draft"),
    [
        ("Read {field_name} in this record.", "读取记录中的 {wrong_name}。"),
        ("Measure Hits@10 on both tasks.", "在两个任务上衡量 Errors@10。"),
    ],
)
def test_count_only_identifier_errors_can_reach_both_repair_paths(monkeypatch, source, draft):
    from scisvc.inspection.completeness import review_reason
    from scisvc.quality.numbers import _validate_preserved_numbers
    from scisvc.translation.pieces import _piece_failure_feedback

    with pytest.raises(ServiceError) as failure:
        _validate_preserved_numbers(source, draft)
    error = failure.value
    assert review_reason(error.code, error.details, True) == "identifier_fidelity"
    assert all(type(value) is int for value in error.details.values())
    feedback = _piece_failure_feedback(error)
    assert "dropped 1 value" in feedback and "identifier" in feedback
    prompts = []

    def complete(messages, **kwargs):
        prompts.append(messages)
        return '{"translation": "保留 [[V1]]。"}'

    translator = _translator_with_completion(monkeypatch, complete)
    result = repair_translation(
        translator, "Keep [[V1]].", "原候选", {"[[V1]]": "NAME"}, validation_details=error.details
    )
    assert result == "保留 [[V1]]。" and len(prompts) == 1
    system = prompts[0][0]["content"]
    assert "drops 1 value" in system and "identifier" in system
    for raw in ("wrong_name", "field_name", "Errors", "Hits"):
        assert raw not in feedback and raw not in system
