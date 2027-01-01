import asyncio
import json
import time
from threading import Barrier

import pytest
from scripts.test_support import LocalOpenAIModel

from scisvc.errors import ServiceError
from scisvc.provider.budget import CompletionUsage, RequestBudget
from scisvc.provider.gateway import ModelGateway
from scisvc.provider.profile import ProviderInput
from scisvc.provider.summary import _json_object, _summary_text, translate_summary
from scisvc.quality.fields import _validate_translation_field
from scisvc.quality.residual import _unexpected_english_tokens


async def test_token_level_title_qualifier_uses_one_targeted_repair():
    source_title = "Token-Level Self-Evolution Training for Sequence-to-Sequence Learning"
    calls = []

    class StubBudget:
        def usage(self):
            return CompletionUsage(prompt_tokens=1, completion_tokens=1)

    class StubGateway:
        budget = StubBudget()

        async def complete(self, messages, request_kind, json_mode=False):
            calls.append((request_kind, messages))
            if request_kind == "title_abstract":
                return json.dumps(
                    {
                        "title": "面向序列到序列学习的自我演化训练",
                        "abstract": "该方法改进序列到序列学习。",
                    },
                    ensure_ascii=False,
                ), None
            assert request_kind == "title_abstract_repair"
            source = messages[1]["content"]
            assert source_title in source and "This method" not in source
            assert "面向序列" not in source
            return "用于序列到序列学习的词元级自我演化训练", None

    title, _abstract, _usage = await translate_summary(
        StubGateway(), source_title, "This method improves sequence-to-sequence learning."
    )

    assert title == "用于序列到序列学习的词元级自我演化训练"
    assert [kind for kind, _ in calls] == ["title_abstract", "title_abstract_repair"]


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("Token-Level Matching for Short Text", "用于短文本的标记级匹配"),
        ("Character‐Level Embeddings", "按字符进行嵌入"),
        ("Word-Level Alignment", "逐词对齐"),
        ("Document-Level Alignment", "以文档为单位的对齐"),
        ("College-Level Physics", "大学物理"),
    ],
)
def test_segment_scale_is_independent_of_a_specific_term(source, translation):
    _validate_translation_field(source, translation, "title")


def test_output_cap_right_sizes_short_requests_and_respects_ceiling():
    provider = ProviderInput(
        base_url="http://127.0.0.1:11434/v1",
        api_key="test-key",
        model="lab-model",
        max_completion_tokens=1000000,
        max_output_tokens_per_request=16384,
    )
    budget = RequestBudget(provider)
    short = [{"role": "user", "content": "Translate this title."}]
    # A short title fragment no longer reserves the full 16,384 ceiling.
    assert budget.estimate(short, "title_fragment")[1] == 1024
    assert budget.estimate(short, "paragraph_batch")[1] == 4096
    assert budget.estimate(short, "paragraph_repair")[1] == 4096
    long = [{"role": "user", "content": "x" * 9000}]
    assert budget.estimate(long, "paragraph_batch")[1] == 9032
    huge = [{"role": "user", "content": "x" * 100000}]
    assert budget.estimate(huge, "paragraph_batch")[1] == 16384
    assert budget.estimate(huge, "glossary") == (100032, 4096)
    # A caller-configured small ceiling always wins over the floors.
    small = RequestBudget(provider.model_copy(update={"max_output_tokens_per_request": 256}))
    assert small.estimate(short, "paragraph_batch")[1] == 256
    assert small.estimate(huge, "glossary")[1] == 256


def test_provider_request_budget_retains_partial_provider_token_counts():
    provider = ProviderInput(
        base_url="http://127.0.0.1:11434/v1",
        api_key="local-model",
        model="lab-model",
        max_model_requests=1,
        max_prompt_tokens=4000,
        max_completion_tokens=512,
        max_output_tokens_per_request=128,
    )
    budget = RequestBudget(provider)
    ticket = (64, 128)
    budget.begin(ticket)
    budget.complete(ticket, CompletionUsage(23, None, "partial", 1, 1))

    usage = budget.usage()
    assert usage.status == "partial"
    assert usage.prompt_tokens == 23
    assert usage.completion_tokens is None
    assert usage.model_requests == 1
    assert usage.unreported_requests == 1


