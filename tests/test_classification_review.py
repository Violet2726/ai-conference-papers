import json

import pymupdf
import pytest

from scisvc.babeldoc_adapter import (
    BoundedOpenAITranslator,
    _document_bibliography_rows,
    _document_labels,
)
from scisvc.content_classification import (
    DocumentVocabulary,
    classify_row,
    join_continuation_slices,
    paragraph_input,
    rejoin_line_break_hyphens,
)
from scisvc.models import ProviderInput
from scisvc.providers import RequestBudget


def test_unverified_author_and_concept_lists_are_required_translation():
    unverified_lists = (
        "Jacob Devlin, Ming-Wei Chang, Kenton Lee, and K",
        "eet Singh, Julian Michael, Felix Hill, Ome",
        "Natural Language, Computer Vision, Reinforcement Learning",
        "Machine Learning, Deep Learning, Transfer Learning",
        "Bayesian Inference, Causal Discovery, Robust Optimization",
        "Jacob Devlin Ming-Wei Chang Kenton Lee Kristina Toutanova",
    )
    for row in unverified_lists:
        classification = classify_row(row, "fallback_line")
        assert classification.evidence != "reference"
        assert not classification.preserve
        assert classification.should_translate

    # The same title-cased phrase list is prose in title/abstract
    # summaries too; no author-list shape may short-circuit it.
    phrase_list = "Bayesian Inference, Causal Discovery, Robust Optimization"
    for label in ("title", "abstract", "summary"):
        assert classify_row(phrase_list, label).should_translate
        assert classify_row(
            "We study causal discovery under distribution shift.", label
        ).should_translate


def test_numbered_entry_label_reads_the_same_in_both_serializations():
    # A numbered bibliography entry cut at line grain: the structured
    # input hides "[1]" behind a formula placeholder while
    # pdf_unicode keeps it literal. Both forms must classify as the
    # same reference row, or routing retains the echo and the
    # coverage gate fails the whole paper for it.
    literal = (
        "[1] Y. Bai, A. Jones, K. Ndousse, A. Askell, A. Chen, "
        "N. DasSarma,D. Drain, S. Fort, D. Ganguli, T"
    )
    structured = (
        "{v1}Y. Bai, A. Jones, K. Ndousse, A. Askell, A. Chen, "
        "N. DasSarma, D. Drain, S. Fort, D. Ganguli, T"
    )
    for row in (literal, structured):
        classification = classify_row(row, "plain text")
        assert classification.evidence == "reference"
        assert not classification.should_translate

    # A bracketed citation opening body prose, and a concept list
    # behind a bracket number, stay required translation.
    for row in (
        "[1] We show that the method improves accuracy on every "
        "benchmark we evaluated in this study.",
        "[2] Precision, Recall, and Accuracy are reported for each "
        "configuration in the table below.",
    ):
        classification = classify_row(row, "plain text")
        assert classification.evidence != "reference"
        assert classification.should_translate


@pytest.mark.parametrize("rotation", [90, 270])
def test_document_labels_use_unrotated_crop_box_coordinates(rotation):
    header = "Proceedings of the Machine Learning Conference"
    body = "The method remains consistently active during evaluation."
    footer = "Proceedings volume 12 page 345"
    with pymupdf.open() as document:
        for _ in range(3):
            page = document.new_page(width=612, height=792)
            page.set_rotation(rotation)
            page.insert_text((72, 28), header)
            page.insert_text((72, 600), body)
            page.insert_text((72, 760), footer)
        assert document[0].rect.height == 612
        assert document[0].cropbox.height == 792
        labels = _document_labels(document)

    assert header.casefold() in labels
    assert footer.casefold() in labels
    assert body.casefold() not in labels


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
    translator = BoundedOpenAITranslator(provider, "en", "zh-CN", RequestBudget(provider))

    def with_request_kind(messages, *, json_mode=False, request_kind="paragraph_batch"):
        return completion(messages, json_mode=json_mode)

    monkeypatch.setattr(translator, "_completion", with_request_kind)
    return translator


