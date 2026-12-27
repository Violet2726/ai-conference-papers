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

    def completion(messages, *, json_mode=False):
        systems.append(messages[0]["content"])
        return json.dumps({"translation": "我们测量该方法的准确率。"}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    try:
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
    finally:
        translator.gateway.close()
    assert "adds values that are not in the source: 1, arXiv:1810.04805" in systems[0]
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
    try:
        repaired = repair_translation(
            translator, source, source, {}, validation_details={"language_mismatch": True}
        )
    finally:
        translator.gateway.close()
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
        assert "versus" in messages[0]["content"]
        assert "A protected marker or adjacent identifier" in messages[0]["content"]
        return json.dumps(
            {"translation": f"该概率为 {markers[0]} 与 {markers[1]}。"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translated = translator.do_translate("The chance is .10 versus .20.")
    finally:
        translator.gateway.close()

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
        assert "rankcutoff" in messages[0]["content"]
        assert "RankCutoff means" not in messages[0]["content"]
        request_kinds.append("paragraph_repair")
        return json.dumps({"translation": f"{markers[0]} 监督式排序截断"}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    translator.terminology._terms = []
    try:
        translated = translator.do_translate("3.3 Supervised Rank Cutoff")
    finally:
        translator.gateway.close()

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
    translator.terminology._terms = []
    try:
        translated = translator.do_translate("Scope of the converse.")
    finally:
        translator.gateway.close()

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
    translator.terminology._terms = []
    try:
        with pytest.raises(ServiceError) as error:
            translator.do_translate("Scope of the converse.")
    finally:
        translator.gateway.close()

    assert error.value.code == "MODEL_OUTPUT_INCOMPLETE"
    assert calls == 3


def test_short_line_empty_returns_get_bounded_second_repair(monkeypatch):
    # A readable fragment the model keeps answering with nothing (a
    # docstring line inside a code listing) is the same class as an
    # echoed short heading: one bounded repair without the candidate,
    # then fail closed. Empty batch + empty repair (+ its empty retry)
    # must not skip the short-line stage.
    requests = []

    def completion(messages, *, json_mode=False):
        requests.append(json_mode)
        if not json_mode:
            return ""
        if len(requests) <= 3:
            return json.dumps({"translation": ""})
        return json.dumps({"translation": "每一对索引代表一个偏好对。"}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    translator.terminology._terms = []
    try:
        translated = translator.do_translate("Each pair of indices represents the preference pair.")
    finally:
        translator.gateway.close()

    assert translated == "每一对索引代表一个偏好对。"
    assert requests == [False, False, True, True]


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
    translator.terminology._terms = []
    try:
        with pytest.raises(ServiceError) as error:
            translator.do_translate(source)
    finally:
        translator.gateway.close()

    assert error.value.code == "MODEL_LANGUAGE_MISMATCH"
    assert calls == 2


def test_split_residual_fragment_reaches_translation_fallback(monkeypatch):
    calls = []

    def completion(_messages, *, json_mode=False):
        calls.append(json_mode)
        return "在。"

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translated = translator.do_translate("a t")
    finally:
        translator.gateway.close()

    assert translated == "在。"
    assert calls == [False]


def test_empty_paragraph_fallback_retries_the_same_row_once(monkeypatch):
    source = "F.2. GDRO with χ2- divergence"
    calls = 0

    def completion(messages, *, json_mode=False):
        nonlocal calls
        assert json_mode is False
        calls += 1
        if calls == 1:
            return ""
        markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", messages[-1]["content"])
        assert len(markers) == 3
        return f"{markers[0]} {markers[1]} 与 χ{markers[2]} 散度"

    translator = _translator_with_completion(monkeypatch, completion)
    translator._batch_rows[source] = RowContext("fallback_line")
    try:
        translated = translator.do_translate(source)
    finally:
        translator.gateway.close()

    assert calls == 2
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
    try:
        translated = translator.do_translate("a t")
    finally:
        translator.gateway.close()

    assert translated == "在"
    assert calls == [False, True]
    assert "two layout-split glyphs" in repair_prompts[0]
