import json
import re

import pytest

from scisvc.classification.rows import normalize_text
from scisvc.classification.surface import DocumentVocabulary
from scisvc.errors import ServiceError
from tests.translation.support import _batch_prompt, _batch_texts, _translator_with_completion


def test_fallback_translation_uses_preceding_context_for_split_prose(monkeypatch):
    preceding = "The regularization term r is proper"
    fragment = "lower-semicontinuous, and \u03bc-convex on X, \u03bc \u2265 0."
    expected = (
        "\u4e0b\u534a\u8fde\u7eed\u7684\uff0c\u4e14\u5728 X \u4e0a\u4e3a \u03bc-\u51f8\uff0c\u03bc "
        "\u2265 0\u3002"
    )
    request = (
        "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n"
        + json.dumps(
            [
                {"id": 0, "input": preceding, "layout_label": "plain text"},
                {"id": 1, "input": fragment, "layout_label": "plain text"},
            ],
            ensure_ascii=False,
        )
    )
    prompts = []
    systems = []

    def completion(messages, *, json_mode=False):
        content = messages[-1]["content"]
        prompts.append(content)
        systems.append(messages[0]["content"])
        if "preceding_context" not in content:
            # The pair first merges into one semantic unit; this stub
            # fails that unit (and its bounded repair) so the
            # single-row fallback, with preceding context, is what
            # rescues the fragment.
            if "expected_markers" in content:
                return json.dumps({"translation": ""}, ensure_ascii=False)
            return ""
        assert "preceding_context" in content
        assert preceding in content
        assert "lower-semicontinuous" in content
        request_data = json.loads(content.split("\n\n", 1)[1])
        marker = re.search(r"\[\[V[1-9][0-9]*\]\]", request_data["target_fragment"]).group()
        translated = (
            "\u4e0b\u534a\u8fde\u7eed\u7684\uff0c\u4e14\u5728 X \u4e0a\u4e3a "
            "\u03bc-\u51f8\uff0c\u03bc \u2265 "
        )
        return f"{translated}{marker}\u3002"

    translator = _translator_with_completion(monkeypatch, completion)
    with pytest.raises(ServiceError):
        translator.do_llm_translate(request, {"request_json_mode": True})
    translated = translator.do_translate(fragment)

    assert translated == expected
    assert len(prompts) >= 2
    assert any("one continuous paragraph" in system for system in systems)
    assert "preceding_context" in prompts[-1]


def test_margin_stays_with_a_list_item_when_the_claim_crosses_a_page(monkeypatch):
    first = "In the final experiment the control group showed the lowest"
    second = "variance, while the treatment group showed the highest variance."
    answer = "在最后的实验中，对照组的方差最低，而处理组的方差最高。"
    rows = [
        {
            "id": 2,
            "input": "{v5}" + first,
            "layout_label": "plain text",
            "formula_placeholders_hint": "{'{v5}': '•'}",
        },
        {"id": 3, "input": second, "layout_label": "plain text"},
        {"id": 4, "input": "The results agree across studies.", "layout_label": "plain text"},
    ]
    messages_seen = []

    def complete(messages, *, request_kind, **kwargs):
        if request_kind == "paragraph_batch":
            assert "Trial overview" in messages[-1]["content"]
            return json.dumps({"4": "各项研究的结果一致。"})
        assert request_kind == "paragraph_continuation"
        messages_seen.append(messages[-1]["content"])
        return answer

    session = _translator_with_completion(monkeypatch, complete)
    vocabulary = session.document_vocabulary
    vocabulary.prefixes = {vocabulary.prefix_key("•", first)}
    prompt = _batch_prompt(rows).replace(
        "## Here is", "## Contextual Hints for Better Translation\nTrial overview\n## Here is"
    )
    for _ in range(2):
        pieces = json.loads(session.do_llm_translate(prompt, {"request_json_mode": True}))
        assert [part["id"] for part in pieces] == [2, 3, 4]
        assert pieces[0]["output"].startswith("{v5}")
        assert pieces[1]["output"].strip()
        assert "".join(part["output"] for part in pieces[:2]) == "{v5}" + answer
        assert pieces[2]["output"] == "各项研究的结果一致。"
    assert len(messages_seen) == 1
    assert first + " " + second in messages_seen[0]
    assert "•" not in messages_seen[0] and "[[" not in messages_seen[0]