def _batch_prompt(rows):
    return "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        rows, ensure_ascii=False
    )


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
        translator.document_bibliography_rows = _document_bibliography_rows(document)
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
        translator.client.close()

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
        next_job.client.close()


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
        translator.document_bibliography_rows = _document_bibliography_rows(document)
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
        translator.client.close()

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
        translator.document_bibliography_rows = _document_bibliography_rows(document)
        fragments = ["u, et a", "actoo", "etect"]
        assert batch(fragments) == [
            {"id": index, "output": row} for index, row in enumerate(fragments)
        ]
        voted = ["ng an", "rev", "ng w"]
        assert batch(voted) == [
            {"id": index, "output": row} for index, row in enumerate(voted)
        ]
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
                _batch_prompt(
                    [{"id": 0, "input": "Query", "layout_label": "title"}]
                ),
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
        translator.client.close()

    assert sent_rows == ["Query", "Model", *body_labels]
    assert all(
        row["output"] != source
        for row, source in zip(body_result, body_labels, strict=True)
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
        "A Author. A paper. In Advances in Neural Information "
        "Processing Systems, pages 1-9, 2020.",
        fontsize=9,
    )
    try:
        translator.document_bibliography_rows = _document_bibliography_rows(document)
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
        assert result == [
            {"id": index, "output": row} for index, row in enumerate(slices)
        ]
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
            translator.do_llm_translate(
                _batch_prompt(mixed_slices), {"request_json_mode": True}
            )
        )
        assert mixed_result == [
            {"id": row["id"], "output": row["input"]} for row in mixed_slices
        ]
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
        translator.client.close()

    assert "vances" not in sent_rows
    assert "Conditional" in sent_rows


def test_line_break_hyphens_rejoin_before_the_model_sees_the_row():
    # Real ICML 2026 p1: "ev- idence" reached the model split and the
    # finished translation kept a bare "ev" fragment, despite a prompt
    # sentence asking the model to rejoin. The split is undone in the
    # input instead; genuine compounds keep their hyphen.
    assert rejoin_line_break_hyphens("shared ev- idence") == "shared evidence"
    assert rejoin_line_break_hyphens("Promo- tion of Science") == "Promotion of Science"
    assert rejoin_line_break_hyphens("HIDDEN- BENCH") == "HIDDEN-BENCH"
    assert rejoin_line_break_hyphens("ViT- L/16") == "ViT-L/16"
    assert rejoin_line_break_hyphens("pages 10- 20") == "pages 10- 20"
    # Style tags inside the break are layout: preserved, break removed.
    assert (
        rejoin_line_break_hyphens("ev-</style> <style id='1'>idence")
        == "ev</style><style id='1'>idence"
    )
    translator = object.__new__(BoundedOpenAITranslator)
    protected, _markers = translator._protect_engine_input(
        "we provide shared ev- idence that pre- trained models work"
    )
    assert "evidence" in protected and "pretrained" in protected
    assert "ev-" not in protected
    # A compound the document writes hyphenated intact keeps its
    # hyphen at the break; only the break whitespace goes. The
    # broken occurrence itself is not proof.
    vocabulary = DocumentVocabulary.from_document_text(
        "pre-training and state-of-the-art results, often with compromises"
    )
    assert (
        rejoin_line_break_hyphens("pre- training and ev- idence", vocabulary)
        == "pre-training and evidence"
    )
    broken_only = DocumentVocabulary.from_document_text("focused on pre-\ntraining")
    assert not broken_only.attests_hyphenated("pre-training")
    assert rejoin_line_break_hyphens("pre- training", broken_only) == "pretraining"
    # CLIP gen-0320: the layout also breaks names and identifiers at
    # their own boundaries -- a case boundary ("Con- VIRT"), a
    # hyphenated surname ("Fei- Fei"), a version number
    # ("ResNet- 50") -- and those shapes kept the break space into
    # the finished PDF. The document's own writing decides each:
    # joined intact attested drops the hyphen, hyphenated intact
    # attested keeps it, and unattested shapes still lose the space
    # (a compound broken at its own hyphen, never a syllable split).
    names = DocumentVocabulary.from_document_text(
        "ConVIRT and Fei-Fei and ResNet-50 and GPT-3"
    )
    assert rejoin_line_break_hyphens("and Con- VIRT (Zhang", names) == (
        "and ConVIRT (Zhang"
    )
    assert rejoin_line_break_hyphens("Fei- Fei, L.", names) == "Fei-Fei, L."
    assert rejoin_line_break_hyphens("ResNet- 50 on", names) == "ResNet-50 on"
    assert rejoin_line_break_hyphens("GPT- 3 model", names) == "GPT-3 model"
    assert rejoin_line_break_hyphens("and Con- VIRT") == "and Con-VIRT"
    assert rejoin_line_break_hyphens("BERT- based") == "BERT-based"
    assert rejoin_line_break_hyphens("COVID- 19") == "COVID-19"
    assert rejoin_line_break_hyphens("state-of-the-art- based") == (
        "state-of-the-art-based"
    )


