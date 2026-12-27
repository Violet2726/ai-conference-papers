import json

import pytest

from scisvc.classification.provenance import BibliographyProvenance, bibliography_row_key
from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from tests.translation.support import _term_chunk_prompt, _translator_with_completion


def test_term_chunks_cost_no_model_request_and_build_one_glossary(monkeypatch):
    calls = []

    def completion(messages, **kwargs):
        calls.append((messages, kwargs))
        if kwargs.get("request_kind") == "glossary_review":
            return "[]"
        return json.dumps(
            [
                {"src": "Bayesian neural networks", "tgt": "贝叶斯神经网络"},
                {"src": "hallucinated intervention", "tgt": "虚构干预"},
                {"src": "AdamW", "tgt": "AdamW 优化器"},
                {"src": "image classification", "tgt": "图像分类"},
                {"src": "image classification", "tgt": "图像分组"},
            ],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        for text in (
            "Bayesian neural networks estimate uncertainty for image classification.",
            "We use AdamW for model optimization.",
            "Bayesian neural networks estimate uncertainty for image classification.",
        ):
            response = translator.do_llm_translate(
                _term_chunk_prompt(text), {"request_json_mode": True}
            )
            assert response == "[]"
        # Per-chunk extraction made one model request per chunk; the
        # consolidated glossary is built once, on first translation,
        # plus one bounded tgt-review request for the build.
        assert calls == []
        instruction = translator.terminology.instruction(
            "Bayesian neural networks and AdamW are evaluated."
        )
        assert len(calls) == 2
        assert "paper terminology glossary" in calls[0][0][0]["content"]
        assert translator.terminology.status == "complete"
        # Only evidenced, non-conflicting terms survive, and only terms
        # occurring in the request source are injected.
        assert translator.terminology.count == 2
        # The exact entries are exposed for task metrics, so the
        # table a run used can be audited afterwards instead of
        # inferred from adherence counts.
        assert translator.terminology.entries == [
            {"src": "Bayesian neural networks", "tgt": "贝叶斯神经网络"},
            # A category noun glued to a proper name canonicalises
            # to the name itself.
            {"src": "AdamW", "tgt": "AdamW"},
        ]
        assert "Bayesian neural networks \u2192 贝叶斯神经网络" in instruction
        assert "AdamW" not in instruction
        assert "图像分类" not in instruction
        # A second request reuses the built glossary.
        assert translator.terminology.instruction("AdamW again.") == ""
        assert len(calls) == 2
    finally:
        translator.gateway.close()


def test_bibliography_chunks_never_enter_glossary_prompt(monkeypatch):
    # Preserve ownership is decided once: a chunk document
    # structure proves is bibliography is retained whole in
    # translation, so it must not re-enter a model prompt through
    # term extraction -- including a merged chunk carrying many
    # entries at once. Body chunks still build the glossary.
    calls = []

    def completion(messages, **kwargs):
        calls.append(messages)
        if kwargs.get("request_kind") == "glossary_review":
            return "[]"
        return json.dumps(
            [{"src": "Bayesian neural networks", "tgt": "贝叶斯神经网络"}],
            ensure_ascii=False,
        )

    reference = (
        "[2] Dzmitry Bahdanau, Kyunghyun Cho, and Yoshua Bengio. "
        "Neural machine translation by jointly learning to align and "
        "translate. CoRR, abs/1409.0473, 2014."
    )
    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translator.document_bibliography_rows = BibliographyProvenance(
            frozenset(),
            bibliography_row_key(reference) + bibliography_row_key(reference.replace("[2]", "[3]")),
            (bibliography_row_key("Bayesian neural networks estimate uncertainty."),),
        )
        for text in (
            # A body chunk ending in the first reference entry and
            # a chunk carrying several entries at once: ownership
            # is per paragraph, so only the body paragraph stays.
            "Bayesian neural networks estimate uncertainty.\n\n" + reference,
            reference + "\n\n" + reference.replace("[2]", "[3]"),
        ):
            response = translator.do_llm_translate(
                _term_chunk_prompt(text), {"request_json_mode": True}
            )
            assert response == "[]"
        translator.terminology.instruction("Bayesian neural networks are evaluated.")
        assert len(calls) == 2  # build + tgt review
        prompt = calls[0][1]["content"]
        assert "Bayesian neural networks estimate uncertainty." in prompt
        assert "Bahdanau" not in prompt
        assert translator.terminology.status == "complete"
    finally:
        translator.gateway.close()


def test_glossary_failure_is_reported_not_fatal(monkeypatch):
    def completion(_messages, **_kwargs):
        raise RuntimeError("provider unavailable")

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translator.do_llm_translate(
            _term_chunk_prompt("Bayesian neural networks."),
            {"request_json_mode": True},
        )
        assert translator.terminology.instruction("Bayesian neural networks.") == ""
        assert translator.terminology.status == "incomplete"
        assert translator.terminology.count == 0
        assert translator.terminology.entries == []
    finally:
        translator.gateway.close()


def test_later_part_terms_merge_into_glossary(monkeypatch):
    # The engine translates in 20-page parts: part-0's build must not
    # freeze the glossary, or appendix terminology from later parts
    # never enters the table the whole paper is guided by. A later
    # part costs one further bounded build, merged with the entries
    # already injected keeping their rendering.
    responses = [
        [{"src": "diffusion model", "tgt": "扩散模型"}],
        [
            # Same source term, different rendering: the rendering
            # already used for the first part stands.
            {"src": "diffusion model", "tgt": "扩散式模型"},
            {"src": "variational bound", "tgt": "变分界"},
        ],
    ]
    prompts = []

    def completion(messages, **kwargs):
        if kwargs.get("request_kind") == "glossary_review":
            return "[]"
        prompts.append(messages[1]["content"])
        return json.dumps(responses[len(prompts) - 1], ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translator.terminology.collect("The diffusion model generates samples.")
        instruction = translator.terminology.instruction("The diffusion model samples.")
        assert "diffusion model \u2192 扩散模型" in instruction
        assert len(prompts) == 1
        assert translator.terminology.builds == 1

        # A later part starts: its chunks queue for a merge build on
        # the next translation request.
        translator.terminology.collect(
            "The variational bound tightens the diffusion model objective."
        )
        instruction = translator.terminology.instruction(
            "The variational bound and the diffusion model."
        )
        assert len(prompts) == 2
        assert translator.terminology.builds == 2
        assert translator.terminology.status == "complete"
        assert translator.terminology.entries == [
            {"src": "diffusion model", "tgt": "扩散模型"},
            {"src": "variational bound", "tgt": "变分界"},
        ]
        assert "variational bound \u2192 变分界" in instruction
        assert "扩散式模型" not in instruction
        # The merge build is told what already exists so it selects
        # only additional terms instead of re-proposing the table.
        assert "diffusion model \u2192 扩散模型" in prompts[1]
        assert "do not repeat them" in prompts[1]

        # The same chunk arriving again (repeated caption) is not a
        # new part and costs no further request.
        translator.terminology.collect(
            "The variational bound tightens the diffusion model objective."
        )
        translator.terminology.instruction("The variational bound again.")
        assert len(prompts) == 2
    finally:
        translator.gateway.close()


def test_glossary_build_retries_until_term_chunks_arrive(monkeypatch):
    calls = []

    def completion(messages, **kwargs):
        calls.append(messages)
        if kwargs.get("request_kind") == "glossary_review":
            return "[]"
        return json.dumps(
            [{"src": "Bayesian neural networks", "tgt": "贝叶斯神经网络"}],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        # A translation request before any term chunk must not freeze
        # an empty glossary for the rest of the task.
        assert translator.terminology.instruction("Bayesian neural networks.") == ""
        assert calls == []
        translator.do_llm_translate(
            _term_chunk_prompt("Bayesian neural networks estimate uncertainty."),
            {"request_json_mode": True},
        )
        instruction = translator.terminology.instruction("Bayesian neural networks.")
        assert "贝叶斯神经网络" in instruction
        assert translator.terminology.status == "complete"
    finally:
        translator.gateway.close()


def test_retained_name_uses_document_spelling_without_hiding_untranslated_prose(monkeypatch):
    def completion(messages, **kwargs):
        return json.dumps(
            [
                {"src": "river stone", "tgt": "River Stone"},
                {"src": "Better Accuracy", "tgt": "Better Accuracy"},
                {"src": "Two Views", "tgt": "两种视图"},
            ]
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        text = (
            "We compare to River Stone and Two Views. "
            "The river stone model achieves better accuracy across two views."
        )
        translator.do_llm_translate(_term_chunk_prompt(text), {"request_json_mode": True})
        translator.terminology.build()
        source = "The river stone model achieves better accuracy across two views."
        restored = translator._restore_input_spaces(source)
        assert restored == "The River Stone model achieves better accuracy across two views."
        validate_paragraph(restored, "River Stone 模型在两种视图中都达到了更高的准确率。")
        with pytest.raises(ServiceError):
            validate_paragraph(restored, "River Stone 模型在两种视图中都达到了 better accuracy。")
        assert translator._restore_input_spaces("river stoneware") == "river stoneware"
    finally:
        translator.gateway.close()
