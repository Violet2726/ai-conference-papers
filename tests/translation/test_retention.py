import json
import re

import pytest

from scisvc.classification.decision import _retention_evidence, _should_translate
from scisvc.classification.figures import FigureTextProvenance
from scisvc.classification.provenance import bibliography_row_key
from scisvc.classification.rows import paragraph_input
from scisvc.errors import ServiceError
from tests.translation.support import _translator_with_completion


def test_bibliographic_rows_reach_the_model_and_may_stay_unchanged(monkeypatch):
    # Author/contact rows are no longer withheld by a classifier: they
    # reach the model, and an unchanged result stands on retention
    # evidence. A copyright notice is prose and is translated.
    author = "Gábor Pituk 1 Vik Shirvaikar 1 Tom Rainforth 1"
    notice = "Proceedings of the conference. Copyright 2025 by the author(s)."
    contact = (
        "{v1}Department ofStatistics, Universityof Oxford, Oxford, UK. "
        "Correspondence to: Gábor Pituk{v2}pitukgabor@gmail.com{v3}."
    )
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [
            {"id": 0, "input": author, "layout_label": "plain text"},
            {"id": 1, "input": notice, "layout_label": "abandon"},
            {"id": 2, "input": "We measure model quality.", "layout_label": "plain text"},
            {"id": 3, "input": contact, "layout_label": "abandon"},
        ],
        ensure_ascii=False,
    )
    observed = {}

    def completion(messages, *, json_mode=False):
        _prefix, rows, _space = paragraph_input(messages[-1]["content"])
        observed["rows"] = rows
        year_marker = re.search(r"\[\[V[1-9][0-9]*\]\]", rows[1]["input"]).group()
        outputs = {
            0: rows[0]["input"],
            1: f"会议论文集。版权所有 {year_marker}，作者保留所有权利。",
            2: "我们评估模型质量。",
            3: "",
        }
        return json.dumps(
            [{"id": row["id"], "output": outputs[row["id"]]} for row in rows],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    finally:
        translator.gateway.close()
    assert [row["id"] for row in observed["rows"]] == [0, 1, 2, 3]
    # The retained contact row returns with its placeholders spaced
    # from the prose they were welded to: the placeholder stood at
    # a line boundary in the source, and the restored space is
    # what the typeset row prints between the footnote marker,
    # the name, and the address.
    assert [row["output"] for row in result] == [
        author,
        "会议论文集。版权所有 2025，作者保留所有权利。",
        "我们评估模型质量。",
        "{v1} Department ofStatistics, Universityof Oxford, Oxford, UK. "
        "Correspondence to: Gábor Pituk {v2} pitukgabor@gmail.com {v3}.",
    ]


def test_misread_prose_without_retention_evidence_is_not_silently_retained(monkeypatch):
    # Real GPT-3 table-of-contents row: a name-shape classifier read it
    # as an author row, withheld it from the model, and the coverage
    # gate excluded it with the same logic. It has no retention
    # evidence, so an echo must go through repair instead.
    toc = (
        "<style id='1'>10</style><style id='3'>3.1 Language Modeling, Cloze, "
        "and Completion Tasks . . . . . . . . . . . . . . . . . . . . . .</style>"
    )
    assert _retention_evidence(toc, "plain text") is None
    assert _should_translate(toc, "plain text")
    calls = []

    def completion(messages, *, json_mode=False):
        calls.append(json_mode)
        if not json_mode:
            # The model echoes the protected source unchanged.
            return messages[-1]["content"].split("\n\n", 1)[-1]
        request = json.loads(messages[-1]["content"])
        markers = request["expected_markers"]
        return json.dumps(
            {"translation": " ".join(markers) + " 语言建模、完形填空与补全任务"},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        result = translator.do_translate(toc)
    finally:
        translator.gateway.close()
    assert calls == [False, True]
    assert "语言建模" in result


def test_venue_row_translation_that_drops_the_year_falls_back_to_source(monkeypatch):
    venue = "Published as a conference paper at ICLR 2021"

    def completion(messages, *, json_mode=False):
        return "作为会议论文发表"

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        assert translator.do_translate(venue) == venue
    finally:
        translator.gateway.close()


def test_batch_bibliography_rows_are_retained_not_sent(monkeypatch):
    # Rows after a References heading inside one batch are
    # reference rows by document structure: retained in routing,
    # while the heading and the appendix prose after the closing
    # heading still go to the model.
    fragment = "insic Dimensionality and Subspace Regularization for Low-Rank"
    rows = [
        {"id": 0, "input": "We propose a method.", "layout_label": "plain text"},
        {"id": 1, "input": "REFERENCES", "layout_label": "title"},
        {"id": 2, "input": fragment, "layout_label": "plain text"},
        {"id": 3, "input": "A Appendix", "layout_label": "title"},
        {"id": 4, "input": "We report further results.", "layout_label": "plain text"},
    ]
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        rows
    )
    sent = []
    # "REFERENCES" and "A Appendix" are fixed-label headings:
    # deterministic, never sent.
    outputs = {0: "我们提出一种方法。", 4: "我们报告进一步结果。"}

    def completion(messages, *, json_mode=False):
        sent_rows = paragraph_input(messages[-1]["content"])[1]
        sent.append([row["id"] for row in sent_rows])
        return json.dumps(
            [{"id": row["id"], "output": outputs[row["id"]]} for row in sent_rows],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        translated = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
        # A bibliography-only page selection retains reference rows
        # on the fallback path too, with no model request.
        translator.bibliography_only_selection = True
        assert translator.do_translate(fragment) == fragment
    finally:
        translator.gateway.close()
    assert sent == [[0, 4]]
    assert [row["output"] for row in translated] == [
        "我们提出一种方法。",
        "参考文献",
        fragment,
        "A. 附录",
        "我们报告进一步结果。",
    ]


def test_batch_row_layout_label_survives_into_fallback(monkeypatch):
    # Real GPT-3 contents page: the one-word title "Introduction" was
    # echoed by the title translator, the batch failed, and BabelDOC
    # retried the row through the ordinary callback, which carries no
    # layout label. Without the label the word read as a retainable
    # short fragment and came back untranslated; the coverage gate,
    # which sees the title label, then failed the whole task. The
    # fallback must classify the row with its batch layout label.
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": "Introduction", "layout_label": "title"}]
    )
    calls = []

    def completion(messages, *, json_mode=False):
        calls.append(messages[-1]["content"])
        if len(calls) == 1:
            return json.dumps({"title": "Introduction", "abstract": ""})
        return "引言"

    translator = _translator_with_completion(monkeypatch, completion)
    try:
        with pytest.raises(ServiceError):
            translator.do_llm_translate(prompt, {"request_json_mode": True})
        assert translator.do_translate("Introduction") == "引言"
    finally:
        translator.gateway.close()
    assert len(calls) == 2


def test_figure_rows_retain_while_caption_and_prose_translate(monkeypatch):
    # Adam gen-1925: legend lines reached the model alone and came
    # back in six inconsistent forms overprinting the figure,
    # while the caption translated normally. Geometry-proven
    # figure rows now retain whole in both routing paths; the
    # caption, body prose, and a sentence-shaped figure annotation
    # still reach the model.
    legend = "Adam{v1}dropout"
    caption = "Figure 1: Training cost on the full dataset."
    body = "We evaluate the optimizer on the full training set."
    annotation = "The red curve shows the training loss over the full run."
    document_lines = ["Adam+dropout", caption, body, annotation]
    keys = [bibliography_row_key(line) for line in document_lines]
    provenance = FigureTextProvenance(keys, "\n".join(keys))
    provenance.register_page(5, ["Adam+dropout", annotation])

    sent = []

    def completion(messages, *, json_mode=False):
        rows = paragraph_input(messages[-1]["content"])[1]
        sent.extend(row["input"] for row in rows)
        return json.dumps(
            [
                {
                    "id": row["id"],
                    "output": "译文内容段落研究方法实验结果分析模型数据。"
                    + " ".join(re.findall(r"\[\[V[1-9][0-9]*\]\]", row["input"])),
                }
                for row in rows
            ],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    translator.figure_rows = provenance
    try:
        prompt = (
            "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n"
            + json.dumps(
                [
                    {"id": 0, "input": legend, "layout_label": "fallback_line"},
                    {"id": 1, "input": caption, "layout_label": "figure_caption"},
                    {"id": 2, "input": body, "layout_label": "plain text"},
                    {"id": 3, "input": annotation, "layout_label": "fallback_line"},
                ]
            )
        )
        translated = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
        # The single-row fallback path retains the same row without
        # a model call, so a batch retry cannot re-send it alone.
        assert translator.do_translate(legend) == legend
    finally:
        translator.gateway.close()

    assert translated[0] == {"id": 0, "output": legend}
    assert all("译文内容段落" in row["output"] for row in translated[1:])
    assert len(sent) == 3
    assert not any("dropout" in row for row in sent)


def test_figure_label_repeated_in_body_retains_on_its_page(monkeypatch):
    # CLIP Figure 5: the dataset label also occurs as a whole line
    # on other pages, so only page-scoped proof retains it. The
    # batch's whole-line rows identify its page; the caption in
    # the same batch still translates, and the single-row fallback
    # retry retains through the remembered page without a model
    # call.
    caption = "Figure 5. Zero-shot CLIP is competitive with a probe."
    page_lines = [
        ["HatefulMemes", "We evaluate the model on every dataset here."],
        ["HatefulMemes", "CIFAR10", "Score (%)", caption],
        ["HatefulMemes", "The appendix lists every dataset we used."],
    ]
    provenance = FigureTextProvenance(
        document_page_line_keys=[
            [bibliography_row_key(line) for line in lines] for lines in page_lines
        ]
    )
    provenance.register_page(1, ["HatefulMemes", "CIFAR10", "Score (%)"])

    sent = []

    def completion(messages, *, json_mode=False):
        rows = paragraph_input(messages[-1]["content"])[1]
        sent.extend(row["input"] for row in rows)
        return json.dumps(
            [
                {
                    "id": row["id"],
                    "output": "译文内容段落研究方法实验结果分析模型数据。"
                    + " ".join(re.findall(r"\[\[V[1-9][0-9]*\]\]", row["input"])),
                }
                for row in rows
            ],
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    translator.figure_rows = provenance
    try:
        prompt = (
            "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n"
            + json.dumps(
                [
                    {"id": 0, "input": "CIFAR10", "layout_label": "fallback_line"},
                    {
                        "id": 1,
                        "input": "HatefulMemes",
                        "layout_label": "fallback_line",
                    },
                    {"id": 2, "input": caption, "layout_label": "figure_caption"},
                ]
            )
        )
        translated = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
        assert translator.do_translate("HatefulMemes") == "HatefulMemes"
    finally:
        translator.gateway.close()

    assert translated[0] == {"id": 0, "output": "CIFAR10"}
    assert translated[1] == {"id": 1, "output": "HatefulMemes"}
    assert "译文内容段落" in translated[2]["output"]
    assert len(sent) == 1 and sent[0].startswith("Figure")