def test_continuation_seam_restores_the_split_word():
    # CLIP gen-2320 merged requests carried the layout hyphen inside
    # the seam word ("more of-ten", "compro-mises") and, where each
    # slice's seam style tags were markerised separately, markers
    # inside it ("super-<marker><marker>vision", "pre-<marker>
    # <marker>training"). The raw slices join first and the seam
    # word is restored under the line-break evidence rule.
    vocabulary = DocumentVocabulary.from_document_text(
        "pre-training and state-of-the-art results, often with compromises"
    )
    join = join_continuation_slices
    assert join("slightly more of-", "ten than not", "", vocabulary) == (
        "slightly more often than not"
    )
    assert join("not without compro-", "mises. Both works", "", vocabulary) == (
        "not without compromises. Both works"
    )
    # A close-and-reopen style pair at the seam is one run
    # interrupted by the break; it folds out of the joined word.
    assert join(
        "<style id='1'>natural language super-</style>",
        "<style id='1'>vision</style>. Although",
        "",
        vocabulary,
    ) == "<style id='1'>natural language supervision</style>. Although"
    # The document attests "pre-training" intact, so its hyphen is
    # the compound's own and stays; unattested, it goes.
    assert join(
        "<style id='1'>focused on pre-</style>",
        "<style id='1'>training as a method</style>",
        "",
        vocabulary,
    ) == "<style id='1'>focused on pre-training as a method</style>"
    assert join("focused on pre-", "training as a method", "") == (
        "focused on pretraining as a method"
    )
    assert join("the state-of-the-", "art results", "", vocabulary) == (
        "the state-of-the-art results"
    )
    # A chain broken at its last hyphen keeps it when a suffix of
    # the chain attests intact with the continuation.
    suffix_vocabulary = DocumentVocabulary.from_document_text("art-based methods")
    assert join("state-of-the-art-", "based methods", "", suffix_vocabulary) == (
        "state-of-the-art-based methods"
    )
    # A capital continuation and a numeric range keep the hyphen,
    # and ordinary word-boundary seams keep the caller's separator.
    assert join("HIDDEN-", "BENCH results", "", vocabulary) == "HIDDEN-BENCH results"
    assert join("pages 10-", "20 in total", "", vocabulary) == "pages 10-20 in total"
    # The seam shares the in-row evidence rule: a name the document
    # writes joined loses the seam hyphen at its case boundary, and
    # an identifier split from its version number keeps it.
    names = DocumentVocabulary.from_document_text("ConVIRT and ResNet-50")
    assert join("and Con-", "VIRT (Zhang", "", names) == "and ConVIRT (Zhang"
    assert join("the ResNet-", "50 backbone", "", names) == "the ResNet-50 backbone"
    assert join("applied during", "training to prevent", " ", vocabulary) == (
        "applied during training to prevent"
    )


