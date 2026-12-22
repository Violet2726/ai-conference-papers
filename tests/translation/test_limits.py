from scripts.test_support import LocalOpenAIModel

from scisvc.provider.budget import RequestBudget
from scisvc.provider.gateway import ModelGateway
from scisvc.provider.profile import ProviderInput
from scisvc.translation.translator import BoundedOpenAITranslator


def test_wire_output_limit_matches_reserved_total_completion_budget():
    model = LocalOpenAIModel()
    provider = ProviderInput(
        base_url=model.base_url,
        api_key="local-test-key",
        model="local-test-model",
        max_completion_tokens=128,
        max_output_tokens_per_request=4096,
    )
    budget = RequestBudget(provider)
    translator = BoundedOpenAITranslator(
        provider.model, "en", "zh-CN", ModelGateway(provider, budget)
    )
    try:
        translator._completion([{"role": "user", "content": "A bounded request."}])
        assert budget.output_limit == 128
        assert model.requests[0]["max_completion_tokens"] == 128
    finally:
        translator.gateway.close()
        model.close()


def test_engine_enospc_classifies_as_insufficient_disk_space():
    from scisvc.errors import classify_engine_error

    assert (
        classify_engine_error("code=2: cannot fwrite: No space left on device")
        == "INSUFFICIENT_DISK_SPACE"
    )


def test_required_disk_bytes_scales_with_document():
    from scisvc.worker import _required_disk_bytes

    mib = 1024 * 1024
    assert _required_disk_bytes(1024, 1) == 256 * mib
    assert _required_disk_bytes(1024, 27) == 270 * mib
    assert _required_disk_bytes(50 * mib, 1) == 500 * mib