async def test_model_gateway_applies_one_rpm_gate_across_request_kinds():
    model = LocalOpenAIModel()
    provider = ProviderInput(
        base_url=model.base_url,
        api_key="local-test-key",
        model="local-test-model",
        max_requests_per_minute=60,
        max_output_tokens_per_request=128,
        max_completion_tokens=512,
    )
    budget = RequestBudget(provider)
    gateway = ModelGateway(provider, budget)
    try:
        # Queue both calls together. Waiting for the first HTTP response
        # would subtract its variable latency from the second gate wait.
        started = time.monotonic()
        await asyncio.gather(
            *(
                gateway.complete([{"role": "user", "content": text}], request_kind=kind)
                for kind, text in [("glossary", "One."), ("paragraph_batch", "Two.")]
            )
        )
        assert time.monotonic() - started >= 0.9
        assert budget.usage().model_requests == 2
        assert len(model.requests) == 2
    finally:
        await gateway.aclose()
        model.close()


async def test_model_gateway_returns_per_request_usage_and_budget_keeps_task_total():
    model = LocalOpenAIModel()
    provider = ProviderInput(
        base_url=model.base_url,
        api_key="local-test-key",
        # Even a model known to accept reasoning_effort gets none until
        # the caller declares the capability; names never imply it.
        model="gpt-6-luna",
        max_requests_per_minute=6000,
        max_output_tokens_per_request=128,
        max_completion_tokens=512,
    )
    budget = RequestBudget(provider)
    gateway = ModelGateway(provider, budget)
    try:
        _, first = await gateway.complete(
            [{"role": "user", "content": "Translate the first sentence."}],
            request_kind="paragraph_batch",
        )
        _, second = await gateway.complete(
            [{"role": "user", "content": "Translate the second sentence."}],
            request_kind="paragraph_repair",
        )
        total = budget.usage()

        assert first.status == second.status == "complete"
        assert first.model_requests == second.model_requests == 1
        assert first.unreported_requests == second.unreported_requests == 0
        assert total.model_requests == 2
        assert total.prompt_tokens == first.prompt_tokens + second.prompt_tokens
        assert total.completion_tokens == first.completion_tokens + second.completion_tokens
        assert total.status == "complete"
        assert all("reasoning_effort" not in request for request in model.requests)
    finally:
        await gateway.aclose()
        model.close()


async def test_model_request_gate_shares_rpm_across_gateway_instances(tmp_path):
    model = LocalOpenAIModel(delay_seconds=0.05)
    provider = ProviderInput(
        base_url=model.base_url,
        api_key="same-lab-account-key",
        model="local-test-model",
        max_requests_per_minute=60,
        max_parallel_requests=2,
        max_output_tokens_per_request=128,
        max_completion_tokens=512,
    )
    rate_database = str(tmp_path / "service.sqlite3")
    first = ModelGateway(provider, RequestBudget(provider, rate_limit_database=rate_database))
    second = ModelGateway(provider, RequestBudget(provider, rate_limit_database=rate_database))
    try:
        started = time.monotonic()
        await asyncio.gather(
            first.complete(
                [{"role": "user", "content": "Request from task one."}],
                request_kind="paragraph_batch",
            ),
            second.complete(
                [{"role": "user", "content": "Request from task two."}],
                request_kind="title_abstract",
            ),
        )
        elapsed = time.monotonic() - started

        assert elapsed >= 0.9
        assert model.peak_active_requests == 1
        assert len(model.requests) == 2
    finally:
        await first.aclose()
        await second.aclose()
        model.close()


async def test_model_request_gate_separates_distinct_provider_api_keys(tmp_path, monkeypatch):
    model = LocalOpenAIModel()
    both_active = Barrier(2, timeout=5)
    answer = model.answer

    def answer_together(request):
        # Keep both HTTP handlers in flight regardless of client startup skew.
        both_active.wait()
        return answer(request)

    monkeypatch.setattr(model, "answer", answer_together)
    base = {
        "base_url": model.base_url,
        "model": "local-test-model",
        "max_requests_per_minute": 6000,
        "max_parallel_requests": 1,
        "max_output_tokens_per_request": 128,
        "max_completion_tokens": 512,
    }
    rate_database = str(tmp_path / "service.sqlite3")
    first_provider = ProviderInput(api_key="account-one", **base)
    second_provider = ProviderInput(api_key="account-two", **base)
    first = ModelGateway(
        first_provider, RequestBudget(first_provider, rate_limit_database=rate_database)
    )
    second = ModelGateway(
        second_provider, RequestBudget(second_provider, rate_limit_database=rate_database)
    )
    try:
        await asyncio.gather(
            first.complete(
                [{"role": "user", "content": "One account."}],
                request_kind="paragraph_batch",
            ),
            second.complete(
                [{"role": "user", "content": "Another account."}],
                request_kind="paragraph_batch",
            ),
        )
        assert model.peak_active_requests == 2
    finally:
        await first.aclose()
        await second.aclose()
        model.close()