def test_glued_line_joins_restore_spaces_from_document_evidence():
    # CLIP p9: every visual-line join in one paragraph lost its
    # space, and the glued cluster reached the model verbatim. The
    # PDF text layer carries the spaces, so the document itself
    # proves each split; unproven tokens stay untouched.
    vocabulary = DocumentVocabulary.from_document_text(
        "In addition to studying the average performance of zero-shot "
        "CLIP and few-shot regression, we examine individual datasets. "
        "This helps specify the text is about the content of the image. "
        "The multi-class loss Sohn (2016) proposed works inside the "
        "readable range, and perception of representations matters."
    )
    restored = vocabulary.restore_glued_spaces(
        "Inaddition tostudyingthe average performance ofzero-shot CLIP "
        "helpsspecify the textisaboutthecontentofthe image, and the "
        "multi-class lossSohn (2016) result"
    )
    assert restored == (
        "In addition to studying the average performance of zero-shot "
        "CLIP helps specify the text is about the content of the "
        "image, and the multi-class loss Sohn (2016) result"
    )
    # Document words and their inflections are never split, however
    # segmentable they look; a token with no spaced phrase in the
    # document has no proof and stays glued.
    assert vocabulary.restore_glued_spaces("inside readable") == "inside readable"
    assert vocabulary.restore_glued_spaces("datasets") == "datasets"
    assert vocabulary.restore_glued_spaces("promptengineering") == "promptengineering"
    # Layout apparatus is not prose: tags and genuine hyphenated
    # compounds pass through unchanged. A placeholder welded to a
    # letter is the same dropped word boundary as a glued cluster
    # -- the hidden citation or formula stood between words -- so
    # it is spaced from the prose on both sides.
    row = "<style id='1'>Inaddition</style> {v1}zero-shot"
    assert vocabulary.restore_glued_spaces(row) == (
        "<style id='1'>In addition</style> {v1} zero-shot"
    )
    assert vocabulary.restore_glued_spaces(
        "factorization tricks{v4}and conditional computation {v5}while"
    ) == "factorization tricks {v4} and conditional computation {v5} while"
    assert vocabulary.restore_glued_spaces("{v1}We used values") == (
        "{v1} We used values"
    )
    # A style boundary inside a number is not spaced: protection
    # owns that repair, and "2 . 0" would invent a boundary.
    assert vocabulary.restore_glued_spaces("more than 2<style id='1'>.</style>0 BLEU") == (
        "more than 2<style id='1'>.</style>0 BLEU"
    )
    # A style run welded to a following capital is a dropped word
    # boundary (section number, author superscript); a lowercase
    # continuation may be one word split by the boundary.
    assert vocabulary.restore_glued_spaces(
        "<style id='1'>3.1</style>Encoder: the stack"
    ) == "<style id='1'>3.1</style> Encoder: the stack"
    assert vocabulary.restore_glued_spaces("natural language super</style>vision") == (
        "natural language super</style>vision"
    )
    # A cluster containing a single-letter word segments too:
    # "Inallbutafewcases" (Attention p.2) reached the model whole
    # while every part had to be at least two letters.
    attention = DocumentVocabulary.from_document_text(
        "In all but a few cases, such attention mechanisms are used "
        "in conjunction with a recurrent network. English constituency "
        "parsing with a large training data set."
    )
    assert attention.restore_glued_spaces(
        "Inallbutafewcases{v2}however, such attention mechanisms"
    ) == "In all but a few cases {v2} however, such attention mechanisms"
    assert attention.restore_glued_spaces("6.3 English ConstituencyParsing") == (
        "6.3 English Constituency Parsing"
    )
    # The repair sits in the single model-input path; a translator
    # without seeded vocabulary (unit construction) is a no-op.
    translator = object.__new__(BoundedOpenAITranslator)
    translator.document_vocabulary = vocabulary
    protected, _markers = translator._protect_engine_input(
        "Inaddition tostudyingthe results"
    )
    assert "In addition to studying the results" in protected


