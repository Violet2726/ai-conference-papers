import json

import pymupdf

from scisvc.classification.rows import paragraph_input
from scisvc.translation.document import DocumentContext
from tests.translation.support import _batch_prompt, _translator_with_completion


def test_document_reference_lines_route_only_exact_unique_provenance(monkeypatch):
    reference_one = "Jacob Devlin, Ming-Wei Chang, Kenton Lee, and K"
    reference_two = "eet Singh, Julian Michael, Felix Hill, Ome"
    appendix_body = "Bayesian Inference, Causal Discovery, Robust Optimization"
    sent_rows = []

    def completion(messages, *, json_mode=False):
        parsed_input = paragraph_input(messages[-1]["content"])
        assert parsed_input is not None
        rows = parsed_input[1]
        sent_rows.extend(row["input"] for row in rows)
        return json.dumps(
            [
                {"id": row["id"], "output": "我们在此之后使用新选择的实验评估这些方法。"}
                for row in rows
            ],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "REFERENCES", fontsize=12)
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), reference_one, fontsize=9)
    page = document.new_page(width=612, height=792)
    # A smaller closing heading still closes the document region.
    page.insert_text((72, 72), "A.1. Additional Results", fontsize=8)
    page.insert_text((72, 110), appendix_body)
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "REFERENCES", fontsize=14)
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), reference_two, fontsize=9)
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "Limitations", fontsize=16)
    page.insert_text((72, 110), "We report further experiments after this section.")

    try:
        # The worker seeds exact line provenance from the complete PDF
        # before translation starts. (Seeding via the layout model was
        # dead code: BabelDOC passes it a ModelConfig wrapper with no
        # translator attribute, which a SimpleNamespace test double
        # here used to mask.)
        translator.document_bibliography_rows = DocumentContext.read(document).bibliography
        assert translator.document_bibliography_rows
        assert translator._is_document_bibliography_row(reference_one, "plain text")
        assert translator._is_document_bibliography_row(reference_two, "plain text")
        assert not translator._is_document_bibliography_row(appendix_body, "plain text")
        assert translator.do_translate(reference_one) == reference_one

        first_reference_result = json.loads(
            translator.do_llm_translate(
                _batch_prompt([{"id": 0, "input": reference_one, "layout_label": "plain text"}]),
                {"request_json_mode": True},
            )
        )
        second_reference_result = json.loads(
            translator.do_llm_translate(
                _batch_prompt([{"id": 0, "input": reference_two, "layout_label": "plain text"}]),
                {"request_json_mode": True},
            )
        )
        body_result = json.loads(
            translator.do_llm_translate(
                _batch_prompt([{"id": 0, "input": appendix_body, "layout_label": "plain text"}]),
                {"request_json_mode": True},
            )
        )
    finally:
        document.close()
        translator.gateway.close()

    assert first_reference_result == [{"id": 0, "output": reference_one}]
    assert second_reference_result == [{"id": 0, "output": reference_two}]
    assert body_result == [{"id": 0, "output": "我们在此之后使用新选择的实验评估这些方法。"}]
    assert sent_rows == [appendix_body]

    # A separate translator/job starts with no prior document evidence.
    next_job = _translator_with_completion(monkeypatch, completion)
    try:
        assert not next_job.document_bibliography_rows
        assert not next_job._is_document_bibliography_row(reference_one, "plain text")
    finally:
        next_job.gateway.close()


def test_duplicate_body_and_bibliography_rows_fail_open_to_translation(monkeypatch):
    author_fragment = "Jacob Devlin, Ming-Wei Chang, Kenton Lee, and K"
    duplicate_prose = "We evaluate Bayesian inference for unseen conditions."
    ambiguous_rows = (author_fragment, duplicate_prose)
    sent_rows = []

    def completion(messages, *, json_mode=False):
        parsed_input = paragraph_input(messages[-1]["content"])
        assert parsed_input is not None
        rows = parsed_input[1]
        sent_rows.extend(row["input"] for row in rows)
        return json.dumps(
            [{"id": row["id"], "output": "我们评估了未见条件下的贝叶斯推断。"} for row in rows],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), author_fragment, fontsize=9)
    page.insert_text((72, 90), f"In body: {duplicate_prose}", fontsize=9)
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "REFERENCES")
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), author_fragment, fontsize=9)
    page.insert_text((72, 90), duplicate_prose, fontsize=9)

    try:
        translator.document_bibliography_rows = DocumentContext.read(document).bibliography
        # Exact author-shaped and prose rows occur both before and after
        # the heading, so content alone cannot prove which is a reference.
        for row in ambiguous_rows:
            assert not translator._is_document_bibliography_row(row, "fallback_line")
        result = json.loads(
            translator.do_llm_translate(
                _batch_prompt(
                    [
                        {"id": index, "input": row, "layout_label": "fallback_line"}
                        for index, row in enumerate(ambiguous_rows)
                    ]
                ),
                {"request_json_mode": True},
            )
        )
    finally:
        document.close()
        translator.gateway.close()

    assert sent_rows == list(ambiguous_rows)
    assert result == [
        {"id": 0, "output": "我们评估了未见条件下的贝叶斯推断。"},
        {"id": 1, "output": "我们评估了未见条件下的贝叶斯推断。"},
    ]


