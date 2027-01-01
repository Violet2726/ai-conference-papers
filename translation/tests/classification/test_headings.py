import pymupdf
import pytest

from scisvc.classification.annotations import is_code_fragment
from scisvc.classification.citations import _is_bibliographic_reference
from scisvc.classification.decision import classify_row
from scisvc.classification.rows import preserve_document_label
from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import protect
from scisvc.text_shape import is_uppercase_heading
from scisvc.translation.document import DocumentContext


def test_small_caps_headings_translate_by_word_shape_not_vocabulary():
    # Small-caps headings extract as capitals whatever their words;
    # long ordinary words and possessives are styled prose, while a
    # short capital name after a section number reaches the model
    # with no Han demanded of a faithful unchanged rendering.
    for source in (
        "2.1 ADAM’S UPDATE RULE",
        "ADAM’S UPDATE RULE",
        "7 EXTENSIONS",
        "EXTENSIONS",
        "9 ACKNOWLEDGMENTS",
        "ACKNOWLEDGMENTS",
    ):
        assert is_uppercase_heading(source), source
        classification = classify_row(source, "title")
        assert not classification.preserve, source
        assert classification.should_translate, source
        protected, markers = protect(source)
        assert not any(value.isalpha() and value.isupper() for value in markers.values()), source
    assert is_uppercase_heading("7.1 ADAMAX")
    assert classify_row("7.1 ADAMAX", "title").should_translate
    validate_paragraph("7.1 ADAMAX", "7.1 AdaMax", layout_label="title", required=True)
    # Bare acronym lists and single short names stay protected.
    for source in ("CNN RNN LSTM GRU", "BERT", "ADAMAX", "CLIP BLIP"):
        assert not is_uppercase_heading(source), source
        assert classify_row(source, "plain text").preserve, source
    with pytest.raises(ServiceError):
        validate_paragraph("7 EXTENSIONS", "7 EXTENSIONS", layout_label="title", required=True)
    validate_paragraph("7 EXTENSIONS", "7 扩展", layout_label="title", required=True)


def test_latexit_figure_annotation_is_retained_not_translated():
    # LaTeXit embeds equation source between latexit markers inside
    # figures; extraction surfaces glyph fragments as a fallback row.
    # There is no prose to translate, so the row is withheld like code
    # instead of failing coverage when the model echoes the fragments.
    for source in (
        '{v1}latexit sha1_base{v2}"l4LvSgM7PR7I/kkuy5soikK4gpU{v3}"{v4}'
        "AAAEoXictVLditNAFE7XqGv92a5eejOYLexKLU0VFKRQ9EYvhCrb3YUklOlk2g6"
        "dnzBzYrcb8zK{v5}lU/gazhJK6atuiB4YODM{v6}T/n{v7}YJZwY6nW{v8}vRvuzVu"
        "{v9}/U7967/{v10}CgcfjwzKhUEzokiit9McaGcibpEBhwepFoisWY0/Px/G3hP"
        "{v17}/latexit{v18}",
        'latexit " " T/n vRvuzVu / eJc /latexit',
        'latexit " " sd /latexit',
        # The same payload on its other surfaces: engine input keeps
        # the angle brackets and the sha1_base64= attribute, and a
        # bracketless extraction keeps the attribute without them.
        # Neither matched before, so the row reached the model, was
        # echoed, and burned a batch plus per-row fallback (DDPM).
        '<latexit sha1_base64="l4LvSgM7PR7I/kkuy5soikK4gpU=">'
        "AAAEoXictVLditNAFE7XqGv92a5eejOYLexKLU0VFKRQ9EYvhCrb3YUklOlk2g6"
        "dnzBzYrcb8zK+lU/gazhJK6atuiB4YODM+T/n+8YJZwY6nW/vRvuzVu/U7967/"
        "</latexit>",
        'latexit sha1_base64="l4LvSgM7PR7I/kkuy5soikK4gpU="'
        "AAAEoXictVLditNAFE7XqGv92a5eejOYLexKLU0VFKRQ9EYvhCrb3YUklOlk2g6"
        "dnzBzYrcb8zK+lU/gazhJK6atuiB4YODM+T/n+8YJZwY6nW/vRvuzVu/U7967/"
        "/latexit",
    ):
        assert classify_row(source, "fallback_line").evidence == "annotation"
        assert classify_row(source, "fallback_line").preserve
        assert not classify_row(source, "fallback_line").should_translate
        validate_paragraph(source, source, layout_label="fallback_line")


def test_prose_mentioning_latexit_still_translates():
    source = (
        "We typeset the figure equations with latexit and export each "
        "annotation as /latexit-delimited metadata for later editing."
    )
    assert not classify_row(source).preserve
    assert classify_row(source).should_translate
    with pytest.raises(ServiceError):
        validate_paragraph(source, source)


def test_technical_prose_with_control_words_and_math_is_not_code():
    source = (
        "for ‘temperatures’ T < 1, and demonstrate that approximate tempered "
        "posteriors outperform the Bayes posterior"
    )
    assert not is_code_fragment(source)
    assert not classify_row(source).preserve
    assert classify_row(source).should_translate


