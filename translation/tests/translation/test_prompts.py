import json
from unittest.mock import Mock

import pytest
from scripts.test_support import LocalOpenAIModel

from scisvc.channel import Completions, Counters
from scisvc.errors import ServiceError
from scisvc.provider.budget import CompletionUsage
from scisvc.translation.translator import BoundedOpenAITranslator
from tests.translation.support import _translator_with_completion


def test_local_reference_fixture_keeps_split_formula_markers_in_source_order():
    model = LocalOpenAIModel()
    markers = [f"[[V{index + 1}]]" for index in range(8)]
    source = (
        f"The observed rate is {markers[0]} at {markers[1]} {markers[2]}. "
        f"The objective is ${markers[3]}{markers[4]}{{total}}{markers[5]}.{markers[6]}$ "
        f"and the cited baseline is{markers[7]}."
    )
    try:
        translated = model._reference_translation(source)
    finally:
        model.close()

    assert all(marker in translated for marker in markers)
    assert [translated.index(marker) for marker in markers] == sorted(
        translated.index(marker) for marker in markers
    )


def test_document_keyword_rows_uses_the_field_heading_as_context():
    from scisvc.classification.annotations import keyword_row_key
    from scisvc.translation.document import _document_keyword_rows

    source = (
        "Large Language Models, In-Context Learning, Ranking Models, Query Performance Prediction"
    )
    babeldoc_row = (
        "Large Language Models, In-Context Learning, Ranking Models, Query PerformancePrediction"
    )

    blocks = [
        (52.0, 537.0, 110.0, 548.0, "KEYWORDS", 0, 0),
        (53.0, 552.0, 295.0, 572.0, source, 0, 0),
    ]
    keyword_rows = _document_keyword_rows([(750, blocks)])
    assert keyword_rows == {keyword_row_key(source)}
    assert keyword_row_key(babeldoc_row) in keyword_rows
    assert not _document_keyword_rows([(750, [blocks[1]])])


