import pymupdf
import pytest

from scisvc.classification.decision import classify_row
from scisvc.translation.document import DocumentContext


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
        labels = DocumentContext.read(document).labels

    assert header.casefold() in labels
    assert footer.casefold() in labels
    assert body.casefold() not in labels