def test_batch_title_hints_restore_glued_spaces(monkeypatch):
    # BabelDOC's batch prompt carries the first and most recent
    # titles as context; they bypassed the row input path, so a
    # glued heading ("6.3 English ConstituencyParsing", Attention)
    # was repeated as context in every batch under it while the
    # heading row itself was restored.
    seen = []

    def completion(messages, *, json_mode=False):
        seen.append(messages[-1]["content"])
        rows = paragraph_input(messages[-1]["content"])[1]
        return json.dumps(
            [{"id": row["id"], "output": "我们评估这些方法在留出数据上的表现。"} for row in rows],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    translator._glossary = []
    translator.document_vocabulary = DocumentVocabulary.from_document_text(
        "English constituency parsing with a large training data set "
        "and the encoder and decoder stacks of the model."
    )
    prompt = (
        "Role block.\n\n## Structure Rules\nKeep IDs.\n"
        "## Contextual Hints for Better Translation\n"
        "1. First title in full text: Attention Is All You Need\n"
        "2. The most recent title is: 6.3 English ConstituencyParsing"
        "## Here is the input:\n\n"
        + json.dumps(
            [
                {
                    "id": 0,
                    "input": "We evaluate the methods on held-out data in this study.",
                    "layout_label": "plain text",
                }
            ]
        )
    )
    try:
        translator.do_llm_translate(prompt, {"request_json_mode": True})
    finally:
        translator.client.close()
    assert "6.3 English Constituency Parsing" in seen[0]
    assert "ConstituencyParsing" not in seen[0]


def test_retained_rows_output_rejoined_surface():
    # Rows retained without reaching the model (affiliation footnote,
    # references) kept the extraction's line-break split verbatim:
    # a real first page printed "Promo- tion of Science" in the
    # finished PDF. Retention keeps the source words, not its layout
    # breaks.
    translator = object.__new__(BoundedOpenAITranslator)
    translator.keyword_rows = set()
    translator.document_labels = set()
    translator.document_bibliography_rows = frozenset()
    translator._title_fragment_cache = {}
    translator.bibliography_only_selection = False
    footnote = (
        "3Japan Society for the Promo- tion of Science, Tokyo, Japan. "
        "Correspondence to: Yuxuan Li <yuxuanll@andrew.cmu.edu>."
    )
    translator._batch_row_labels = {footnote: "abandon"}
    output = translator.do_translate(footnote)
    assert "Promotion of Science" in output
    assert "Promo- tion" not in output


def test_policy_retained_rows_return_byte_identical_source(monkeypatch):
    # BabelDOC keeps a paragraph's original glyph composition only
    # when the returned text equals its input exactly; any edit
    # forces reflow typesetting, whose Latin word spacing drops
    # spaces in narrow justified columns. Retained CLIP reference
    # entries printed "andStar", "Conferenceon", "preprintarXiv"
    # and "MITpress" after their line-break hyphens were rejoined,
    # while byte-identical entries kept the original spacing and
    # hyphenation. Policy-retained rows therefore return untouched
    # on both the single-row and batch paths; the evidence-retained
    # footnote above keeps its rejoined surface because its
    # paragraph may reflow alongside translated neighbours.
    def completion(messages, *, json_mode=False):
        raise AssertionError("retained rows must not reach the model")

    translator = _translator_with_completion(monkeypatch, completion)
    translator.bibliography_only_selection = True
    entry = (
        "Buolamwini, J. and Gebru, T. Gender shades: Intersec- tional "
        "accuracy disparities. In <style id='1'>Conference on fairness, "
        "accountability and transparency</style>, pp. 77-91, 2018."
    )
    translator._batch_row_labels = {entry: "plain text"}
    assert translator.do_translate(entry) == entry
    result = json.loads(
        translator.do_llm_translate(
            _batch_prompt([{"id": 0, "input": entry, "layout_label": "plain text"}]),
            {"request_json_mode": True},
        )
    )
    assert result == [{"id": 0, "output": entry}]


def test_source_surface_restores_heading_numbering_and_name_separation():
    from scisvc.babeldoc_adapter import _restore_source_surface

    # Real ICML 2026 p1 defects: "1. Introduction" came back as
    # "1。引言" and the venue footer glued "MachineLearning".
    assert _restore_source_surface("1. Introduction", "1。引言") == "1. 引言"
    assert _restore_source_surface("1. Introduction", "1引言") == "1. 引言"
    assert _restore_source_surface("3.2 Method Overview", "3.2 方法概述") == "3.2 方法概述"
    assert _restore_source_surface("A.1 Proof Details", "A.1。证明细节") == "A.1 证明细节"
    footer = (
        "Proceedings of the 43rd International Conference on Machine "
        "Learning, Seoul, South Korea. PMLR 306, 2026."
    )
    fixed = _restore_source_surface(footer, "MachineLearning 国际会议，SouthKorea。")
    assert fixed == "Machine" + chr(0xA0) + "Learning 国际会议，South" + chr(0xA0) + "Korea。"
    # Style tags inside the glue do not hide it.
    assert (
        _restore_source_surface(
            footer, "Machine</style><style id='2'>Learning，首尔。"
        )
        == "Machine" + chr(0xA0) + "</style><style id='2'>Learning，首尔。"
    )
    # A glued form the source itself uses is content, not damage.
    assert (
        _restore_source_surface("We study MachineLearning models.", "MachineLearning模型")
        == "MachineLearning 模型"
    )
    # Han-Latin/digit boundaries get publishing separation; the model
    # glues about half of them ("深度RL方法", "Q函数", "第3章").
    assert (
        _restore_source_surface(
            "deep RL methods use Q functions, see chapter 3 and GPT-4",
            "深度RL方法使用Q函数，见第3章与GPT-4模型。",
        )
        == "深度 RL 方法使用 Q 函数，见第 3 章与 GPT-4 模型。"
    )
    # Already-separated and Han-only text is untouched.
    assert _restore_source_surface("deep RL", "深度 RL 方法。") == "深度 RL 方法。"
    # An echoed optional row loses its line-break split too, and
    # plain spaces the source writes plainly stay plain: retained
    # rows keep the source text, not a respaced variant of it.
    assert (
        _restore_source_surface(
            "Japan Society for the Promotion of Science",
            "Japan Society for the Promo- tion of Science",
        )
        == "Japan Society for the Promotion of Science"
    )
    # A plain space at a source layout break is stripped by
    # typesetting; only there does the separation become
    # non-breaking even though the model returned it correctly.
    assert (
        _restore_source_surface(
            "Conference on Machine</style> <style>Learning, Seoul.",
            "Machine Learning 国际会议，首尔。",
        )
        == "Machine" + chr(0xA0) + "Learning 国际会议，首尔。"
    )
    # Real SAC paper: the citation author run's spaces are layout,
    # not glyphs, so reflowed typesetting printed "Mnihet al." /
    # "Mnih etal." from correct restored text. Inside a short style
    # run of a translated row the separation becomes non-breaking;
    # an echoed row and a long retained run stay exactly as written.
    source = (
        "games (</style><style id='3'>Mnih et al.</style>"
        "<style id='5'>, </style><style id='7'>2013</style>) to control"
    )
    translated = (
        "游戏（</style><style id='3'>Mnih et al.</style>"
        "<style id='5'>, </style><style id='7'>2013</style>）到控制"
    )
    nbsp = chr(0xA0)
    assert _restore_source_surface(source, translated) == (
        "游戏（</style><style id='3'>Mnih" + nbsp + "et" + nbsp + "al.</style>"
        "<style id='5'>, </style><style id='7'>2013</style>）到控制"
    )
    assert _restore_source_surface(source, source) == source
    long_run = (
        "译文<style id='1'>Proceedings of the International Conference "
        "on Machine Learning</style>。"
    )
    assert _restore_source_surface("Proceedings of the conference.", long_run) == long_run
    # Extraction can glue the citation in the source row itself
    # ("Ziebartetal., 2008"); the fused form is repaired wherever
    # it lands, while a real word containing "etal" is untouched.
    assert _restore_source_surface(
        "term (Ziebartetal., 2008; Toussaint, 2009)",
        "项（Ziebartetal., 2008；Toussaint, 2009）",
    ) == "项（Ziebart" + nbsp + "et" + nbsp + "al., 2008；Toussaint, 2009）"
    assert (
        _restore_source_surface("Metal. Petal, example.", "Metal. Petal, 例子。")
        == "Metal. Petal, 例子。"
    )
    # A year opening a sentence is not a section number.
    assert (
        _restore_source_surface("2026. Copyright by the author(s).", "2026。作者版权所有。")
        == "2026。作者版权所有。"
    )


def test_source_surface_restores_misdecoded_defined_as_symbol():
    from scisvc.babeldoc_adapter import _restore_source_surface

    # The defined-as glyph is decoded by the engine as a comma
    # between two formula placeholders; the document text layer
    # carries the true symbol and proves the repair. A genuine
    # comma between placeholders has no symbol in its document
    # span and is left alone, as is any pair the document cannot
    # prove.
    document = (
        "simplifyournotation,wheregt≜∇ft(θt)andgt,iastheith"
        "element.Alsowedefineγ≜β21√β2.Ourfollowingtheorem"
        "boundedforanym,n∈{1,...,T},andβ1,β2"
    )
    source = (
        "simplify our notation, where {v6},{v7}({v8}) and {v9} as the "
        "ith element. Also, we define {v24},{v25}. Our following theorem"
    )
    translated = (
        "简化记号，其中 {v6}，{v7}({v8})，且 {v9} 为 ith 元素。"
        "另外定义 {v24},{v25}。以下定理"
    )
    fixed = _restore_source_surface(source, translated, document)
    assert "{v6} := {v7}" in fixed
    assert "{v24} := {v25}" in fixed
    genuine = "bounded, for any {v11},{v12}, and {v13} satisfy"
    assert (
        _restore_source_surface(genuine, "有界，对于任意 {v11}，{v12}，且 {v13} 满足", document)
        == "有界，对于任意 {v11}，{v12}，且 {v13} 满足"
    )
    # Without document evidence nothing is guessed.
    assert _restore_source_surface(source, translated) == translated


def test_merged_reference_row_provenance_and_split_appendix_heading(monkeypatch):
    # Real DPO paper: BabelDOC merged four extracted author lines
    # into one 457-character callback row that matched no single
    # line, reached the model, and its empty reply failed the
    # whole paper. The appendix heading also extracted split
    # ("A" / "Mathematical Derivations", same size), so the
    # region never closed. Provenance must cover merged rows and
    # the split heading must close the region -- appendix prose
    # after it is not reference content.
    from scisvc.babeldoc_adapter import _bibliography_spans
    from scisvc.content_classification import bibliography_row_key

    author_lines = [
        "[1] Y. Bai, A. Jones, K. Ndousse, A. Askell, A. Chen,",
        "N. DasSarma, D. Drain, S. Fort, D. Ganguli, T. Henighan,",
        "N. Joseph, S. Kadavath, J. Kernion, T. Conerly, S. El-Showk,",
        "and J. Kaplan. Training a helpful assistant, 2022.",
    ]
    appendix_body = (
        "We derive the closed form objective and report additional "
        "experiments with different sampling temperatures here."
    )
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "References", fontsize=12)
    for offset, line in enumerate(author_lines):
        page.insert_text((72, 100 + offset * 16), line, fontsize=9)
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "A", fontsize=12)
    page.insert_text((72, 92), "Mathematical Derivations", fontsize=12)
    page.insert_text((72, 130), appendix_body, fontsize=9)
    try:
        assert _bibliography_spans(document) == [(1, 2)]
        provenance = _document_bibliography_rows(document)
        merged = " ".join(author_lines)
        middle = " ".join(author_lines[1:3])
        assert bibliography_row_key(merged) in provenance
        assert bibliography_row_key(middle) in provenance
        assert bibliography_row_key(appendix_body) not in provenance
        # The worker seeds provenance on the translator from the full
        # document before translation; a merged reference row then
        # routes to retention without a model request. (Seeding from
        # the layout model silently never happened -- BabelDOC passes
        # it a ModelConfig wrapper with no translator -- so this
        # retention path was dead on every real paper.)
        translator = _translator_with_completion(
            monkeypatch,
            lambda messages, json_mode=False: (_ for _ in ()).throw(
                AssertionError("merged reference row reached the model")
            ),
        )
        translator.document_bibliography_rows = provenance
        assert translator.do_translate(merged) == merged
    finally:
        document.close()