def test_a_new_margin_starts_a_new_item_even_if_the_first_word_is_lowercase(monkeypatch):
    from scisvc.translation.routing import plan_batch

    bodies = ["evaluate all methods under the same conditions", "compare held out results"]
    rows = [
        {
            "id": i,
            "input": "{v1}" + text,
            "layout_label": "plain text",
            "formula_placeholders_hint": "{'{v1}': '•'}",
        }
        for i, text in enumerate(bodies)
    ]
    session = _translator_with_completion(monkeypatch, lambda *_: pytest.fail("model call"))
    vocabulary = session.document_vocabulary
    vocabulary.prefixes = {vocabulary.prefix_key("•", text) for text in bodies}
    plan = plan_batch(session, rows)
    assert not plan.continuation_groups
    assert [r["input"] for r in plan.model_rows] == bodies
    assert plan.contexts[1].preceding is None


def test_continuation_pair_translates_as_one_semantic_unit(monkeypatch):
    # Adam gen-1925: "50% dropout ... during / training" sliced at
    # the page boundary; per-slice translation and per-slice number
    # checks stranded the 50% on the wrong side of the boundary.
    # The pair merges, validates as one paragraph, and the value
    # may land in either slice when Chinese word order moves it.
    first = "The dropout noise with a rate of 50% is applied during"
    second = (
        "training to prevent over-fitting and to improve generalization "
        "on every held-out review in the corpus."
    )
    requests = []

    def completion(messages, *, json_mode=False):
        requests.append(messages)
        user = messages[-1]["content"]
        assert "## Here is the input:" not in user
        markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", user)
        assert len(markers) == 1
        return (
            "在训练期间施加噪声，以防止过拟合，并提高语料中每条留出评论上的"
            f"泛化能力，其比例为{markers[0]}。"
        )

    translator = _translator_with_completion(monkeypatch, completion)
    result = json.loads(
        translator.do_llm_translate(
            _batch_prompt(
                [
                    {"id": 0, "input": first, "layout_label": "plain text"},
                    {"id": 1, "input": second, "layout_label": "plain text"},
                ]
            ),
            {"request_json_mode": True},
        )
    )
    memory = translator.translations
    assert memory.lookup(first, "plain text") is None
    assert memory.lookup(second, "plain text") is None
    repeated = [
        {"id": 7, "input": first, "layout_label": "plain text"},
        {"id": 8, "input": second, "layout_label": "plain text"},
    ]
    cached = json.loads(
        translator.do_llm_translate(_batch_prompt(repeated), {"request_json_mode": True})
    )
    assert memory.continuation([repeated[0], dict(repeated[1], input="another section")]) is None
    assert memory.continuation([repeated[0], dict(repeated[1], layout_label="abandon")]) is None

    assert len(requests) == 1
    system, user = requests[0][0]["content"], requests[0][-1]["content"]
    assert "one continuous paragraph" in system
    assert "Structure Rules" not in system + user
    assert "Do NOT merge" not in system + user
    assert "during training" in user
    parts = [row["output"] for row in result]
    expected = (
        "在训练期间施加噪声，以防止过拟合，并提高语料中每条留出评论上的泛化能力，其比例为 50%。"
    )
    assert "".join(parts) == expected
    assert all(part.strip() for part in parts)
    # The value crossed the layout boundary into the second slice;
    # conservation holds over the merged unit, not per slice.
    assert "50%" not in parts[0]
    assert "50%" in parts[1]
    assert cached == [{"id": 7, "output": parts[0]}, {"id": 8, "output": parts[1]}]
    assert memory.pairs() == [(first + " " + second, expected)]


def test_a_numbered_label_after_a_sentence_is_not_a_decimal():
    from scisvc.translation.continuations import _continuation_shape

    assert not _continuation_shape("near several towns.", "10 bins")
    assert not _continuation_shape("Is the value correct?", "30 samples in each class")
    assert _continuation_shape("decreased to 4.", "7 percent on average")
    assert not _continuation_shape("round r.", "13: for each sample")
    assert not _continuation_shape("for each sample", "<style>14: </style>update weights")
    assert _continuation_shape("We use a class imbalance ratio of", "50:1 for testing.")


