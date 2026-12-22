import json

import pytest
from scripts.test_support import LocalOpenAIModel

from scisvc.errors import ServiceError
from scisvc.provider.budget import CompletionUsage, RequestBudget
from scisvc.provider.gateway import ModelGateway
from scisvc.provider.profile import ProviderInput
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

    class Page:
        def __init__(self, blocks):
            self.blocks = blocks

        def get_text(self, kind):
            assert kind == "blocks"
            return self.blocks

    class Document:
        def __init__(self, page):
            self.page = page

        def __iter__(self):
            return iter((self.page,))

    blocks = [
        (52.0, 537.0, 110.0, 548.0, "KEYWORDS", 0, 0),
        (53.0, 552.0, 295.0, 572.0, source, 0, 0),
    ]
    keyword_rows = _document_keyword_rows(Document(Page(blocks)))
    assert keyword_rows == {keyword_row_key(source)}
    assert keyword_row_key(babeldoc_row) in keyword_rows
    assert not _document_keyword_rows(Document(Page([blocks[1]])))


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
    try:
        translated = translator.do_translate(source)
    finally:
        translator.gateway.close()

    assert calls == [False, True]
    assert translated == "大型语言模型、上下文学习、排序模型、查询性能预测"


def test_babeldoc_counters_add_each_request_once():
    model = LocalOpenAIModel()
    provider = ProviderInput(
        base_url=model.base_url,
        api_key="local-test-key",
        model="local-test-model",
        max_requests_per_minute=6000,
        max_output_tokens_per_request=128,
        max_completion_tokens=512,
    )
    budget = RequestBudget(provider)
    translator = BoundedOpenAITranslator(
        provider.model, "en", "zh-CN", ModelGateway(provider, budget)
    )
    try:
        translator._completion([{"role": "user", "content": "First paragraph."}])
        translator._completion([{"role": "user", "content": "Second paragraph."}])
        usage = budget.usage()

        assert translator.prompt_token_count.value == usage.prompt_tokens
        assert translator.completion_token_count.value == usage.completion_tokens
        assert translator.token_count.value == usage.total_tokens
    finally:
        translator.gateway.close()
        model.close()


def test_babeldoc_never_resends_an_ambiguous_provider_failure(monkeypatch):
    provider = ProviderInput(
        base_url="http://127.0.0.1:11434/v1",
        api_key="unit-test-key",
        model="unit-test-model",
    )
    translator = BoundedOpenAITranslator(provider.model, "en", "zh-CN", ModelGateway(provider))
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
    try:
        with pytest.raises(ServiceError, match="error response"):
            translator._completion([{"role": "user", "content": "Translate this paragraph."}])
        with pytest.raises(ServiceError):
            translator._completion([{"role": "user", "content": "Translate this paragraph."}])
    finally:
        translator.gateway.close()
    assert calls == 1
    assert translator.token_count.value == 0


def test_babeldoc_does_not_retry_provider_rate_limit(monkeypatch):
    provider = ProviderInput(
        base_url="http://127.0.0.1:11434/v1",
        api_key="unit-test-key",
        model="unit-test-model",
    )
    translator = BoundedOpenAITranslator(provider.model, "en", "zh-CN", ModelGateway(provider))
    calls = 0

    def complete(_messages, *, request_kind, json_mode=False):
        nonlocal calls
        calls += 1
        raise ServiceError("PROVIDER_RATE_LIMITED", "The provider rate limited this request.", 429)

    monkeypatch.setattr(translator.gateway, "complete", complete)
    try:
        with pytest.raises(ServiceError) as error:
            translator._completion([{"role": "user", "content": "Translate this paragraph."}])
    finally:
        translator.gateway.close()

    assert error.value.code == "PROVIDER_RATE_LIMITED"
    assert calls == 1


def test_optional_rows_survive_empty_model_output_without_failing_document(monkeypatch):
    def completion(messages, *, json_mode=False):
        return ""

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        assert translator.do_translate("Google Brain") == "Google Brain"
        assert translator.do_translate("CIFAR-100 VI") == "CIFAR-100 VI"
    finally:
        translator.gateway.close()
