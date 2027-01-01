import json

import pytest

from scisvc.classification.provenance import BibliographyProvenance, bibliography_row_key
from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.translation.term_candidates import _mine_term_candidates
from tests.translation.support import _term_chunk_prompt, _translator_with_completion


def test_term_chunks_cost_no_model_request_and_build_one_glossary(monkeypatch):
    calls = []

    def completion(messages, **kwargs):
        calls.append((messages, kwargs))
        return json.dumps(
            {
                "terms": [
                    ["Bayesian neural networks", "贝叶斯神经网络"],
                    ["hallucinated intervention", "虚构干预"],
                    ["AdamW", "AdamW 优化器"],
                    ["image classification", "图像分类"],
                    ["image classification", "图像分组"],
                ]
            },
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    for text in (
        "Bayesian neural networks estimate uncertainty for image classification.",
        "We use AdamW for model optimization.",
        "Bayesian neural networks estimate uncertainty for image classification.",
    ):
        response = translator.do_llm_translate(
            _term_chunk_prompt(text), {"request_json_mode": True}
        )
        assert response == "[]"
    # Chunks are data. A single request sees the combined evidence on first use.
    assert calls == []
    context = translator.terminology.context("Bayesian neural networks and AdamW are evaluated.")
    assert len(calls) == 1
    assert "paper terminology glossary" in calls[0][0][0]["content"]
    assert calls[0][1]["json_mode"] is True
    assert translator.terminology.status == "complete"
    # Only evidenced, non-conflicting terms survive, and only terms
    # occurring in the request source are injected.
    assert translator.terminology.entries == [
        {"src": "Bayesian neural networks", "tgt": "贝叶斯神经网络"},
        # A category noun glued to a proper name canonicalises
        # to the name itself.
        {"src": "AdamW", "tgt": "AdamW"},
    ]
    assert context["glossary"]["Bayesian neural networks"] == "贝叶斯神经网络"
    assert "AdamW" not in context["glossary"]
    assert "图像分类" not in context["glossary"].values()
    # A second request reuses the built glossary.
    assert translator.terminology.context("AdamW again.") == {}
    assert len(calls) == 1


def test_callback_order_does_not_change_glossary_request_or_paper_opening(monkeypatch):
    from scisvc.translation.source import punctuation_text

    header = "Recurrent expressions in the proceedings of our events. "
    first = header + "Zeta estimation separates two explanations for an observed outcome."
    last = header + "Alpha evaluation measures the agreement of three independent trials."
    unknown = "Analysis available only from an embedded figure."
    prompts = []

    def completion(messages, **kwargs):
        assert kwargs["request_kind"] == "glossary"
        prompts.append(messages)
        return '{"terms":[]}'

    for order in ((first, unknown, last), (last, first, unknown), (unknown, last, first)):
        translator = _translator_with_completion(monkeypatch, completion)
        translator.document_text = punctuation_text(
            first.replace("estimation", "esti-\nmation") + "\n" + last
        )
        for chunk in (*order, order[0]):
            translator.terminology.collect(chunk)
        translator.terminology.build()
    assert len(prompts) == 3 and prompts[0] == prompts[1] == prompts[2]
    prompt = prompts[0][-1]["content"]
    assert (
        prompt.index("Zeta estimation")
        < prompt.index("Alpha evaluation")
        < prompt.index("Analysis available")
    )
    assert prompt.count("Zeta estimation") == 1


def test_bibliography_chunks_never_enter_glossary_prompt(monkeypatch):
    # Preserve ownership is decided once: a chunk document
    # structure proves is bibliography is retained whole in
    # translation, so it must not re-enter a model prompt through
    # term extraction -- including a merged chunk carrying many
    # entries at once. Body chunks still build the glossary.
    calls = []

    def completion(messages, **kwargs):
        calls.append(messages)
        return json.dumps(
            {"terms": [["Bayesian neural networks", "贝叶斯神经网络"]]},
            ensure_ascii=False,
        )

    reference = (
        "[2] Dzmitry Bahdanau, Kyunghyun Cho, and Yoshua Bengio. "
        "Neural machine translation by jointly learning to align and "
        "translate. CoRR, abs/1409.0473, 2014."
    )
    translator = _translator_with_completion(monkeypatch, completion)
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
    translator.terminology.context("Bayesian neural networks are evaluated.")
    assert len(calls) == 1
    prompt = calls[0][1]["content"]
    assert "Bayesian neural networks estimate uncertainty." in prompt
    assert "Bahdanau" not in prompt
    assert translator.terminology.status == "complete"


def test_malformed_glossary_does_not_inject_unsupported_guidance(monkeypatch):
    def completion(_messages, **_kwargs):
        return '{"src": "invented"}'

    translator = _translator_with_completion(monkeypatch, completion)
    translator.do_llm_translate(
        _term_chunk_prompt("Bayesian neural networks."),
        {"request_json_mode": True},
    )
    assert translator.terminology.context("Bayesian neural networks.") == {}
    assert translator.terminology.status == "incomplete"
    assert translator.terminology.entries == []


def test_malformed_entries_do_not_discard_independent_attested_terms(monkeypatch):
    def completion(*args, **kwargs):
        return json.dumps(
            {
                "terms": [
                    ["retrieval", "检索"],
                    ["无来源"],
                    ["retrieval", []],
                    ["encoder", "编码器"],
                    ["decoder", "解码器", True],
                    None,
                    ["  ", "空"],
                    ["encoder", "编码模块"],
                    ["ranking", "排序"],
                    ["not in source", "无依据"],
                ]
            }
        )

    session = _translator_with_completion(monkeypatch, completion)
    text = "The encoder and decoder support retrieval and ranking."
    session.terminology.collect(text)
    context = session.terminology.context(text)
    assert session.terminology.status == "incomplete"
    assert context["glossary"] == {"retrieval": "检索", "ranking": "排序"}
    assert len(session.terminology.entries) == 2


def test_later_part_terms_merge_into_glossary(monkeypatch):
    # The engine translates in 20-page parts: part-0's build must not
    # freeze the glossary, or appendix terminology from later parts
    # never enters the table the whole paper is guided by. A later
    # part costs one further bounded build, merged with the entries
    # already injected keeping their rendering.
    responses = [
        [["diffusion model", "扩散模型"]],
        [
            # Same source term, different rendering: the rendering
            # already used for the first part stands.
            ["diffusion model", "扩散式模型"],
            ["variational bound", "变分界"],
        ],
    ]
    prompts = []

    def completion(messages, **kwargs):
        prompts.append(messages[1]["content"])
        return json.dumps({"terms": responses[len(prompts) - 1]}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    translator.terminology.collect("The diffusion model generates samples.")
    context = translator.terminology.context("The diffusion model samples.")
    assert context["glossary"]["diffusion model"] == "扩散模型"
    assert len(prompts) == 1

    # A later part starts: its chunks queue for a merge build on
    # the next translation request.
    translator.terminology.collect("The variational bound tightens the diffusion model objective.")
    context = translator.terminology.context("The variational bound and the diffusion model.")
    assert len(prompts) == 2
    assert translator.terminology.status == "complete"
    assert translator.terminology.entries == [
        {"src": "diffusion model", "tgt": "扩散模型"},
        {"src": "variational bound", "tgt": "变分界"},
    ]
    assert context["glossary"]["variational bound"] == "变分界"
    assert "扩散式模型" not in context["glossary"].values()
    # The merge build is told what already exists so it selects
    # only additional terms instead of re-proposing the table.
    assert "diffusion model \u2192 扩散模型" in prompts[1]
    assert "do not repeat them" in prompts[1]

    # The same chunk arriving again (repeated caption) is not a
    # new part and costs no further request.
    translator.terminology.collect("The variational bound tightens the diffusion model objective.")
    translator.terminology.context("The variational bound again.")
    assert len(prompts) == 2


def test_glossary_build_retries_until_term_chunks_arrive(monkeypatch):
    calls = []

    def completion(messages, **kwargs):
        calls.append(messages)
        return json.dumps(
            {"terms": [["Bayesian neural networks", "贝叶斯神经网络"]]},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    # A translation request before any term chunk must not freeze
    # an empty glossary for the rest of the task.
    assert translator.terminology.context("Bayesian neural networks.") == {}
    assert calls == []
    translator.do_llm_translate(
        _term_chunk_prompt("Bayesian neural networks estimate uncertainty."),
        {"request_json_mode": True},
    )
    context = translator.terminology.context("Bayesian neural networks.")
    assert "贝叶斯神经网络" in context["glossary"].values()
    assert translator.terminology.status == "complete"


def test_retained_name_uses_document_spelling_without_hiding_untranslated_prose(monkeypatch):
    def completion(messages, **kwargs):
        return json.dumps(
            {
                "terms": [
                    ["river stone", "River Stone"],
                    ["Better Accuracy", "Better Accuracy"],
                    ["Two Views", "两种视图"],
                ]
            }
        )

    translator = _translator_with_completion(monkeypatch, completion)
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


def test_only_the_matching_row_gets_a_phrase_with_a_protected_abbreviation(monkeypatch):
    from scisvc.glossary import _term_excerpts
    from scisvc.translation.routing import plan_batch

    translator = _translator_with_completion(monkeypatch, lambda *_: pytest.fail("no model call"))
    translator.terminology._terms = [{"src": "inference with PCA", "tgt": "采用 PCA 推断"}]
    rows = [
        {"id": 1, "input": "We evaluate inference with PCA."},
        {"id": 2, "input": "We evaluate inference with SVM."},
    ]
    a, b = plan_batch(translator, rows).model_rows
    assert a["input"] == "We evaluate inference with [[V1]]."
    assert a["notation"] == {"V1": "PCA"}
    assert a["glossary"] == {"inference with PCA": "采用 PCA 推断"}
    assert b["notation"] == {"V2": "SVM"}
    assert "glossary" not in b
    role, data = translator.prompt(a["input"], {"[[V1]]": "PCA"})
    assert "PCA" not in role["content"] and "采用 PCA 推断" not in role["content"]
    assert data["content"].count("[[V1]]") == 1
    assert "采用 PCA 推断" in data["content"]
    source = "Initial inference with PCA." + " More details." * 2000 + "Final inference with PCA."
    excerpts = _term_excerpts(source, ["PCA", "inference with PCA"])
    assert excerpts.count("Initial") == excerpts.count("Final") == 1
    assert len(excerpts) < 1600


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


def test_technical_nouns_keep_internal_connectors_and_qualified_heads():
    text = "\n\n".join(
        f"{start} a mixture of experts with language {noun}. We study sums of squares."
        for start, noun in (("Fit", "models"), ("Compare", "models"), ("Build", "model"))
    )
    candidates = dict(_mine_term_candidates(text))
    assert candidates["mixture of experts"] == candidates["sums of squares"] == 3
    assert candidates["language models"] == 3
    assert not {"experts", "mixture", "language", "of", "models", "we study"} & candidates.keys()
    noise = ("We train the models. We use a new model. The sum of the data is small.\n\n") * 4
    assert _mine_term_candidates(noise) == [("sum", 4)]
    truncated = ("Inspect the effects of short sequences.\n\n") * 3
    assert "effects of short" not in dict(_mine_term_candidates(truncated))


def test_glossary_prompt_carries_mined_candidates(monkeypatch):
    prompts = []

    def completion(messages, **kwargs):
        prompts.append(messages[1]["content"])
        return json.dumps({"terms": [["tractable", "可计算"]]}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    for paragraph in (
        "The posterior is tractable for this family.",
        "The marginal is not tractable in high dimensions.",
        "It remains tractable to estimate directly.",
    ):
        translator.terminology.collect(paragraph)
    context = translator.terminology.context("A tractable posterior.")
    assert len(prompts) == 1
    assert "\n\nPaper excerpts:\n" in prompts[0]
    assert "Measured recurring expressions" in prompts[0]
    assert "tractable \u00d73" in prompts[0]
    assert "Exclude generic words" not in prompts[0]
    assert context["glossary"]["tractable"] == "可计算"


def test_cited_names_are_not_technical_terms_even_when_they_are_common_nouns(monkeypatch):
    prompts = []

    def completion(messages, **kwargs):
        prompts.append(messages[1]["content"])
        return json.dumps(
            {"terms": [["Stone", "石头"], ["graph", "图"], ["vector norm", "向量范数"]]}
        )

    translator = _translator_with_completion(monkeypatch, completion)
    for year in (2018, 2019, 2020):
        translator.terminology.collect(
            f"Stone ({year}) examined the graph. A vector (Jones et al., 2014; Stone, {year}) norm."
        )
    assert translator.terminology.build() == [{"src": "graph", "tgt": "图"}]
    assert len(prompts) == 1
    assert "Stone" not in prompts[0] and "graph ×3" in prompts[0]
    assert "vector … norm" in prompts[0]


def test_only_pure_styles_allow_a_term_to_span_an_unreadable_slot(monkeypatch):
    def completion(*args, **kwargs):
        return json.dumps({"terms": [["vector norm", "向量范数"]]})

    terms = _translator_with_completion(monkeypatch, completion).terminology
    terms.collect("The vector norm is bounded.")
    prompt = "A vector[[V1]]norm."
    assert terms.context(prompt, {"[[V1]]": "</style><style id='2'>"})["glossary"] == {
        "vector norm": "向量范数"
    }
    for value in ("(Stone, 2021)", "{v16}", "<style id='2'>3</style>"):
        assert "glossary" not in terms.context(prompt, {"[[V1]]": value})


def test_glossary_keeps_unknown_glyphs_out_of_counts_excerpts_and_admission(monkeypatch):
    prompts = []

    def completion(messages, **kwargs):
        prompts.append(messages[1]["content"])
        return json.dumps(
            {"terms": [["cid", "编号"], ["vector norm", "向量范数"], ["centroid", "质心"]]}
        )

    translator = _translator_with_completion(monkeypatch, completion)
    for index in range(4):
        translator.terminology.collect(
            f"Vector(cid:{index})norm near centroid ( cid: {index} ). "
            f"We use PCA with the centroid {{v{index}}}."
        )
    translator.terminology.labels["(cid:17)"] = 4
    assert translator.terminology.build() == [{"src": "centroid", "tgt": "质心"}]
    assert len(prompts) == 1
    prompt = prompts[0]
    assert "at most 12 terms" in prompt
    assert "cid" not in prompt and "{v" not in prompt
    assert "Vector … norm" in prompt and "centroid ×8" in prompt
    assert "PCA" in prompt and "PCA ×" not in prompt
    assert translator.terminology.context("The centroid {v1}")["glossary"] == {"centroid": "质心"}


def test_later_part_glossary_failure_keeps_existing_entries(monkeypatch):
    calls = []

    def completion(messages, **kwargs):
        calls.append(messages)
        if len(calls) == 1:
            return json.dumps({"terms": [["diffusion model", "扩散模型"]]}, ensure_ascii=False)
        return "not JSON"

    translator = _translator_with_completion(monkeypatch, completion)
    translator.terminology.collect("The diffusion model generates samples.")
    translator.terminology.context("The diffusion model samples.")
    translator.terminology.collect("The variational bound tightens.")
    context = translator.terminology.context("The diffusion model again.")
    # The failed merge neither fails the task nor discards the
    # entries already guiding translation; it is reported.
    assert context["glossary"]["diffusion model"] == "扩散模型"
    assert translator.terminology.status == "incomplete"
    assert translator.terminology.entries == [{"src": "diffusion model", "tgt": "扩散模型"}]
    # The failed part's chunks are drained: following requests do
    # not retry the build and burn a request each.
    translator.terminology.context("The diffusion model once more.")
    assert len(calls) == 2


def test_glossary_merge_respects_total_cap(monkeypatch):
    prompts = []

    def completion(messages, **kwargs):
        prompts.append(messages[1]["content"])
        return json.dumps(
            {
                "terms": [
                    ["variational bound", "变分界"],
                    ["score matching", "分数匹配"],
                ]
            },
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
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
    assert len(translator.terminology.entries) == 120
    # At the cap, later chunks cost no further request.
    translator.terminology.collect("Score matching is revisited here.")
    translator.terminology.build()
    assert len(prompts) == 1


def test_acknowledged_glossary_truncation_keeps_agreed_terms_without_repeating(monkeypatch):
    calls = []

    def completion(messages, **_):
        calls.append(messages)
        if len(calls) == 1:
            return '{"terms":[["recurrence relation","递推关系"]]}'
        raise ServiceError("MODEL_OUTPUT_TRUNCATED", "Too long", 422)

    session = _translator_with_completion(monkeypatch, completion)
    terms = session.terminology
    terms.collect("We prove a recurrence relation.")
    assert terms.build() == [{"src": "recurrence relation", "tgt": "递推关系"}]
    terms.collect("We derive a probability bound.")
    for _ in range(2):
        assert terms.context("A recurrence relation.")["glossary"] == {
            "recurrence relation": "递推关系"
        }
    assert len(calls) == 2
    assert terms.status == "incomplete"


@pytest.mark.parametrize("code", ["TASK_CANCELLED", "PROVIDER_TIMEOUT", "MODEL_BUDGET_EXCEEDED"])
def test_optional_glossary_does_not_swallow_dispatch_failures(monkeypatch, code):
    def interrupted(*args, **kwargs):
        raise ServiceError(code, "Job stopped", 502)

    translator = _translator_with_completion(monkeypatch, interrupted)
    translator.terminology.collect("The probability model is trained once.")
    with pytest.raises(ServiceError) as exc:
        translator.terminology.context("The probability model.")
    assert exc.value.code == code


def test_comparisons_in_separate_paragraphs_do_not_erase_intervening_terms():
    from scisvc.glossary import _term_excerpts

    source = (
        "For x < y.\n\nThe momentum correction is required.\n\n"
        "We apply momentum correction twice.\n\n"
        "No momentum correction is needed here.\n\nFor z > 0."
    )
    assert ("momentum correction", 3) in _mine_term_candidates(source)
    assert _term_excerpts(source, ["momentum correction"]).count("momentum correction") == 3


def test_glossary_matches_a_regular_inflection_only_in_its_phrase():
    from scisvc.translation.term_candidates import row_terms

    terms = [
        {"src": "linear solvers", "tgt": "线性求解器"},
        {"src": "policy", "tgt": "策略"},
        {"src": "classes", "tgt": "类别"},
        {"src": "PCA", "tgt": "PCA"},
    ]
    assert row_terms("A linear solver for these policies and one class.", terms) == {
        "linear solver": "线性求解器",
        "policies": "策略",
        "class": "类别",
    }
    assert not row_terms("A nonlinear solver for a different classification.", terms)
    # A rendering selected for a specific form takes precedence.
    terms.append({"src": "policies", "tgt": "政策"})
    assert row_terms("Two policies.", terms) == {"policies": "政策"}


def test_a_late_glossary_uses_the_aligned_reading_already_in_the_document(monkeypatch):
    def complete(messages, **kwargs):
        return json.dumps({"terms": [["Cross-domain retrieval", "跨域检索"]]})

    session = _translator_with_completion(monkeypatch, complete)
    session.translations.remember("4.2. Cross-domain retrieval", "title", "4.2. 跨领域检索")
    session.translations.remember(
        "We evaluate cross-domain retrieval.", "plain text", "我们评估跨领域检索的效果。"
    )
    session.terminology.collect("A.3. Cross-domain retrieval")
    assert session.terminology.context("Cross-domain retrieval") == {
        "glossary": {"Cross-domain retrieval": "跨领域检索"}
    }


def test_repeated_table_labels_are_validated_and_isolated_from_prose(monkeypatch):
    requests = []

    def complete(messages, **kw):
        requests.append(kw["request_kind"])
        return json.dumps({"terms": [["Batch size", "批量大小"]]})

    session = _translator_with_completion(monkeypatch, complete)
    session.terminology.collect("Training procedure.")
    session.terminology.labels.update(["Batch size", "Batch size", "Unused"])
    from tests.translation.support import _batch_prompt

    for _ in range(2):
        rows = [dict(id=2, input="Batch size", layout_label="fallback_line")]
        result = session.do_llm_translate(_batch_prompt(rows), {"request_json_mode": True})
        assert json.loads(result) == [{"id": 2, "output": "批量大小"}]
    assert requests == ["glossary"]
    assert (
        session.terminology.label("Batch size in tokens", "fallback_line", reference=False) is None
    )
    assert session.terminology.context("The batch size depends on memory.") == {}
    assert session.terminology.adherence() is None


def test_only_a_complete_binary_column_establishes_both_short_labels(monkeypatch):
    from types import SimpleNamespace

    from scisvc.classification.decision import classify_row
    from scisvc.translation.grids import label_candidates

    def collect(column, *, heading="Active"):
        session = _translator_with_completion(monkeypatch, lambda *_a, **_kw: pytest.fail())
        table = SimpleNamespace(cls=0, xyxy=[0, 0, 175, 100])
        result = SimpleNamespace(names={0: "table"}, boxes=[table])
        words = [
            (x, y, x + 32, y + 10, text, row, col, 0)
            for row, label in enumerate([heading, *column])
            for y in [5 + 16 * row]
            for col, (x, text) in enumerate([(10, str(row)), (80, label)])
        ]
        session.terminology.collect_labels(label_candidates(result, words))
        return session.terminology

    def cell(terms, text):
        return terms.label(text, "table_cell", reference=False)

    terms = collect(["Yes", "No", "No"])
    assert (cell(terms, "Yes"), cell(terms, "No")) == ("是", "否")
    assert cell(terms, "No.") is None and cell(terms, "NO") is None
    assert terms.label("No", "table_cell", reference=True) is None
    assert terms.context("No further attempts were made.") == {}
    terms.collect_labels([("No", False)])
    assert (cell(terms, "Yes"), cell(terms, "No")) == ("Yes", "No")
    assert cell(collect(["Yes", "Pending", "No"]), "No") is None
    assert cell(collect(["Yes", "Yes"], heading="No"), "No") is None
    assert cell(collect(["NO", "YES"]), "NO") is None
    for code in ("Id", "No", "en", "hi", "ms", "LR", "zh"):
        for label in ("fallback_line", "table_cell"):
            assert classify_row(code, label).preserve


def test_factor_context_keeps_relative_values_distinct_from_a_decay_coefficient(monkeypatch):
    t = _translator_with_completion(monkeypatch, lambda *a, **kw: "[]")

    def note(source):
        text, markers = t._protect_engine_input(source)
        return t.terminology.context(text, markers).get("notation", {})

    assert "原值" in note("It cannot increase more than a factor of 4.")["V1"]
    assert not note("Use a decay factor of 4.")
    assert not note("Costs fall by a factor of 2.")
    assert "原值" in note("It is non-decreasing and increases by at most a factor of 5.")["V1"]
    assert not note("The cost can increase or decrease by a factor of 2.")


def test_confirmed_chinese_term_with_model_added_english_needs_no_new_request(monkeypatch):
    from scisvc.translation.paragraphs import validate_candidate

    source = "We evaluate the signal generator on the training split."
    english = "我们在训练集上评估信号生成器（signal generator）。"
    translator = _translator_with_completion(
        monkeypatch, lambda *a, **kw: pytest.fail("model call")
    )
    translator.terminology._terms = [{"src": "signal generator", "tgt": "信号生成器"}]
    # A raw English phrase still fails the ordinary translation gate.
    with pytest.raises(ServiceError, match="untranslated English"):
        validate_paragraph(source, english, required=True)
    translated = validate_candidate(translator, source, source, english, {})
    assert translated == "我们在训练集上评估信号生成器。"


@pytest.mark.parametrize(
    ("source", "target", "expected"),
    [
        ("Test the control module.", "测试控制模块(control module)。", "测试控制模块。"),
        ("Test another module.", "测试控制模块（control module）。", None),
        ("Test the control modules.", "测试控制模块（control module）。", None),
        ("Remove the control module.", "删除控制模块（control module failed）。", None),
        ("Replace control module.", "替换其他部件（control module）。", None),
        ("Replace control module.", "替换控制模块（control module)。", None),
        ("We read (control module).", "我们阅读控制模块（control module）。", None),
        ('We read "control module".', "我们阅读控制模块（control module）。", None),
        ("We report 2 units.", "我们报告两件（2 units）。", None),
        ("The label is ABC.", "标签是标记（ABC）。", None),
        ("Run control module.", "控制模块的输出为 control module。", None),
    ],
)
def test_only_an_added_exact_gloss_can_be_reduced(monkeypatch, source, target, expected):
    t = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    t.terminology._terms = [
        {"src": "control module", "tgt": "控制模块"},
        {"src": "2 units", "tgt": "两件"},
        {"src": "ABC", "tgt": "标记"},
    ]
    assert t.terminology.collapse_glosses(source, target) == (expected or target)


def test_added_glosses_use_the_same_printed_forms_as_the_translation(monkeypatch):
    from scisvc.translation.paragraphs import validate_candidate

    t = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    t.terminology._terms = [
        {"src": "control module", "tgt": "控制模块"},
        {"src": "signal generator", "tgt": "信号发生器"},
        {"src": "array", "tgt": "阵列"},
    ]
    source = "The control modules use signal generator arrays."
    draft = "控制模块（control modules）使用信号发生器阵列（signal generator arrays）。"
    with pytest.raises(ServiceError, match="mostly unchanged"):
        validate_paragraph(source, draft, required=True)
    assert validate_candidate(t, source, source, draft, {}) == "控制模块使用信号发生器阵列。"


@pytest.mark.parametrize(
    ("source", "draft"),
    [
        ("Test signal generators.", "测试信号发生器（signal generator）。"),
        ("Test signal generator arrays.", "测试信号发生器（signal generator arrays）。"),
        ("Test signal generator arrays.", "测试阵列信号发生器（signal generator arrays）。"),
        ("Test signal generator arrays.", "测试信号发生器阵列（signal generator arrays failed）。"),
        ("Test signal generators and arrays.", "测试信号发生器阵列（signal generator arrays）。"),
        ("Test (signal generator arrays).", "测试信号发生器阵列（signal generator arrays）。"),
        ("Test the label “signal generators”.", "测试标签信号发生器（signal generators）。"),
        ("Test the label 'signal generators'.", "测试标签信号发生器（signal generators）。"),
        ("Test the label `signal generators`.", "测试标签信号发生器（signal generators）。"),
        ("Test signal generator arrays.", "测试信号发生器阵列（signal generators）。"),
        ("Test phase shifts.", "测试相位转移（phase shifts）。"),
    ],
)
def test_glosses_require_the_full_literal_and_an_unambiguous_phrase(monkeypatch, source, draft):
    t = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    t.terminology._terms = [
        {"src": "signal generator", "tgt": "信号发生器"},
        {"src": "array", "tgt": "阵列"},
        {"src": "phase", "tgt": "相位"},
        {"src": "shift", "tgt": "转移"},
    ]
    assert t.terminology.collapse_glosses(source, draft) == draft


def test_compound_translation_owns_its_gloss_even_when_the_parts_are_attested(monkeypatch):
    t = _translator_with_completion(monkeypatch, lambda *a, **kw: pytest.fail("model call"))
    t.terminology._terms = [
        {"src": "signal generator", "tgt": "信号发生器"},
        {"src": "array", "tgt": "阵列"},
        {"src": "signal generator array", "tgt": "信号源阵列"},
    ]
    source = "Arrange signal generator arrays, using one signal generator per array."
    draft = "排列信号发生器阵列（signal generator arrays），每个阵列使用一个信号发生器。"
    assert t.terminology.collapse_glosses(source, draft) == draft
