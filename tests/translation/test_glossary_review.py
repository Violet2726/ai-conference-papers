import json

from scisvc.translation.term_candidates import _mine_term_candidates
from tests.translation.support import _translator_with_completion


def test_term_candidates_are_mined_deterministically():
    # Free model selection gave "tractable" three renderings in the
    # DDPM run: a low-count technical adjective never reached the
    # table. Mining guarantees recurring expressions are put in
    # front of the model with their counts; shape (technical
    # suffix, acronym, hyphenation) ranks them above equally
    # frequent ordinary words, and function words never appear.
    text = "\n\n".join(
        [
            "The posterior is tractable for this family. Samples are drawn.",
            "For high dimensional data the posterior is not tractable. More samples follow.",
            "It is tractable to estimate directly. The samples agree, "
            "and the zero-shot FID improves.",
            "Zero-shot transfer raises FID again; zero-shot FID is reported.",
            "The variational bound is tight.",
            "The variational bound holds in practice.",
            "A variational bound appears in the objective.",
        ]
    )
    candidates = _mine_term_candidates(text)
    surfaces = [surface for surface, _count in candidates]
    assert ("tractable", 3) in candidates
    assert "zero-shot" in surfaces
    assert "FID" in surfaces
    # Plural folding counts sample/samples once.
    assert ("samples", 3) in candidates or ("Samples", 3) in candidates
    # The phrase subsumes its parts at equal count.
    assert "variational bound" in surfaces
    assert "variational" not in surfaces
    # Function words and hapax expressions carry no signal.
    assert "the" not in [surface.lower() for surface in surfaces]
    assert "posterior" not in surfaces  # only two occurrences


