import pytest

from scisvc.classification.decision import (
    _preserve_source_content,
    _retention_evidence,
    _should_translate,
    classify_row,
)
from scisvc.classification.people import is_author_line
from scisvc.classification.rows import title_fragment_context


def test_author_name_mislabeled_as_title_has_retention_evidence():
    # BabelDOC labels single author names with affiliation markers as
    # "title" on some first pages. Such rows reach the model like any
    # other row; retention evidence is what lets an unchanged result
    # stand, instead of a classifier withholding them beforehand.
    assert _retention_evidence("Llion Jones∗", "title")
    # BabelDOC passes the superscript marker as a {vN} placeholder.
    assert _retention_evidence("Llion Jones{v1}", "title")
    # ...or as an engine placeholder marker hiding the superscript
    # entirely (real96 Attention full run: the model's correct echo
    # of the name failed coverage as untranslated prose).
    assert _retention_evidence("Llion Jones[[V1]]", "title") == "marked_name"
    # A styled heading carrying the same marker shape stays required
    # prose: heading words disqualify the name reading.
    assert not _retention_evidence("Related Work[[V2]]", "title")
    assert not _retention_evidence("Model Architecture[[V3]]", "title")
    # Evidence outranks the title label in the requirement decision
    # too: an author name mislabelled "title" is not required prose,
    # while a heading carrying the same marker shape still is.
    assert not _should_translate("Llion Jones[[V4]]", "title")
    assert not _should_translate("Llion Jones∗", "title")
    # The affiliation superscript flattened into the text is the same
    # marker in another serialization: an anonymized submission's
    # author row labelled "title" is retainable, not required prose
    # (the model's correct echo failed coverage as a language
    # mismatch on a 27-page anonymous manuscript).
    assert _retention_evidence("Anonymous Authors1", "title") == "marked_name"
    assert not _should_translate("Anonymous Authors1", "title")
    assert _retention_evidence("John Smith1, Jane Doe2", "title") == "marked_name"
    assert not _should_translate("Ashish Vaswani1 Noam Shazeer1", "title")
    # Headings stay required: standalone section/page numbers are not
    # glued superscripts, and heading words disqualify the name
    # reading even with a glued digit.
    assert _should_translate("7 Related Work 39", "title")
    assert _should_translate("3 Model Architecture", "title")
    assert _should_translate("Related Work1", "title")
    assert _should_translate("Related Work[[V5]]", "title")
    assert _should_translate("Attention Is All You Need", "title")
    # Author blocks combine name, affiliation, and email in one row.
    assert _retention_evidence("Google Research llion@google.com", "plain text")
    assert _retention_evidence(
        "<style id='1'>Aidan N. Gomez</style>{v3}University of Toronto aidan@cs.toronto.edu",
        "plain text",
    )
    assert _retention_evidence(
        "Jacob Devlin Ming-Wei Chang Kenton Lee Kristina Toutanova"
        "<style id='1'>GoogleAI Language</style>{v3}"
        "<style id='4'>jacobdevlin,mingweichang,kentonl,kristout</style>{v6}"
        "<style id='7'>@google.com</style>",
        "plain text",
    )
    assert not _preserve_source_content("Llion Jones{v1}", "title")
    contexts, required_ids = title_fragment_context(
        [{"id": 1, "input": "Llion Jones∗", "layout_label": "title"}]
    )
    assert contexts == []
    assert required_ids == set()
    assert not _retention_evidence("Attention Is All You Need", "title")
    # A title-labelled heading without contact/marker evidence is a
    # heading, not an author row (GPT-3 table of contents, real rows):
    # it is required prose for the gate and an ordinary batch row.
    heading = "<style id='1'>7 Related Work </style><style id='3'>39</style>"
    contexts, required_ids = title_fragment_context(
        [{"id": 7, "input": heading, "layout_label": "title"}]
    )
    assert contexts == []
    assert required_ids == set()
    assert _should_translate(heading, "title")
    # Author list glued to a non-English affiliation in one row
    # (real104 GAN first page): the affiliation's lowercase words
    # tripped the prose gate, so the institution was translated
    # with accent fragments while the names were kept. Accented
    # letters arrive hidden in stacked markers, splitting the
    # affiliation words into single-letter fragments.
    gan_row = (
        "Ian J. Goodfellow, Jean Pouget-Abadie[[V6]], "
        "Mehdi Mirza, Bing Xu, David Warde-Farley, "
        "Sherjil Ozair[[V7]], Aaron Courville, "
        "Yoshua Bengio[[V8]][[V1]]"
        "D[[V2]][[V9]]"
        "[[V3]]epartement d’informatique et de "
        "recherche op[[V4]][[V10]]"
        "[[V5]]erationnelle "
        "Universit[[V6]][[V11]]"
        "[[V7]]e de Montr[[V8]]"
        "[[V12]][[V9]]eal "
        "Montr[[V10]][[V13]]"
        "[[V11]]eal, [[V12]] "
        "[[V13]] [[V14]]7"
        "[[V15]]"
    )
    assert _retention_evidence(gan_row, "plain text") == "affiliation"
    assert not _should_translate(gan_row, "plain text")
    # Output inspection classifies the flattened PDF text instead,
    # where the accented letters are present rather than hidden in
    # markers; both serializations must reach the same evidence or
    # the gate rejects the echo the routing accepted (real105).
    assert (
        _retention_evidence(
            "Ian J. Goodfellow, Jean Pouget-Abadie∗, Mehdi Mirza, Bing Xu, "
            "David Warde-Farley, Sherjil Ozair†, Aaron Courville, "
            "Yoshua Bengio‡ D ́epartement d’informatique et de recherche "
            "op ́erationnelle Universit ́e de Montr ́eal Montr ́eal, "
            "QC H3C 3J7",
            "plain text",
        )
        == "affiliation"
    )
    # A single author with the same affiliation shape.
    assert (
        _retention_evidence(
            "Yoshua Bengio Departement d'informatique et de recherche "
            "operationnelle Universite de Montreal",
            "plain text",
        )
        == "affiliation"
    )
    # Sentence prose sharing a row with an affiliation stays
    # translatable: contribution footnotes and body sentences carry
    # English sentence apparatus the noun phrase never does.
    assert not _retention_evidence(
        "Jean Pouget-Abadie is visiting Universite de Montreal from Ecole Polytechnique.",
        "abandon",
    )
    assert not _retention_evidence(
        "John Smith, Mary Lee, Department of Statistics, show that the method improves accuracy",
        "plain text",
    )
    # Venue footers are bibliographic metadata with retention evidence.
    assert (
        _retention_evidence(
            "31st Conference on Neural Information Processing Systems "
            "(NIPS 2017), Long Beach, CA, USA.",
            "abandon",
        )
        == "venue"
    )