@pytest.mark.parametrize("separator", ["-", "\u00ad"])
def test_name_can_wrap_before_an_uppercase_word_without_opening_a_new_sentence(separator):
    from scisvc.translation.continuations import _continuation_shape, joined_source

    first = "We validate our predictions using the held-out set of Cross" + separator
    following = "Domain with no extra training."
    assert _continuation_shape(first, following)
    assert joined_source([{"input": first}, {"input": following}], None) == (
        "We validate our predictions using the held-out set of Cross-Domain with no extra training."
    )
    assert not _continuation_shape(first[:-1] + " " + separator, following)
    assert not _continuation_shape("The resulting difference is x-", "Y in this example.")
    assert not _continuation_shape(first, "14: Update the embeddings.")
    assert not _continuation_shape(first, "{v1} Domain with no extra training.")


def test_continuation_seam_word_reaches_the_model_whole(monkeypatch):
    # CLIP gen-2320: merged requests read "more of-ten",
    # "super-<marker><marker>vision", "pre-<marker><marker>training"
    # because the separately protected slices were concatenated.
    # The joined paragraph is protected once, after the seam word
    # is restored; a compound the document attests hyphenated
    # ("pre-training") keeps its hyphen.
    cases = [
        (
            "The classifier outperforms this baseline slightly more of-",
            "ten than not and wins on many held-out datasets in the corpus.",
            "more often than not",
            "该分类器在语料的许多留出数据集上胜率更高，表现优于这一基线。",
        ),
        (
            "<style id='1'>All these approaches are learning from natural language super-</style>",
            "<style id='1'>vision</style> and the methods improve with more data from the web.",
            "natural language supervision",
            "所有这些方法都从自然语言监督中学习，网络数据越多效果越好。",
        ),
        (
            "While earlier work in this area focused on pre-",
            "training as a transfer method for language models in many tasks.",
            "focused on pre-training as",
            "该领域的早期工作聚焦于将预训练作为语言模型的迁移方法。",
        ),
    ]
    for first, second, expected_phrase, translation in cases:
        requests = []

        def completion(messages, *, json_mode=False, requests=requests, text=translation):
            requests.append(messages)
            markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", messages[-1]["content"])
            if len(markers) >= 2:
                head, sep, tail = text.partition("，")
                return markers[0] + head + sep + markers[1] + tail
            return "".join(markers) + text

        translator = _translator_with_completion(monkeypatch, completion)
        translator.document_vocabulary = DocumentVocabulary.from_document_text(
            "pre-training is an efficient task, often with compromises"
        )
        result = json.loads(
            translator.do_llm_translate(
                _batch_prompt(
                    [
                        {"id": 0, "input": first, "layout_label": "plain text"},
                        {"id": 1, "input": second, "layout_label": "plain text"},
                    ]
                ),
                {"request_json_mode": True},
            )
        )
        assert len(requests) == 1
        user = requests[0][-1]["content"]
        assert expected_phrase in user
        assert not re.search(r"[A-Za-z]-\[\[V", user)
        assert "of-ten" not in user and "super-" not in user
        assert all(row["output"].strip() for row in result)


def test_ordinary_neighbours_do_not_merge(monkeypatch):
    cases = [
        (
            "The model improves accuracy on the held-out set.",
            "Training uses noise for every review in the corpus.",
        ),
        (
            "The model improves accuracy during",
            "Training uses noise for every review in the corpus.",
        ),
        # Short adjacent labels share the continuation shape but are
        # separate entities, not slices of one sentence.
        ("Rule-based questions", "general questions"),
    ]
    for first, second in cases:
        requests = []

        def completion(messages, *, json_mode=False, requests=requests):
            requests.append(messages)
            rows = _batch_texts(messages[-1]["content"])
            assert list(rows) == [0, 1]
            return json.dumps(
                {0: "该模型提高了留出集上的准确率。", 1: "训练对语料中的每条评论使用噪声。"},
                ensure_ascii=False,
            )

        translator = _translator_with_completion(monkeypatch, completion)
        result = json.loads(
            translator.do_llm_translate(
                _batch_prompt(
                    [
                        {"id": 0, "input": first, "layout_label": "plain text"},
                        {"id": 1, "input": second, "layout_label": "plain text"},
                    ]
                ),
                {"request_json_mode": True},
            )
        )
        assert len(requests) == 1
        assert "one continuous paragraph" not in requests[0][0]["content"]
        assert [row["output"] for row in result] == [
            "该模型提高了留出集上的准确率。",
            "训练对语料中的每条评论使用噪声。",
        ]