def test_all_caps_section_and_table_headings_are_translated():
    assert is_uppercase_heading("K.1.2. EXISTING EVIDENCE")
    assert is_uppercase_heading("LAPLACE PRIOR")
    assert not is_uppercase_heading("CIFAR-100 VI")
    assert not is_uppercase_heading("MAP")
    assert classify_row("K.1.2. EXISTING EVIDENCE", "plain text").should_translate
    assert classify_row("LAPLACE PRIOR", "plain text").should_translate
    assert not classify_row("CIFAR-100 VI", "plain text").should_translate
    assert not classify_row("MAP", "plain text").should_translate
    protected, markers = protect("HUMAN EVAL.")
    assert protected == "HUMAN EVAL."
    assert markers == {}
    assert protect("BLEU")[1]


def test_multi_entry_bibliography_column_is_retained_as_reference():
    column = (
        "Yuntian Deng, Anton Bakhtin, Myle Ott, Arthur Szlam, and Marc Ranzato. "
        "2020. Residual energy-based models for text generation. arXiv preprint "
        "arXiv:2004.12195. Laurent Dinh, David Krueger, and Yoshua Bengio. 2014. "
        "NICE: Non-linear independent components estimation. arXiv preprint "
        "arXiv:1410.8516. Laurent Dinh, Jascha Sohl-Dickstein, and Samy Bengio. "
        "2016. Density estimation using Real NVP. In International Conference on "
        "Learning Representations. Yilun Du and Igor Mordatch. 2019. Implicit "
        "generation and modeling with energy based models. In Advances in "
        "Neural Information Processing Systems, pages 3608-3618."
    )
    assert _is_bibliographic_reference(column)
    assert classify_row(column, "plain text").preserve
    assert not classify_row(column, "plain text").should_translate
    # Body prose citing two papers is not a bibliography column.
    prose = (
        "Deng, Bakhtin, and Szlam proposed residual energy models in 2020, "
        "while Dinh, Krueger, and Bengio introduced NICE in 2014; we build "
        "on both lines of work and compare against them in the experiments."
    )
    assert not _is_bibliographic_reference(prose)
    assert classify_row(prose).should_translate


def test_legal_notice_row_has_retention_evidence():
    row = (
        "Proceedings of the 42nd International Conference on Machine Learning, "
        "PMLR 267, 2025. Copyright 2025 by the author(s). License: CC BY 4.0."
    )
    assert classify_row(row, "abandon").evidence == "legal"
    assert not classify_row(row, "abandon").should_translate


@pytest.mark.parametrize(
    "font,mode,expected",
    [("cour", 0, "tree-search"), ("helv", 0, ""), ("cour", 3, "")],
)
def test_title_project_name_requires_independent_visible_type_evidence(font, mode, expected):
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 80), "tree-search (a search library)", fontsize=14)
        page.insert_text((72, 120), "Install the library")
        page.insert_text((170, 120), "tree-search", fontname=font, render_mode=mode)
        assert DocumentContext.read(document).name == expected


def test_title_repeated_as_running_head_is_not_preserved_by_text_alone():
    title = "Evaluating new methods on historical data"
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 120), title)
        for _ in range(2):
            document.new_page().insert_text((72, 28), title)
        labels = DocumentContext.read(document).labels
        assert title.lower() not in labels
        assert not preserve_document_label(title, "title", labels)
        assert not preserve_document_label(title, "plain text", labels)


def test_repeated_running_header_without_body_copy_is_preserved():
    header = "Do BNNs Actually Behave Like Bayesian Models?"
    with pymupdf.open() as document:
        for _ in range(3):
            page = document.new_page()
            page.insert_text((72, 28), header)
            page.insert_text((72, 120), "We study Bayesian models.")
        labels = DocumentContext.read(document).labels
    assert header.lower() in labels
    assert preserve_document_label(header, "plain text", labels)


def test_author_row_mislabeled_as_title_is_still_preserved():
    author = "Feng Liu"
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 120), f"{author}\nThe University of Melbourne")
        labels = DocumentContext.read(document).labels

    assert author.lower() in labels
    assert preserve_document_label(f"<style id='1'>{author}</style>{{v1}}", "title", labels)


def test_contact_layout_requires_an_address_line_and_no_prose():
    name = "Jana Keller, Sam Patel"
    address = "jk23@example.edu"
    block = f"<style id='1'>{name}</style>{{v2}}<style id='3'>University of Bonn</style>{address}"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 120), f"{name}\nUniversity of Bonn\n{address}")
        page.insert_text((72, 240), "Contact another@example.edu for training data.")
        page.insert_text((72, 620), "notes@example.edu")
        labels = DocumentContext.read(document).labels
    assert preserve_document_label(block, "plain text", labels)
    assert not preserve_document_label(block, "title", labels)
    assert not preserve_document_label(block, "figure_caption", labels)
    for other in ("another@example.edu", "notes@example.edu", "jk24@example.edu"):
        assert not preserve_document_label(block.replace(address, other), "plain text", labels)
    assert not preserve_document_label(block + " requested data.", "plain text", labels)
    assert not preserve_document_label("Contact " + block + " for details.", "plain text", labels)


def test_combined_byline_needs_the_entire_set_of_addresses_in_independent_lines():
    mail = "x@college.edu, y@institute.org"
    shared = "{amy, bob}@lab.edu"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 110), mail)
        page.insert_text((72, 132), shared)
        labels = DocumentContext.read(doc).labels
    group = "June Lee{v1} Vic Jones{v2} Faculty of Science "
    assert preserve_document_label(group + mail, "plain text", labels)
    assert preserve_document_label(group + shared, "plain text", labels)
    assert not preserve_document_label(group + mail + ", a@other.org", "plain text", labels)
    assert not preserve_document_label(
        group + " collected these data. " + mail, "plain text", labels
    )