def test_reference_line_fragments_retained_by_provenance_and_batch(monkeypatch):
    # Real EMNLP paper: the engine split reference lines into a main
    # row plus mid-word fallback fragments ("actoo" out of
    # "Factool:", "rev" out of "revising"). The fragments reached the
    # model and their translations rendered interleaved inside the
    # retained English entries. A fragment occurring only in the
    # bibliography region is proven reference content; a fragment
    # that also occurs in the body ("rev") is retained by its batch
    # neighbours, which are adjacent slices of the same line. Body
    # fallback labels in their own batch still translate.
    sent_rows = []

    def completion(messages, *, json_mode=False):
        parsed_input = paragraph_input(messages[-1]["content"])
        assert parsed_input is not None
        rows = parsed_input[1]
        sent_rows.extend(row["input"] for row in rows)
        return json.dumps(
            [{"id": row["id"], "output": "基于规则的问题与一般问题。"} for row in rows],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text(
        (72, 72),
        "We review the relevant literature and revise the method. "
        "Rule-based questions and general questions are listed.",
        fontsize=9,
    )
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "REFERENCES", fontsize=12)
    page.insert_text(
        (72, 110),
        "I Chern, Pengfei Liu, et al. Factool: Factuality detection "
        "in generative models. arXiv preprint, 2023.",
        fontsize=9,
    )
    page.insert_text(
        (72, 140),
        "Luyu Gao. Rarr: Researching and revising what language "
        "models say, using language models, 2023.",
        fontsize=9,
    )

    def batch(rows):
        return json.loads(
            translator.do_llm_translate(
                _batch_prompt(
                    [
                        {"id": index, "input": row, "layout_label": "fallback_line"}
                        for index, row in enumerate(rows)
                    ]
                ),
                {"request_json_mode": True},
            )
        )

    try:
        translator.document_bibliography_rows = DocumentContext.read(document).bibliography
        fragments = ["u, et a", "actoo", "etect"]
        assert batch(fragments) == [
            {"id": index, "output": row} for index, row in enumerate(fragments)
        ]
        voted = ["ng an", "rev", "ng w"]
        assert batch(voted) == [{"id": index, "output": row} for index, row in enumerate(voted)]
        # A short plain-labelled slice of the same line ("Ni L")
        # is retained by the same batch proof.
        mixed = json.loads(
            translator.do_llm_translate(
                _batch_prompt(
                    [
                        {"id": 0, "input": "ng an", "layout_label": "fallback_line"},
                        {"id": 1, "input": "Ni L", "layout_label": "plain text"},
                    ]
                ),
                {"request_json_mode": True},
            )
        )
        assert mixed == [
            {"id": 0, "output": "ng an"},
            {"id": 1, "output": "Ni L"},
        ]
        # The single-row retry sees no neighbours; the retained
        # fragment must not be sent alone.
        assert translator.do_translate("rev") == "rev"
        # A generic slice retained in a reference batch must not
        # retain the same text where it is a body heading: a real
        # paper's "Query" title echoed untranslated and failed the
        # coverage gate after its fallback namesake was retained.
        assert batch(["ng an", "Query"])[1] == {"id": 1, "output": "Query"}
        title_result = json.loads(
            translator.do_llm_translate(
                _batch_prompt([{"id": 0, "input": "Query", "layout_label": "title"}]),
                {"request_json_mode": True},
            )
        )
        assert title_result[0]["output"] != "Query"
        # Same registry, same label: a reference line's "Model" slice
        # must not retain the body table header "Model", a residual
        # English word classification requires translated (real
        # DDPM coverage failure, via the registry, batch voting, and
        # the fragment proof in turn). No neighbour proof retains a
        # row that requires translation.
        assert batch(["ng an", "Model"])[1]["output"] != "Model"
        assert batch(["Model"])[0]["output"] != "Model"
        assert translator.do_translate("Model") != "Model"
        body_labels = ["Rule-based questions", "general questions"]
        body_result = batch(body_labels)
    finally:
        document.close()
        translator.gateway.close()

    assert sent_rows == ["Query", "Model", *body_labels]
    assert all(
        row["output"] != source for row, source in zip(body_result, body_labels, strict=True)
    )


