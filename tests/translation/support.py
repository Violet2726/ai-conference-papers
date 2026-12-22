import json

from scisvc.provider.gateway import ModelGateway
from scisvc.provider.profile import ProviderInput
from scisvc.translation.translator import BoundedOpenAITranslator


def _translator_with_completion(monkeypatch, completion):
    provider = ProviderInput(
        base_url="http://127.0.0.1:11434/v1",
        api_key="unit-test-key",
        model="unit-test-model",
        max_model_requests=20,
        max_prompt_tokens=50000,
        max_completion_tokens=10000,
        max_output_tokens_per_request=2048,
    )
    translator = BoundedOpenAITranslator(provider.model, "en", "zh-CN", ModelGateway(provider))

    def with_request_kind(messages, *, json_mode=False, request_kind="paragraph_batch"):
        # Mocks that declare **kwargs see the request kind (glossary
        # build vs tgt review answer differently); the rest keep
        # the plain json_mode contract.
        import inspect

        parameters = inspect.signature(completion).parameters
        if any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
        ):
            return completion(messages, json_mode=json_mode, request_kind=request_kind)
        return completion(messages, json_mode=json_mode)

    monkeypatch.setattr(translator, "_completion", with_request_kind)
    return translator


def _term_chunk_prompt(text: str) -> str:
    return (
        "You are an expert multilingual terminologist.\n\n"
        "### Extraction Rules\nExtract key terms only.\n"
        "### Output Format\n- Return ONLY a valid JSON array.\n"
        f"Input Text:\n````\n{text}\n```\nReturn JSON ONLY. NO OTHER TEXT."
    )


def _batch_prompt(rows):
    return (
        "Role block.\n\n## Structure Rules\n"
        "Input paragraphs may be sliced pieces of the same original paragraph. "
        "Do NOT merge paragraphs or move content between paragraphs.\n"
        "## Here is the input:\n\n" + json.dumps(rows, ensure_ascii=False)
    )
