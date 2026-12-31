import json

import pymupdf

from scisvc.translation.document import DocumentContext, selected_reference_prefix
from tests.translation.support import (
    _batch_prompt,
    _batch_texts,
    _translator_with_completion,
)


def test_merged_reference_row_provenance_and_split_appendix_heading(monkeypatch):
    # Real DPO paper: BabelDOC merged four extracted author lines
    # into one 457-character callback row that matched no single
    # line, reached the model, and its empty reply failed the
    # whole paper. The appendix heading also extracted split
    # ("A" / "Mathematical Derivations", same size), so the
    # region never closed. Provenance must cover merged rows and
    # the split heading must close the region -- appendix prose
    # after it is not reference content.
    from scisvc.classification.provenance import bibliography_row_key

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
        assert selected_reference_prefix(document, 2, 2) == 0
        provenance = DocumentContext.read(document).bibliography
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
    from scisvc.classification.provenance import bibliography_row_key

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
        provenance = DocumentContext.read(document).bibliography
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
        assert bibliography_row_key("E\ufb03cient") == bibliography_row_key("Efficient")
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
        rows = _batch_texts(messages[-1]["content"])
        sent_rows.extend(rows.values())
        return json.dumps(
            {row_id: "模型。" for row_id in rows},
            ensure_ascii=False,
        )

    translator = _translator_with_completion(monkeypatch, completion)
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((72, 72), "References", fontsize=12)
    page.insert_text(
        (72, 110),
        "[15] Anirudh Goyal, Nan Rosemary Ke, Surya Ganguli. Variational walkback, 2017.",
        fontsize=9,
    )
    page.insert_text(
        (72, 140),
        "[24] Sicong Huang. Evaluating lossy compression rates of deep generative models, 2020.",
        fontsize=9,
    )
    page.insert_text(
        (72, 170),
        "[23] Jonathan Ho. Improving flow-based generative models, 2019.",
        fontsize=9,
    )
    try:
        translator.document_bibliography_rows = DocumentContext.read(document).bibliography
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
                _batch_prompt([{"id": 0, "input": "Model", "layout_label": "fallback_line"}]),
                {"request_json_mode": True},
            )
        )
        assert model_result[0]["output"] != "Model"
        assert sent_rows == ["Model"]
    finally:
        document.close()


def test_a_sliced_page_keeps_the_reference_tail_and_translates_the_appendix():
    reference = "A new approach to sentence alignment for scholarly documents."
    appendix = "We evaluate alignment on three additional datasets."
    with pymupdf.open() as full, pymupdf.open() as selected:
        before = full.new_page()
        before.insert_text((60, 45), "Private page outside the selection", fontsize=9)
        before.insert_text((60, 90), "References", fontsize=12)
        before.insert_text((60, 104), "[21] Lee and Kumar. 2023.", fontsize=8)
        page = full.new_page()
        page.insert_text((60, 40), reference, fontsize=8)
        page.insert_text((60, 100), "A", fontsize=12)
        page.insert_text((60, 116), "More experiments", fontsize=12)
        page.insert_text((60, 145), appendix, fontsize=9)
        prefix = selected_reference_prefix(full, 2, 2)
        assert prefix == 1
        selected.insert_pdf(full, from_page=1, to_page=1)
        context = DocumentContext.read(selected, prefix)
        assert not context.references_only
        assert context.bibliography.proves_reference_row(reference)
        assert not context.bibliography.proves_reference_row(appendix)
        assert "Private" not in context.source.texts[0]
        assert context.source.references == [{0}]


def test_a_numbered_ruled_float_can_precede_the_first_appendix_heading():
    text = "Names the topic of this document."

    def paper(rules, caption):
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((28, 35), "References", fontsize=12)
            page.insert_text((28, 60), "Smith and others, 2021, pp. 2-5.", fontsize=8)
            page = doc.new_page()
            rows = (
                f"Title     {text}\n"
                "Note     Explains the scope of a local remark.\n"
                "Math    Defines the relationships between values.\n"
                "List      Specifies a sequence in order."
            )
            page.insert_text((28, 38), rows, fontsize=8)
            page.insert_text((28, 94), caption, fontsize=8)
            page.insert_text((28, 130), "A. Author, Proceedings of Meeting, 2021.", fontsize=8)
            end = page.get_text("blocks")[0][2]
            for y in rules:
                page.draw_line((26, y), (end + 2, y), width=0.5)
            prefix = selected_reference_prefix(doc, 2, 2)
            full = DocumentContext.read(doc)
            doc.select([1])
            return full, DocumentContext.read(doc, prefix)

    title = "Table 4: Definitions of labels used in this study."
    full, sample = paper([41, 52, 63], title)
    for ctx in (full, sample):
        assert not ctx.references_only and not ctx.starts_in_references
        assert not ctx.bibliography.proves_reference_row(text)
        assert ctx.source.references[-1] == {2}
    for rules, caption in [([52], title), ([41, 52, 63], "Lee and others, Study of Tables, 2021.")]:
        _, sample = paper(rules, caption)
        assert sample.references_only and sample.starts_in_references
        assert sample.bibliography.proves_reference_row(text)