def test_only_a_document_boundary_can_override_a_continuation(monkeypatch):
    first = "The dropout noise is applied to the features during"
    second = "training to prevent over-fitting in every run"
    for mode in ("preserved", "cached", "fresh"):
        requests = []

        def completion(messages, *, json_mode=False, requests=requests):
            requests.append(messages)
            if "one continuous paragraph" in messages[0]["content"]:
                return "每次训练时都对特征施加随机失活噪声，防止模型过拟合。"
            rows = _batch_texts(messages[-1]["content"])
            assert list(rows) == [0]
            return json.dumps({0: "在训练期间对特征施加噪声"}, ensure_ascii=False)

        translator = _translator_with_completion(monkeypatch, completion)
        if mode == "preserved":
            translator.document_labels = {normalize_text(second)}
        elif mode == "cached":
            translator.translations.remember(second, "plain text", "训练以防止每次运行过拟合")
        result = json.loads(
            translator.do_llm_translate(
                _batch_prompt(
                    [
                        {"id": 0, "input": first, "layout_label": "plain text"},
                        {"id": 1, "input": second, "layout_label": "plain text"},
                    ]
                ),
                {"request_json_mode": True},
            )
        )
        assert len(requests) == 1
        if mode == "preserved":
            assert "one continuous paragraph" not in requests[0][0]["content"]
            assert [item["output"] for item in result] == ["在训练期间对特征施加噪声", second]
        else:
            assert "one continuous paragraph" in requests[0][0]["content"]
            assert (
                "".join(x["output"] for x in result)
                == "每次训练时都对特征施加随机失活噪声，防止模型过拟合。"
            )


def test_display_cuts_both_the_batch_and_fallback_context_at_the_column(monkeypatch):
    from types import SimpleNamespace

    from scisvc.translation.continuations import display_boundaries
    from scisvc.translation.routing import plan_batch

    before = "The normalized error {v1} is calculated as"
    neighbour = "The method depends on the following"
    after = "where the index denotes the true label of the sample."
    boxes = SimpleNamespace(
        names={1: "isolate_formula", 2: "plain text"},
        boxes=[
            SimpleNamespace(cls=1, xyxy=[42, 132, 189, 155]),
            SimpleNamespace(cls=2, xyxy=[20, 100, 220, 122]),
            SimpleNamespace(cls=2, xyxy=[260, 108, 480, 130]),
        ],
    )
    # The fraction breaks the line into numerator and denominator
    # blocks. Neither block alone has the ending supplied to the engine.
    words = [
        (20, 107, 108, 118, "The normalized error"),
        (110, 100, 130, 111, "E"),
        (110, 111, 130, 122, "AVG"),
        (132, 107, 220, 118, "is calculated as"),
        (260, 108, 480, 130, neighbour),
    ]
    session = _translator_with_completion(monkeypatch, lambda *_: "")
    session.display_breaks.update(display_boundaries(boxes, words))
    for text, joined in [(before, False), (neighbour, True)]:
        rows = [
            {"id": 1, "input": text, "layout_label": "plain text"},
            {"id": 2, "input": after, "layout_label": "plain text"},
        ]
        assert bool(plan_batch(session, rows).continuation_groups) is joined
        assert bool(session._preceding_fragment_context(rows, 1)) is joined