def test_keyword_list_is_translated_instead_of_retained_as_author_names(monkeypatch):
    source = (
        "Large Language Models, In-Context Learning, Ranking Models, Query PerformancePrediction"
    )
    calls = []

    def completion(messages, *, json_mode=False):
        calls.append(json_mode)
        if not json_mode:
            assert "paper keyword list" in messages[0]["content"]
            return "large language models, in-context learning, ranking models, 查询性能预测"
        assert (
            "keyword list still contains untranslated descriptive phrases" in messages[0]["content"]
        )
        return json.dumps(
            {"translation": "大型语言模型、上下文学习、排序模型、查询性能预测"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    from scisvc.classification.annotations import keyword_row_key

    translator.keyword_rows = {
        keyword_row_key(
            "Large Language Models, In-Context Learning, "
            "Ranking Models, Query Performance Prediction"
        )
    }
    translated = translator.do_translate(source)

    assert calls == [False, True]
    assert translated == "大型语言模型、上下文学习、排序模型、查询性能预测"


def test_babeldoc_counters_add_each_request_once():
    channel = Mock(spec=Completions)
    channel.complete.side_effect = [("first", Counters(17, 4)), ("second", Counters(5, 9))]
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", channel)
    translator._completion([{"role": "user", "content": "First paragraph."}])
    translator._completion([{"role": "user", "content": "Second paragraph."}])
    assert translator.prompt_token_count.value == 22
    assert translator.completion_token_count.value == 13
    assert translator.token_count.value == 35


@pytest.mark.parametrize("short_line", [True, False])
@pytest.mark.parametrize(
    "code",
    [
        "PROVIDER_TIMEOUT",
        "TASK_TIMEOUT",
        "TASK_CANCELLED",
        "MODEL_COST_BUDGET_EXCEEDED",
        "MODEL_REFUSED",
        "MODEL_OUTPUT_TOO_LARGE",
        "MODEL_OUTPUT_INVALID",
        "MODEL_OUTPUT_TRUNCATED",
        "UNFAMILIAR_GATEWAY_ERROR",
    ],
)
def test_a_failed_nested_dispatch_cannot_become_a_new_piece_or_row(short_line, code):
    from scisvc.translation.sentence_repair import repair_short_line, translate_piece

    gateway = Mock(spec=Completions)
    stopped = ServiceError(code, "Stopped", 502)
    # A complete marker inventory with an inverted condition reaches
    # the nested semantic review on both recovery paths.
    gateway.complete.side_effect = [
        (json.dumps({"translation": "给定[[V1]]，[[V2]]的概率会变化。"}), Counters(17, 6)),
        stopped,
    ]
    session = BoundedOpenAITranslator("test", "en", "zh-CN", gateway)
    prompt = "The probability of [[V1]] given [[V2]] changes."
    markers = {"[[V1]]": "{v1}", "[[V2]]": "{v2}"}
    with pytest.raises(ServiceError) as raised:
        if short_line:
            repair_short_line(
                session, "The probability of {v1} given {v2} changes.", prompt, markers
            )
        else:
            translate_piece(
                session,
                prompt,
                markers,
                neighbours={},
                opening="",
                closing="",
                layout_label="",
                piece_index=1,
                piece_count=2,
            )
    assert raised.value is stopped
    # A later PDF callback must see the same failure before reaching the gateway.
    with pytest.raises(ServiceError) as later:
        session._completion([], request_kind="paragraph_fallback")
    assert later.value is stopped
    assert [call.kwargs["request_kind"] for call in gateway.complete.call_args_list] == [
        "paragraph_short_line_repair" if short_line else "paragraph_sentence_repair",
        "paragraph_repair",
    ]
    assert session.token_count.value == 23


def test_a_later_dispatch_failure_outranks_the_first_rows_content_error(monkeypatch):
    from scisvc.translation import batch

    seen = []
    stopped = ServiceError("PROVIDER_TIMEOUT", "Stopped", 504)

    def validate(_session, source, *args, **kwargs):
        seen.append(source)
        if len(seen) == 1:
            raise ServiceError("MODEL_OUTPUT_INCOMPLETE", "Local error", 422)
        raise stopped

    monkeypatch.setattr(batch, "validate_candidate", validate)
    session = _translator_with_completion(
        monkeypatch, lambda *a, **kw: json.dumps({"0": "译文甲", "1": "译文乙", "2": "译文丙"})
    )
    sources = [
        "The model predicts the next item.",
        "We evaluate different loss functions.",
        "The test set contains independent observations.",
    ]
    rows = [{"id": i, "input": src, "layout_label": "plain text"} for i, src in enumerate(sources)]
    with pytest.raises(ServiceError) as raised:
        batch.translate_batch(session, "", rows)
    assert raised.value is stopped
    assert seen == sources[:2]


def test_only_a_settled_optional_glossary_length_stop_permits_later_dispatches():
    gateway = Mock(spec=Completions)
    gateway.complete.side_effect = [
        ServiceError("MODEL_OUTPUT_TRUNCATED", "Too long", 422),
        ("completed", Counters(21, 7)),
    ]
    session = BoundedOpenAITranslator("test", "en", "zh-CN", gateway)
    session.terminology.collect("We evaluate the sampling method.")
    assert session.terminology.build() == []
    assert session.terminology.status == "incomplete"
    assert session._completion([], request_kind="paragraph_batch") == "completed"
    assert gateway.complete.call_count == 2


def test_babeldoc_never_resends_an_ambiguous_provider_failure(monkeypatch):
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", Mock(spec=Completions))
    calls = 0

    def complete(_messages, *, request_kind, json_mode=False):
        nonlocal calls
        calls += 1
        assert request_kind == "paragraph_batch"
        assert json_mode is False
        if calls == 1:
            raise ServiceError(
                "PROVIDER_ERROR",
                "The provider returned an error response.",
                502,
                details={"provider_status_code": 503},
            )
        return "translated", CompletionUsage(5, 3)

    monkeypatch.setattr(translator.gateway, "complete", complete)
    with pytest.raises(ServiceError, match="error response"):
        translator._completion([{"role": "user", "content": "Translate this paragraph."}])
    with pytest.raises(ServiceError):
        translator._completion([{"role": "user", "content": "Translate this paragraph."}])
    assert calls == 1
    assert translator.token_count.value == 0


def test_babeldoc_does_not_retry_provider_rate_limit(monkeypatch):
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", Mock(spec=Completions))
    calls = 0

    def complete(_messages, *, request_kind, json_mode=False):
        nonlocal calls
        calls += 1
        raise ServiceError("PROVIDER_RATE_LIMITED", "The provider rate limited this request.", 429)

    monkeypatch.setattr(translator.gateway, "complete", complete)
    with pytest.raises(ServiceError) as error:
        translator._completion([{"role": "user", "content": "Translate this paragraph."}])

    assert error.value.code == "PROVIDER_RATE_LIMITED"
    assert calls == 1


def test_optional_rows_survive_empty_model_output_without_failing_document(monkeypatch):
    def completion(messages, *, json_mode=False):
        return ""

    translator = _translator_with_completion(monkeypatch, completion)
    assert translator.do_translate("Google Brain") == "Google Brain"
    assert translator.do_translate("CIFAR-100 VI") == "CIFAR-100 VI"