def test_reference_venue_and_ligature_slices_are_proven_by_unique_span():
    # Real NeurIPS paper: venue/title slices of 25-44 key
    # characters reached the model and rendered half-translated
    # inside retained entries, because the span floor was 48 and
    # PyMuPDF kept typeset ligatures ("ﬂow", "Efﬁcient") that the
    # callback row expands. A unique span with no occurrence
    # outside the bibliography is the proof; the same phrase
    # occurring in the body still vetoes retention.
    from scisvc.content_classification import bibliography_row_key

    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text(
        (72, 72),
        "We compare against generative adversarial nets in detail.",
        fontsize=10,
    )
    page.insert_text((72, 120), "References", fontsize=12)
    page.insert_text(
        (72, 148),
        "[14] Ian Goodfellow. Generative adversarial nets. In Advances",
        fontsize=9,
    )
    page.insert_text(
        (72, 164),
        "in Neural Information Processing Systems, pages 2672-2680.",
        fontsize=9,
    )
    page.insert_text(
        (72, 180),
        "[23] Jonathan Ho. Flow++: Improving flow-based generative",
        fontsize=9,
    )
    page.insert_text(
        (72, 196),
        "models with variational dequantization. In ICML, 2019.",
        fontsize=9,
    )
    try:
        provenance = _document_bibliography_rows(document)
        venue = "Advances in Neural Information Processing Systems"
        ligature_title = "Improving flow-based generative models"
        body_phrase = "generative adversarial nets in detail"
        assert bibliography_row_key(venue) in provenance
        assert bibliography_row_key(ligature_title) in provenance
        # The extraction side keeps the ligature codepoint; the
        # key must expand it to the callback row's letters.
        assert bibliography_row_key(
            "Improving \ufb02ow-based generative models"
        ) == bibliography_row_key(ligature_title)
        assert bibliography_row_key("E\ufb03cient") == bibliography_row_key(
            "Efficient"
        )
        # Also a reference title, but it occurs in the body too:
        # which copy a callback row is cannot be proven.
        assert bibliography_row_key("Generative adversarial nets") not in provenance
        assert bibliography_row_key(body_phrase) not in provenance
    finally:
        document.close()