@pytest.mark.parametrize(
    "connector", ["if", "only if", "if and only if", "unless", "as long as", "such that"]
)
def test_conditional_lead_in_uses_the_display_without_guessing_a_logical_direction(
    monkeypatch, connector
):
    from types import SimpleNamespace

    from scisvc.translation.continuations import display_boundaries

    session = _translator_with_completion(monkeypatch, lambda *_: pytest.fail())
    source = "The bound holds " + connector
    layout = SimpleNamespace(
        names={1: "plain text", 2: "isolate_formula"},
        boxes=[
            SimpleNamespace(cls=1, xyxy=[20, 44, 210, 60]),
            SimpleNamespace(cls=2, xyxy=[40, 66, 180, 90]),
        ],
    )
    assert session._protect_engine_input(source) == (source, {})
    session.display_breaks.update(display_boundaries(layout, [(24, 44, 206, 55, source)]))
    request, markers = session._protect_engine_input(source)
    assert request == source + " the expression below holds."
    assert not markers
    # Same visible words, but the condition is already an inline formula.
    inline = source + " {v1}"
    protected, slots = session._protect_engine_input(inline)
    assert protected == source + " [[V1]]" and slots == {"[[V1]]": "{v1}"}
    assert session._protect_engine_input("The loss decreases when")[0] == "The loss decreases when"


def test_inline_script_before_display_has_the_same_boundary_as_its_opaque_slot():
    from types import SimpleNamespace

    from scisvc.translation.continuations import _continuation_shape, display_boundaries

    boxes = SimpleNamespace(
        names={1: "plain text", 2: "formula", 3: "isolate_formula"},
        boxes=[
            SimpleNamespace(cls=1, xyxy=(0, 10, 210, 22)),
            SimpleNamespace(cls=2, xyxy=(82, 10, 96, 22)),
            SimpleNamespace(cls=3, xyxy=(30, 32, 200, 46)),
        ],
    )
    words = [
        (3, 11, 80, 21, "Use the updated gain"),
        (84, 11, 95, 21, "Qij"),
        (98, 11, 205, 21, "to refine the estimate:"),
    ]
    breaks = display_boundaries(boxes, words)
    following = "where the residual depends on the initial value."
    assert not _continuation_shape(
        "Use the updated gain {v2} to refine the estimate:", following, breaks
    )
    assert _continuation_shape("We analyze the number of samples", following, breaks)


def test_only_proven_column_breaks_restore_one_complete_word_across_independent_batches():
    left = "The method predicts the data distri-"
    right = "bution across all latent states accurately."
    blocks = [(30, 520, 280, 706, left), (318, 91, 568, 218, right)]

    def load(rows, other="A distribution can be discrete."):
        v = DocumentVocabulary.from_document_text(left + "\nTable 4.\n" + right + "\n" + other)
        v.register_column_breaks([(792, rows)])
        return v

    v = load(blocks)
    assert v.restore_glued_spaces(left) == left[:-1] + "bution"
    assert (
        v.restore_glued_spaces("<style id='1'>" + right + "</style>")
        == "<style id='1'>across all latent states accurately.</style>"
    )
    for vocab in [
        load(blocks, "Unknown."),
        load(blocks + [blocks[1]]),
        load([blocks[0], (31, 145, 275, 269, right)]),
    ]:
        assert vocab.restore_glued_spaces(left) == left
        assert vocab.restore_glued_spaces(right) == right


def test_layout_commas_require_both_a_verified_clause_gap_and_an_index():
    adjacent = "images {v7},{v9} gives"
    forms = {"{v7}": "Gk", "{v9}": "zx,y"}
    verified = DocumentVocabulary.from_document_text("images Gk, zx,y gives the point")
    assert verified.separate_expressions(adjacent, forms) == "images {v7}, {v9} gives"
    assert verified.separate_expressions(adjacent, {**forms, "{v9}": "zx"}) == adjacent
    for raw in ["Gk,zx,y", "Gk,zx,y and Gk, zx,y", "not present", "Gk, zx,yz", "pGk, zx,y"]:
        assert (
            DocumentVocabulary.from_document_text(raw).separate_expressions(adjacent, forms)
            == adjacent
        )


def test_a_split_name_starting_a_sentence_moves_whole_to_the_new_column():
    left = "The data support this task. Bench-"
    right = "Space reports full scores on multilingual data."
    blocks = [(30, 520, 280, 706, left), (318, 91, 568, 218, right)]

    def vocab(other):
        v = DocumentVocabulary.from_document_text(left + "\n" + right + "\n" + other)
        v.register_column_breaks([(792, blocks)])
        return v

    known = vocab("We test BenchSpace exhaustively.")
    assert known.restore_glued_spaces("<style id='7'>" + left + "</style>") == (
        "<style id='7'>The data support this task.</style>"
    )
    assert known.restore_glued_spaces("<style id='1'>" + right + "</style>") == (
        "<style id='1'>BenchSpace reports full scores on multilingual data.</style>"
    )
    for other in ("Unrelated.", "Both BenchSpace and Bench-Space."):
        assert vocab(other).restore_glued_spaces(left) == left
        assert vocab(other).restore_glued_spaces(right) == right