async def test_model_request_gate_shares_actual_tpm_reservations_across_gateways(tmp_path):
    provider = ProviderInput(
        base_url="https://api.example.test/v1",
        api_key="same-lab-account-key",
        model="lab-model",
        max_requests_per_minute=6000,
        max_tokens_per_minute=300,
        max_parallel_requests=2,
        max_output_tokens_per_request=128,
    )
    rate_database = str(tmp_path / "service.sqlite3")
    first = ModelGateway(provider, RequestBudget(provider, rate_limit_database=rate_database))
    second = ModelGateway(provider, RequestBudget(provider, rate_limit_database=rate_database))
    try:
        reservation = await first._gate.acquire(200)
        waiting = asyncio.create_task(second._gate.acquire(200))
        await asyncio.sleep(0.3)
        assert not waiting.done()
        first._gate.finish(reservation, 100)
        second._gate.cancel(await asyncio.wait_for(waiting, timeout=2))
    finally:
        await first.aclose()
        await second.aclose()


async def test_model_gateway_enforces_shared_parallel_request_limit():
    model = LocalOpenAIModel(delay_seconds=0.15)
    provider = ProviderInput(
        base_url=model.base_url,
        api_key="local-test-key",
        model="local-test-model",
        max_requests_per_minute=6000,
        max_parallel_requests=2,
        max_output_tokens_per_request=128,
        max_completion_tokens=512,
    )
    budget = RequestBudget(provider)
    gateway = ModelGateway(provider, budget)
    try:
        await asyncio.gather(
            *(
                gateway.complete(
                    [{"role": "user", "content": f"Request {index}."}],
                    request_kind="paragraph_batch",
                )
                for index in range(4)
            )
        )
        assert model.peak_active_requests == 2
        assert budget.usage().model_requests == 4
    finally:
        await gateway.aclose()
        model.close()


def test_title_abstract_parser_rejects_json_embedded_in_extra_text():
    with pytest.raises(ServiceError) as error:
        _json_object('Result: {"title":"译文","abstract":"译文"}')
    assert error.value.code == "MODEL_OUTPUT_INVALID"


@pytest.mark.parametrize(
    ("phrase", "reason"),
    [
        (" formulization ", {"unexpected_english_tokens": ["formulization"]}),
        ("表\ufffd述", {"replacement_character": True}),
    ],
)
async def test_only_the_damaged_abstract_is_retranslated(phrase, reason):
    calls = []

    class StubBudget:
        def usage(self):
            return CompletionUsage(prompt_tokens=2, completion_tokens=2)

    class StubGateway:
        budget = StubBudget()

        async def complete(self, messages, request_kind, json_mode=False):
            calls.append(request_kind)
            if request_kind == "title_abstract":
                return json.dumps(
                    {
                        "title": "评估新语言模型",
                        "abstract": f"物理学中引力定律的{phrase}影响了后续科学思想。",
                    },
                    ensure_ascii=False,
                ), None
            assert request_kind == "title_abstract_repair"
            source = messages[1]["content"]
            assert "gravitational laws" in source and phrase not in source
            assert "Evaluation of" not in source and "评估新语言模型" not in source
            return "物理学中对引力定律的表述影响了后续科学思想。", None

    with pytest.raises(ServiceError) as error:
        _validate_translation_field(
            "The formulation of gravitational laws in physics shaped later scientific thought.",
            f"物理学中引力定律的{phrase}影响了后续科学思想。",
            "abstract",
        )
    assert error.value.details == reason
    title, abstract, _usage = await translate_summary(
        StubGateway(),
        "Evaluation of New Language Models",
        "The formulation of gravitational laws in physics shaped later scientific thought.",
    )

    assert title == "评估新语言模型"
    assert abstract == "物理学中对引力定律的表述影响了后续科学思想。"
    assert calls == ["title_abstract", "title_abstract_repair"]