def test_reference_line_slices_retained_on_direct_fragment_proof(monkeypatch):
    # Real DDPM references: style runs split entries into
    # fallback slices that classification requires translated
    # ("lossy compression rates of", "flow-based", "Ke, Sur").
    # Each occurs only in the bibliography region, yet the
    # should-translate guard sent them to the model and their
    # translations interleaved inside retained entries. Direct
    # fragment proof retains slice-shaped rows; a standalone
    # residual word ("Model") still translates.
    sent_rows = []

    def completion(messages, *, json_mode=False):
        parsed_input = paragraph_input(messages[-1]["content"])
        assert parsed_input is not None
        rows = parsed_input[1]
        sent_rows.extend(row["input"] for row in rows)
        return json.dumps(
            [{"id": row["id"], "output": "模型。"} for row in rows],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "References", fontsize=12)
    page.insert_text(
        (72, 110),
        "[15] Anirudh Goyal, Nan Rosemary Ke, Surya Ganguli. "
        "Variational walkback, 2017.",
        fontsize=9,
    )
    page.insert_text(
        (72, 140),
        "[24] Sicong Huang. Evaluating lossy compression rates of "
        "deep generative models, 2020.",
        fontsize=9,
    )
    page.insert_text(
        (72, 170),
        "[23] Jonathan Ho. Improving flow-based generative models, 2019.",
        fontsize=9,
    )
    try:
        translator.document_bibliography_rows = _document_bibliography_rows(document)
        for slice_row in ("lossy compression rates of", "flow-based", "Ke, Sur"):
            result = json.loads(
                translator.do_llm_translate(
                    _batch_prompt(
                        [
                            {
                                "id": 0,
                                "input": slice_row,
                                "layout_label": "fallback_line",
                            }
                        ]
                    ),
                    {"request_json_mode": True},
                )
            )
            assert result == [{"id": 0, "output": slice_row}]
        model_result = json.loads(
            translator.do_llm_translate(
                _batch_prompt(
                    [{"id": 0, "input": "Model", "layout_label": "fallback_line"}]
                ),
                {"request_json_mode": True},
            )
        )
        assert model_result[0]["output"] != "Model"
        assert sent_rows == ["Model"]
    finally:
        document.close()
        translator.client.close()