def test_pure_fragment_batch_from_venue_name_is_retained(monkeypatch):
    # Real DDPM references: a venue name arrived as a batch of pure
    # mid-word slices ("vances"/"eura"/"ormat"/"rocess"), each also
    # occurring inside body words so the fragment proof vetoed every
    # one, and no neighbour was long enough to prove the batch.
    # The slices were translated and Han fragments interleaved
    # inside the retained English entry. A batch of nothing but
    # short fallback slices occurring in the bibliography region is
    # a reference line; a body table batch carries its caption and
    # still translates its headers.
    sent_rows = []

    def completion(messages, *, json_mode=False):
        parsed_input = paragraph_input(messages[-1]["content"])
        assert parsed_input is not None
        rows = parsed_input[1]
        sent_rows.extend(row["input"] for row in rows)
        return json.dumps(
            [{"id": row["id"], "output": "条件"} for row in rows],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text(
        (72, 72),
        "We advance neural information processing with conditional models.",
        fontsize=9,
    )
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "REFERENCES", fontsize=12)
    page.insert_text(
        (72, 110),
        "A Author. A paper. In Advances in Neural Information Processing Systems, pages 1-9, 2020.",
        fontsize=9,
    )
    try:
        translator.document_bibliography_rows = DocumentContext.read(document).bibliography
        slices = ["vances", "eura", "ormat", "rocess"]
        result = json.loads(
            translator.do_llm_translate(
                _batch_prompt(
                    [
                        {"id": index, "input": row, "layout_label": "fallback_line"}
                        for index, row in enumerate(slices)
                    ]
                ),
                {"request_json_mode": True},
            )
        )
        assert result == [{"id": index, "output": row} for index, row in enumerate(slices)]
        # The same line with plain-labelled slices between the
        # fallback ones (". I", "l I" on the real paper) is still
        # one reference line; the label does not decide.
        mixed_slices = [
            {"id": 0, "input": ". I", "layout_label": "plain text"},
            {"id": 1, "input": "vances", "layout_label": "fallback_line"},
            {"id": 2, "input": "eura", "layout_label": "fallback_line"},
            {"id": 3, "input": "l I", "layout_label": "plain text"},
            {"id": 4, "input": "ormat", "layout_label": "fallback_line"},
        ]
        mixed_result = json.loads(
            translator.do_llm_translate(_batch_prompt(mixed_slices), {"request_json_mode": True})
        )
        assert mixed_result == [{"id": row["id"], "output": row["input"]} for row in mixed_slices]
        # Standalone Titlecase headers are not line slices, even
        # when their text occurs inside the bibliography region.
        headers = json.loads(
            translator.do_llm_translate(
                _batch_prompt(
                    [
                        {"id": 0, "input": "Conditional", "layout_label": "fallback_line"},
                        {
                            "id": 1,
                            "input": "Unconditional",
                            "layout_label": "fallback_line",
                        },
                    ]
                ),
                {"request_json_mode": True},
            )
        )
        assert all(row["output"] == "条件" for row in headers)
        table = json.loads(
            translator.do_llm_translate(
                _batch_prompt(
                    [
                        {
                            "id": 0,
                            "input": "Table 1: Conditional results.",
                            "layout_label": "table_caption",
                        },
                        {"id": 1, "input": "Conditional", "layout_label": "fallback_line"},
                    ]
                ),
                {"request_json_mode": True},
            )
        )
        assert table[1]["output"] == "条件"
    finally:
        document.close()
        translator.gateway.close()

    assert "vances" not in sent_rows
    assert "Conditional" in sent_rows
