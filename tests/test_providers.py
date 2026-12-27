import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from scripts.test_support import LocalOpenAIModel

from scisvc.errors import ServiceError
from scisvc.provider.budget import CompletionUsage, RequestBudget
from scisvc.provider.gateway import ModelGateway
from scisvc.provider.profile import ProviderInput
from scisvc.provider.summary import _json_object, _summary_text, translate_summary
from scisvc.quality.residual import _unexpected_english_tokens


def test_token_level_title_qualifier_uses_one_targeted_repair():
    source_title = "Token-Level Self-Evolution Training for Sequence-to-Sequence Learning"
    calls = []

    class StubBudget:
        def usage(self):
            return CompletionUsage(prompt_tokens=1, completion_tokens=1)

    class StubGateway:
        budget = StubBudget()

        def complete(self, messages, request_kind, json_mode=False):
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
            payload = json.loads(messages[1]["content"])
            assert payload["validation_error"] == "MODEL_OUTPUT_INCOMPLETE"
            assert payload["details"] == {"missing_title_qualifiers": ["Token-Level"]}
            return "用于序列到序列学习的词元级自我演化训练", None

    title, _abstract, _usage = translate_summary(
        StubGateway(), source_title, "This method improves sequence-to-sequence learning."
    )

    assert title == "用于序列到序列学习的词元级自我演化训练"
    assert [kind for kind, _ in calls] == ["title_abstract", "title_abstract_repair"]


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
    assert budget.output_cap(short, "title_fragment") == 1024
    assert budget.output_cap(short, "paragraph_batch") == 4096
    assert budget.output_cap(short, "marker_repair") == 4096
    long = [{"role": "user", "content": "x" * 9000}]
    assert budget.output_cap(long, "paragraph_batch") == 9032
    huge = [{"role": "user", "content": "x" * 100000}]
    assert budget.output_cap(huge, "paragraph_batch") == 16384
    # A caller-configured small ceiling always wins over the floors.
    small = RequestBudget(provider, output_limit=256)
    assert small.output_cap(short, "paragraph_batch") == 256
    # Reservations in the profile reflect the right-sized cap.
    ticket = budget.begin(short, "title_fragment")
    budget.complete(ticket, CompletionUsage(20, 10))
    assert budget.request_profile()["title_fragment"]["reserved_completion_tokens"] == 1024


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
    ticket = budget.begin([{"role": "user", "content": "A partial usage response."}])
    budget.complete(ticket, CompletionUsage(23, None, "partial", 1, 1))

    usage = budget.usage()
    assert usage.status == "partial"
    assert usage.prompt_tokens == 23
    assert usage.completion_tokens is None
    assert usage.model_requests == 1
    assert usage.unreported_requests == 1


def test_model_gateway_applies_one_rpm_gate_and_reports_call_categories():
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
        with ThreadPoolExecutor(max_workers=2) as pool:
            started = time.monotonic()
            calls = [
                pool.submit(
                    gateway.complete,
                    [{"role": "user", "content": text}],
                    request_kind=kind,
                )
                for kind, text in [("glossary", "One."), ("paragraph_batch", "Two.")]
            ]
            for call in calls:
                call.result(timeout=10)
        elapsed = time.monotonic() - started
        profile = budget.request_profile()
        assert elapsed >= 0.9
        assert profile["glossary"]["requests"] == 1
        assert profile["paragraph_batch"]["requests"] == 1
        assert max(row["rate_wait_seconds"] for row in profile.values()) >= 0.8
        assert len(model.requests) == 2
    finally:
        gateway.close()
        model.close()


def test_model_gateway_returns_per_request_usage_and_budget_keeps_task_total():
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
        _, first = gateway.complete(
            [{"role": "user", "content": "Translate the first sentence."}],
            request_kind="paragraph_batch",
        )
        _, second = gateway.complete(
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
        gateway.close()
        model.close()


def test_model_request_gate_shares_rpm_across_gateway_instances(tmp_path):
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
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = (
                pool.submit(
                    first.complete,
                    [{"role": "user", "content": "Request from task one."}],
                    request_kind="paragraph_batch",
                ),
                pool.submit(
                    second.complete,
                    [{"role": "user", "content": "Request from task two."}],
                    request_kind="title_abstract",
                ),
            )
            [call.result() for call in calls]
        elapsed = time.monotonic() - started

        assert elapsed >= 0.9
        assert model.peak_active_requests == 1
        assert len(model.requests) == 2
    finally:
        first.close()
        second.close()
        model.close()


def test_model_request_gate_separates_distinct_provider_api_keys(tmp_path, monkeypatch):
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
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = (
                pool.submit(
                    first.complete,
                    [{"role": "user", "content": "One account."}],
                    request_kind="paragraph_batch",
                ),
                pool.submit(
                    second.complete,
                    [{"role": "user", "content": "Another account."}],
                    request_kind="paragraph_batch",
                ),
            )
            [call.result() for call in calls]
        assert model.peak_active_requests == 2
    finally:
        first.close()
        second.close()
        model.close()


def test_model_request_gate_shares_actual_tpm_reservations_across_gateways(tmp_path):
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
        reservation, _wait = first._gate.acquire(200, first.budget.cancelled)
        with ThreadPoolExecutor(max_workers=1) as pool:
            waiting = pool.submit(second._gate.acquire, 200, second.budget.cancelled)
            time.sleep(0.3)
            assert not waiting.done()
            first._gate.finish(reservation, 100)
            next_reservation, wait_seconds = waiting.result(timeout=2)
            assert wait_seconds >= 0.25
            second._gate.cancel(next_reservation)
    finally:
        first.close()
        second.close()


def test_model_gateway_enforces_shared_parallel_request_limit():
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
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(
                pool.map(
                    lambda index: gateway.complete(
                        [{"role": "user", "content": f"Request {index}."}],
                        request_kind="paragraph_batch",
                    ),
                    range(4),
                )
            )
        assert model.peak_active_requests == 2
        assert budget.request_profile()["paragraph_batch"]["requests"] == 4
    finally:
        gateway.close()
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
def test_only_the_damaged_abstract_is_retranslated(phrase, reason):
    calls = []

    class StubBudget:
        def usage(self):
            return CompletionUsage(prompt_tokens=2, completion_tokens=2)

    class StubGateway:
        budget = StubBudget()

        def complete(self, messages, request_kind, json_mode=False):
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
            request = json.loads(messages[1]["content"])
            assert request["details"] == reason
            return "物理学中对引力定律的表述影响了后续科学思想。", None

    title, abstract, _usage = translate_summary(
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