def test_glossary_prompt_carries_mined_candidates(monkeypatch):
    prompts = []

    def completion(messages, **kwargs):
        if kwargs.get("request_kind") == "glossary_review":
            return "[]"
        prompts.append(messages[1]["content"])
        return json.dumps([{"src": "tractable", "tgt": "可计算"}], ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        for paragraph in (
            "The posterior is tractable for this family.",
            "The marginal is not tractable in high dimensions.",
            "It remains tractable to estimate directly.",
        ):
            translator.terminology.collect(paragraph)
        instruction = translator.terminology.instruction("A tractable posterior.")
        assert len(prompts) == 1
        assert "Measured recurring expressions" in prompts[0]
        assert "tractable \u00d73" in prompts[0]
        assert "Exclude generic words" not in prompts[0]
        assert "tractable \u2192 可计算" in instruction
    finally:
        translator.gateway.close()


def test_glossary_review_corrects_and_drops_renderings(monkeypatch):
    # Selection fixes a rendering once and consistency amplifies
    # it: a direction error or a wrong sense becomes systematic,
    # and adherence rewards the wrong rendering for being used.
    # One bounded review per build re-judges Han renderings against
    # the term's own contexts; it may correct or drop, never add.
    review_prompts = []

    def completion(messages, **kwargs):
        if kwargs.get("request_kind") == "glossary_review":
            review_prompts.append(messages[1]["content"])
            return json.dumps(
                [
                    {
                        "src": "variational bound",
                        "verdict": "correct",
                        "tgt": "变分下界",
                        "evidence": "lower bound on the log likelihood",
                    },
                    {
                        "src": "terms",
                        "verdict": "drop",
                        "evidence": "the remaining terms vanish",
                    },
                    # Not under review: must be ignored, not added.
                    {"src": "hallucinated", "verdict": "correct", "tgt": "虚构"},
                ],
                ensure_ascii=False,
            )
        return json.dumps(
            [
                {"src": "variational bound", "tgt": "变分上界"},
                {"src": "terms", "tgt": "术语"},
                {"src": "diffusion model", "tgt": "扩散模型"},
                {"src": "ImageNet", "tgt": "ImageNet"},
            ],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translator.terminology.collect(
            "The variational bound is a lower bound on the log likelihood. "
            "The remaining terms vanish for the diffusion model on ImageNet."
        )
        instruction = translator.terminology.instruction(
            "The variational bound and the diffusion model."
        )
        assert translator.terminology.entries == [
            {"src": "variational bound", "tgt": "变分下界"},
            {"src": "diffusion model", "tgt": "扩散模型"},
            {"src": "ImageNet", "tgt": "ImageNet"},
        ]
        assert "变分上界" not in instruction
        assert translator.terminology.status == "complete"
        # Identity entries carry no rendering judgement and are not
        # sent for review; contexts from the paper are.
        assert translator.terminology.review == {
            "reviewed": 3,
            "corrected": 1,
            "dropped": 1,
        }
        assert "lower bound on the log likelihood" in review_prompts[0]
        assert '"src": "ImageNet"' not in review_prompts[0]
    finally:
        translator.gateway.close()


def test_glossary_review_failure_keeps_terms_and_reports_incomplete(monkeypatch):
    # A failed review must not lose the glossary (certain
    # inconsistency for a possible rendering error), but the
    # unreviewed state is reported, not hidden.
    def completion(messages, **kwargs):
        if kwargs.get("request_kind") == "glossary_review":
            raise RuntimeError("provider unavailable")
        return json.dumps([{"src": "diffusion model", "tgt": "扩散模型"}], ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translator.terminology.collect("The diffusion model generates samples.")
        instruction = translator.terminology.instruction("The diffusion model samples.")
        assert "diffusion model \u2192 扩散模型" in instruction
        assert translator.terminology.status == "incomplete"
        assert translator.terminology.review == {
            "reviewed": 0,
            "corrected": 0,
            "dropped": 0,
        }
    finally:
        translator.gateway.close()


def test_later_part_glossary_failure_keeps_existing_entries(monkeypatch):
    calls = []

    def completion(messages, **kwargs):
        calls.append(messages)
        if kwargs.get("request_kind") == "glossary_review":
            return "[]"
        if len(calls) == 1:
            return json.dumps([{"src": "diffusion model", "tgt": "扩散模型"}], ensure_ascii=False)
        raise RuntimeError("provider unavailable")

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translator.terminology.collect("The diffusion model generates samples.")
        translator.terminology.instruction("The diffusion model samples.")
        translator.terminology.collect("The variational bound tightens.")
        instruction = translator.terminology.instruction("The diffusion model again.")
        # The failed merge neither fails the task nor discards the
        # entries already guiding translation; it is reported.
        assert "diffusion model \u2192 扩散模型" in instruction
        assert translator.terminology.status == "incomplete"
        assert translator.terminology.entries == [{"src": "diffusion model", "tgt": "扩散模型"}]
        # The failed part's chunks are drained: following requests do
        # not retry the build and burn a request each.
        translator.terminology.instruction("The diffusion model once more.")
        assert len(calls) == 3  # build + review, then the failed build
    finally:
        translator.gateway.close()


def test_glossary_merge_respects_total_cap(monkeypatch):
    prompts = []

    def completion(messages, **kwargs):
        if kwargs.get("request_kind") == "glossary_review":
            return "[]"
        prompts.append(messages[1]["content"])
        return json.dumps(
            [
                {"src": "variational bound", "tgt": "变分界"},
                {"src": "score matching", "tgt": "分数匹配"},
            ],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translator.terminology._terms = [
            {"src": f"existing term {index}", "tgt": "已有术语"} for index in range(119)
        ]
        translator.terminology.collect(
            "The variational bound and score matching appear in the appendix."
        )
        translator.terminology.build()
        # The build is sized to the remaining room and the merged
        # table stops at the cap however much the model returns.
        assert "at most 1 terms" in prompts[0]
        assert translator.terminology.count == 120
        # At the cap, later chunks cost no further request.
        translator.terminology.collect("Score matching is revisited here.")
        translator.terminology.build()
        assert len(prompts) == 1
    finally:
        translator.gateway.close()