@pytest.mark.parametrize(
    "content",
    [
        '{"title":"first","title":"second","abstract":"text"}',
        '{"title":"x","abstract":"y","extra":"note"}',
        r'{"title":"\ud800","abstract":"text"}',
        '{"title":"x","abstract":"y","ignored":1e999}',
        '```json\n{"title":"x","abstract":"y"}\n``` trailing notes',
    ],
)
def test_ambiguous_or_extra_summary_fields_are_not_delivered(content):
    with pytest.raises(ServiceError) as error:
        _json_object(content)
    assert error.value.code == "MODEL_OUTPUT_INVALID"


def test_structured_model_output_rejects_conflicting_rows_and_accepts_unicode_fences():
    from scisvc.json_input import model_json, strict_json

    for bad in ('[{"id":1,"id":2,"output":"value"}]', "[1e999]", "[NaN]", r'{"\udc00":1}'):
        with pytest.raises(ServiceError) as error:
            model_json(bad)
        assert error.value.code == "MODEL_OUTPUT_INVALID"
    fenced = '```json\n{"title":"方法","abstract":"\\ud83d\\udcd6"}\n```'
    assert _json_object(fenced) == {"title": "方法", "abstract": "📖"}
    with pytest.raises(ValueError):
        strict_json(fenced)


def test_summary_reads_text_markup_without_changing_math_code_or_template_fields():
    source = (
        r"\text{\underline{\textbf{C}}ross-domain \textsc{E}valuation} "
        r"on {\bf News} with 81.2\% accuracy and 3\times throughput."
    )
    assert (
        _summary_text(source)
        == "Cross-domain Evaluation on News with 81.2% accuracy and 3× throughput."
    )
    for raw in (
        r"$\text{error} \times x$ and \(\textbf{R}\)",
        r"^{\textrm{A}} and \model{\textbf{arg}}",
        r"Use {label} and <mask>.",
        r"`\textbf{demo}` at https://example.com/test\_set",
        r"\emph{unfinished",
    ):
        assert _summary_text(raw) == raw


def test_plural_acronyms_keep_their_case_evidence():
    assert _unexpected_english_tokens("LMs and QA", "LM 和 QAs") == []
    assert _unexpected_english_tokens("LMS and gas", "LM 和 GA") == ["ga", "lm"]


@pytest.mark.parametrize("host", ["127.0.0.1", "[::1]", "localhost"])
def test_local_inference_can_wait_beyond_five_minutes_but_never_past_the_job_deadline(host):
    from scisvc.config import Settings
    from scisvc.models import SummaryRequest
    from scisvc.security import authorized

    settings = Settings(
        _env_file=None,
        max_task_seconds=1200,
        providers=[
            dict(
                id="local",
                label="CPU",
                base_url=f"http://{host}:4000/v1",
                models=["any"],
                timeout_seconds=7000,
            )
        ],
    )
    body = dict(
        kind="summary",
        outputs=["text"],
        source=dict(type="text", title="Title", abstract="Summary"),
        target_language="zh-CN",
        provider_id="local",
        model="any",
        rights_confirmed=True,
    )
    for supplied, expected in [(840, 840), (1400, 1200), (45, 45)]:
        request = SummaryRequest(
            **body, limits=dict(seconds=supplied, requests=2, input_tokens=8192, output_tokens=4096)
        )
        profile, limits = authorized(settings, request, None)
        assert limits.seconds == profile.timeout_seconds == expected


def test_remote_timeout_policy_and_local_upper_bound_are_enforced():
    from scisvc.config import ProviderProfile

    for url, seconds in [
        ("https://localhost.example.org/v1", 301),
        ("https://api.example.org/v1", 600),
        ("http://127.0.0.1/v1", 7201),
    ]:
        with pytest.raises(ValueError):
            ProviderProfile(
                id="cpu", label="CPU", base_url=url, models=["any"], timeout_seconds=seconds
            )
        with pytest.raises(ValueError):
            ProviderInput(base_url=url, api_key="", model="any", timeout_seconds=seconds)
    assert (
        ProviderProfile(
            id="cpu", label="CPU", base_url="https://api.example.org/v1", models=["any"]
        ).timeout_seconds
        == 90
    )
