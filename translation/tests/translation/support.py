import json
from unittest.mock import Mock

from scisvc.channel import Completions
from scisvc.translation.translator import BoundedOpenAITranslator


def _translator_with_completion(monkeypatch, completion):
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", Mock(spec=Completions))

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


def _batch_texts(user: str) -> dict[int, str]:
    texts = json.loads(user.rsplit("\n## Here is the input:\n", 1)[1])
    assert all(isinstance(value, str) for value in texts.values())
    return {int(key): value for key, value in texts.items()}


def _batch_context(user: str) -> dict[int, dict]:
    raw = user.rsplit("Reference only, by row ID:\n", 1)[1].split("\n", 1)[0]
    return {int(key): value for key, value in json.loads(raw).items()}