def test_native_matrix_is_one_sentence_with_a_hard_cut(monkeypatch):
    rows = [
        {"id": 1, "input": "A vector like", "layout_label": "plain text"},
        {"id": 2, "input": "is known as the projected vector.", "layout_label": "plain text"},
    ]

    def respond(messages, **kw):
        assert _batch_texts(messages[-1]["content"]) == {
            1: "A vector like [[MATH]] is known as the projected vector."
        }
        return json.dumps({"1": "形如 [[MATH]] 的向量称为投影向量。"})

    session = _translator_with_completion(monkeypatch, respond)
    session.document_vocabulary = DocumentVocabulary.from_document_text(
        "A vector like ⎡ ⎣ b1 b2 ⎤ ⎦ is known as the projected vector."
    )
    result = json.loads(session.do_llm_translate(_batch_prompt(rows), {"request_json_mode": True}))
    assert [entry["output"] for entry in result] == ["形如", "的向量称为投影向量。"]
    assert not session.document_vocabulary.matrix_between("A different phrase", rows[1]["input"])
    assert not session.document_vocabulary.matrix_between(rows[0]["input"], "is a second vector.")


@pytest.mark.parametrize(
    "bad",
    [
        "[[V1]] 形如……的向量称为投影向量。",
        "[[V1]] 形如 [[MATH]] [[MATH]] 的向量称为投影向量。",
        "形如 [[MATH]] [[V1]] 的向量称为投影向量。",
    ],
)
def test_matrix_cut_rejects_misplaced_values_without_losing_neighbours(monkeypatch, bad):
    rows = [
        {"id": 1, "input": "{v1} A vector like", "layout_label": "plain text"},
        {"id": 2, "input": "is known as the projected vector.", "layout_label": "plain text"},
        {"id": 3, "input": "Other rows are independent.", "layout_label": "plain text"},
    ]

    def respond(messages, **kw):
        assert "[[MATH]]" in _batch_texts(messages[-1]["content"])[1]
        return json.dumps({"1": bad, "3": "其他行相互独立。"})

    session = _translator_with_completion(monkeypatch, respond)
    session.document_vocabulary = DocumentVocabulary.from_document_text(
        "• A vector like \uf8ee \uf8f0 b1 b2 \uf8f9 \uf8fb is known as the projected vector."
    )
    with pytest.raises(ServiceError, match="matrix boundary"):
        session.do_llm_translate(_batch_prompt(rows), {"request_json_mode": True})
    assert session.translations.lookup(rows[0]["input"], "plain text") is None
    assert session.translations.lookup(rows[1]["input"], "plain text") is None
    assert session.translations.lookup(rows[2]["input"], "plain text") == "其他行相互独立。"


def test_a_matrix_closing_piece_can_start_the_next_batch(monkeypatch):
    head = "• Vectors such as ⎡ ⎣ x y ⎤ ⎦ "
    right = "are called column vectors."
    row = {
        "id": 0,
        "input": "{v1} " + right,
        "layout_label": "plain text",
        "formula_placeholders_hint": str({"{v1}": "⎦"}),
    }

    def respond(messages, **kw):
        assert _batch_texts(messages[-1]["content"]) == {0: "vectors such as [[V1]] " + right}
        return json.dumps({0: "像 [[V1]] 这样的向量称为列向量。"})

    session = _translator_with_completion(monkeypatch, respond)
    session.document_vocabulary = DocumentVocabulary.from_document_text(head + right)
    result = json.loads(session.do_llm_translate(_batch_prompt([row]), {"request_json_mode": True}))
    assert result[0]["output"] == "{v1} 这样的向量称为列向量。"
    mixed = DocumentVocabulary.from_document_text(
        head + right + " • Scalars such as ⎡ ⎣ a b ⎤ ⎦ " + right
    )
    assert mixed.matrix_lead(right) is None