@pytest.mark.parametrize(
    "source",
    (
        "∗University of Illinois at Urbana-Champaign",
        "†University of Illinois at Urbana-Champaign.",
        "{v1}University of Illinois at Urbana-Champaign",
    ),
)
def test_affiliation_superscripts_do_not_make_unit_lines_translatable(source):
    classification = classify_row(source, "abandon")
    assert classification.evidence == "affiliation"
    assert not classification.should_translate


def test_multi_affiliation_footnote_with_markers_has_retention_evidence():
    # A first-page affiliation footnote (several institutions plus a
    # correspondence line) whose superscripts and email arrive as
    # markers is not an author line, and marker presence alone must
    # not disqualify it: on a real ICML paper the model's mostly
    # proper-noun rendering failed language validation, repair echoed,
    # and the whole task failed coverage. The same marker on prose or
    # a heading stays accountable.
    footnote = (
        "[[V14]]School of Computer Science, Carnegie Mellon University, "
        "Pittsburgh, [[V1]] [[V15]]School of "
        "Environment and Society, Institute of Science Tokyo, Tokyo, Japan "
        "[[V16]]Japan Society for the Promo- tion of Science, Tokyo, "
        "Japan. Correspondence to: Yuxuan Li[[V17]]"
        "[[V2]][[V18]]."
    )
    assert _retention_evidence(footnote, "abandon") == "affiliation"
    assert not _retention_evidence("Therefore, H{v1}H{v2}with probability one.", "plain text")
    assert not _retention_evidence("Related Work{v1}", "title")
    assert not _retention_evidence("3 University Partnerships {v1}", "title")
    assert _retention_evidence("Llion Jones{v1}", "title") == "marked_name"
    # An accented affiliation letter hidden in a placeholder splits
    # its word ("Z{v3}urich"); the lowercase fragment must not read
    # as prose and send the author block to translation (CoVe, EMNLP:
    # the model's echo of this row failed whole-paper coverage).
    assert (
        _retention_evidence(
            "Shehzaad Dhuliawala<style id='1'>Meta AI & ETH Z</style>"
            "{v3}<style id='4'>urich</style>",
            "plain text",
        )
        == "marked_name"
    )
    # The same placeholder shape inside prose stays accountable.
    assert _retention_evidence("Therefore, H{v1}H{v2}with probability one.", "plain text") is None
    # The coverage gate judges the flattened pdf_unicode form, where
    # the accent is a combining mark ("Z \u0308urich") and no marker
    # remains; it must reach the same retention verdict as routing,
    # as must the fallback line cut before the accented fragment.
    assert (
        _retention_evidence("Shehzaad Dhuliawala Meta AI & ETH Z \u0308urich", "plain text")
        == "affiliation"
    )
    assert (
        _retention_evidence("Shehzaad Dhuliawala Meta AI & ETH Z", "fallback_line") == "affiliation"
    )


def test_author_lines_with_superscript_markers_and_bare_name_sequences_are_preserved():
    attention_authors = (
        "Ashish Vaswani∗ Noam Shazeer∗ Niki Parmar∗ Jakob Uszkiewicz∗ "
        "Llion Jones∗ Aidan N. Gomez∗ Łukasz Kaiser∗ Illia Polosukhin∗"
    )
    bert_authors = "Jacob Devlin Ming-Wei Chang Kenton Lee Kristina Toutanova"
    assert is_author_line(attention_authors)
    assert is_author_line(bert_authors)
    assert _retention_evidence(attention_authors, "plain text")
    assert _retention_evidence(bert_authors, "plain text") == "name_sequence"
    assert not _preserve_source_content(bert_authors, "plain text")
    assert not _should_translate(bert_authors, "plain text")
    # A title-case heading is not an author line and must be translated.
    assert not is_author_line("Model Architecture")
    assert _should_translate("3 Model Architecture", "plain text")
    assert _should_translate("3.1 Encoder and Decoder Stacks", "plain text")
    assert _should_translate("Experimental Setup", "plain text")
    assert _should_translate("Ablation Studies", "plain text")
