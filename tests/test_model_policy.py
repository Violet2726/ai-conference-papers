import json
import re

import pydantic
import pytest
from scripts.test_support import LocalOpenAIModel

from scisvc.errors import ServiceError
from scisvc.provider.budget import CompletionUsage, RequestBudget
from scisvc.provider.gateway import ModelGateway
from scisvc.provider.profile import ProviderInput
from scisvc.provider.summary import translate_summary


async def test_title_and_abstract_repairs_fit_after_marker_recovery():
    calls = []
    title_source = "Token-Level Methods for Robust Reasoning"
    abstract_source = (
        "First work studies models. Second work tests methods. Third work reports 95% gains."
    )

    class StubGateway:
        def __init__(self, provider, budget, base_url):
            self.budget = budget
            self.base_url = base_url

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        async def complete(self, messages, request_kind, json_mode=False):
            calls.append((request_kind, messages))
            ticket = self.budget.estimate(messages, request_kind)
            self.budget.begin(ticket)
            if request_kind == "title_abstract":
                result = json.dumps(
                    {
                        "title": "稳健推理的方法",
                        "abstract": "目前摘要仅译出第一句，其余两句内容被遗漏。95%",
                    },
                    ensure_ascii=False,
                )
            elif request_kind == "marker_repair":
                payload = json.loads(messages[1]["content"])
                marker = re.search(r"\[\[V[1-9][0-9]*\]\]", payload["source"]["abstract"]).group()
                result = json.dumps(
                    {
                        "title": payload["candidate"]["title"],
                        "abstract": "目前摘要仅译出第一句，其余两句内容被遗漏。" + marker,
                    },
                    ensure_ascii=False,
                )
            else:
                assert request_kind == "title_abstract_repair"
                payload = json.loads(messages[1]["content"])
                if payload["details"].get("missing_title_qualifiers"):
                    result = "用于稳健推理的词元级方法"
                else:
                    assert payload["details"] == {
                        "source_sentences": 3,
                        "translated_sentences": 1,
                    }
                    marker = re.search(r"\[\[V[1-9][0-9]*\]\]", payload["source"]).group()
                    result = (
                        "第一项研究考察模型。第二项研究测试方法。第三项研究报告了 "
                        + marker
                        + " 的提升。"
                    )
            self.budget.complete(ticket, CompletionUsage(1, 1))
            return result, None

    provider = ProviderInput(
        base_url="https://models.example/v1",
        api_key="unit-test-key",
        model="unit-test-model",
    )
    gateway = StubGateway(
        provider,
        RequestBudget(provider.model_copy(update={"max_model_requests": 4})),
        provider.base_url,
    )
    title, abstract, usage = await translate_summary(gateway, title_source, abstract_source)

    assert title == "用于稳健推理的词元级方法"
    assert abstract == "第一项研究考察模型。第二项研究测试方法。第三项研究报告了 95% 的提升。"
    assert [kind for kind, _ in calls] == [
        "title_abstract",
        "marker_repair",
        "title_abstract_repair",
        "title_abstract_repair",
    ]
    assert usage.model_requests == 4


def test_provider_secret_is_write_only_and_hidden_from_repr():
    secret = "provider-secret-do-not-print"
    provider = ProviderInput(
        base_url="https://api.example.test/v1",
        api_key=secret,
        model="translator-model",
    )
    assert secret not in repr(provider)
    assert provider.api_key.get_secret_value() == secret
    assert provider.model_dump(mode="json")["api_key"] == "**********"


def test_provider_request_budgets_record_unknown_and_partial_usage():
    provider = ProviderInput(
        base_url="http://127.0.0.1:11434/v1",
        api_key="local-model",
        model="lab-model",
        max_model_requests=2,
        max_prompt_tokens=4000,
        max_completion_tokens=512,
        max_output_tokens_per_request=128,
    )
    budget = RequestBudget(provider)
    budget.begin((64, 128))
    budget.complete((64, 128), CompletionUsage(11, 7))
    budget.begin((64, 128))
    usage = budget.usage()
    assert usage.status == "partial"
    assert usage.model_requests == 2
    assert usage.unreported_requests == 1
    assert usage.prompt_tokens == 11
    assert usage.completion_tokens == 7
    with pytest.raises(ServiceError) as error:
        budget.begin((64, 128))
    assert error.value.code == "MODEL_BUDGET_EXCEEDED"


async def test_declared_reasoning_effort_is_task_adaptive_for_any_model_name():
    model = LocalOpenAIModel()
    provider = ProviderInput(
        base_url=model.base_url,
        api_key="local-test-key",
        model="any-reasoning-model",
        supports_reasoning_effort=True,
        max_output_tokens_per_request=256,
        max_completion_tokens=512,
    )
    gateway = ModelGateway(provider)
    try:
        for request_kind in (
            "title_abstract",
            "title_fragment",
            "glossary",
            "paragraph_batch",
            "paragraph_fallback",
            "paragraph_repair",
            "paragraph_sentence_repair",
        ):
            await gateway.complete(
                [{"role": "user", "content": "Translate the academic content."}],
                request_kind=request_kind,
            )
        await gateway.complete(
            [{"role": "user", "content": "Restore the supplied markers."}],
            request_kind="marker_repair",
        )
        await gateway.complete(
            [{"role": "user", "content": "Check the connection."}],
            request_kind="provider_check",
        )
        assert [request["reasoning_effort"] for request in model.requests] == [
            "medium",
            "low",
            "low",
            "medium",
            "medium",
            "medium",
            "medium",
            "low",
            "none",
        ]
    finally:
        await gateway.aclose()
        model.close()


def test_provider_parallel_limit_accepts_sixteen_and_rejects_seventeen():
    provider = ProviderInput(
        base_url="https://api.openai.com/v1",
        api_key="parallel-test-key",
        model="gpt-6-luna",
        max_parallel_requests=16,
    )
    assert provider.max_parallel_requests == 16
    with pytest.raises(pydantic.ValidationError):
        ProviderInput(
            base_url=provider.base_url,
            api_key="parallel-test-key",
            model=provider.model,
            max_parallel_requests=17,
        )


async def test_model_gateway_refuses_an_individually_oversized_tpm_reservation():
    model = LocalOpenAIModel()
    provider = ProviderInput(
        base_url=model.base_url,
        api_key="local-test-key",
        model="local-test-model",
        max_tokens_per_minute=128,
        max_output_tokens_per_request=128,
        max_completion_tokens=512,
    )
    gateway = ModelGateway(provider)
    try:
        with pytest.raises(ServiceError) as error:
            await gateway.complete([{"role": "user", "content": "A request."}], request_kind="test")
        assert error.value.code == "MODEL_BUDGET_EXCEEDED"
        assert not model.requests
        assert gateway.budget.usage().model_requests == 0
    finally:
        await gateway.aclose()
        model.close()
