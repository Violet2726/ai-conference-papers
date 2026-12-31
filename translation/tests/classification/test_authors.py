import pytest

from scisvc.classification.decision import classify_row
from scisvc.classification.people import is_author_line
from scisvc.classification.rows import title_fragment_context


def test_author_name_mislabeled_as_title_has_retention_evidence():
    # BabelDOC labels single author names with affiliation markers as
    # "title" on some first pages. Such rows reach the model like any
    # other row; retention evidence is what lets an unchanged result
    # stand, instead of a classifier withholding them beforehand.
    assert classify_row("Llion Jones∗", "title").evidence
    # BabelDOC passes the superscript marker as a {vN} placeholder.
    assert classify_row("Llion Jones{v1}", "title").evidence
    # ...or as an engine placeholder marker hiding the superscript
    # entirely (real96 Attention full run: the model's correct echo
    # of the name failed coverage as untranslated prose).
    assert classify_row("Llion Jones[[V1]]", "title").evidence == "marked_name"
    # A styled heading carrying the same marker shape stays required
    # prose: heading words disqualify the name reading.
    assert not classify_row("Related Work[[V2]]", "title").evidence
    assert not classify_row("Model Architecture[[V3]]", "title").evidence
    # Evidence outranks the title label in the requirement decision
    # too: an author name mislabelled "title" is not required prose,
    # while a heading carrying the same marker shape still is.
    assert not classify_row("Llion Jones[[V4]]", "title").should_translate
    assert not classify_row("Llion Jones∗", "title").should_translate
    # The affiliation superscript flattened into the text is the same
    # marker in another serialization: an anonymized submission's
    # author row labelled "title" is retainable, not required prose
    # (the model's correct echo failed coverage as a language
    # mismatch on a 27-page anonymous manuscript).
    assert classify_row("Anonymous Authors1", "title").evidence == "marked_name"
    assert not classify_row("Anonymous Authors1", "title").should_translate
    assert classify_row("John Smith1, Jane Doe2", "title").evidence == "marked_name"
    assert not classify_row("Ashish Vaswani1 Noam Shazeer1", "title").should_translate
    # Headings stay required: standalone section/page numbers are not
    # glued superscripts, and heading words disqualify the name
    # reading even with a glued digit.
    assert classify_row("7 Related Work 39", "title").should_translate
    assert classify_row("3 Model Architecture", "title").should_translate
    assert classify_row("Related Work1", "title").should_translate
    assert classify_row("Related Work[[V5]]", "title").should_translate
    assert classify_row("Attention Is All You Need", "title").should_translate
    # Author blocks combine name, affiliation, and email in one row.
    assert classify_row("Google Research llion@google.com", "plain text").evidence
    assert classify_row(
        "<style id='1'>Aidan N. Gomez</style>{v3}University of Toronto aidan@cs.toronto.edu",
        "plain text",
    ).evidence
    assert classify_row(
        "Jacob Devlin Ming-Wei Chang Kenton Lee Kristina Toutanova"
        "<style id='1'>GoogleAI Language</style>{v3}"
        "<style id='4'>jacobdevlin,mingweichang,kentonl,kristout</style>{v6}"
        "<style id='7'>@google.com</style>",
        "plain text",
    ).evidence
    assert not classify_row("Llion Jones{v1}", "title").preserve
    contexts, required_ids = title_fragment_context(
        [{"id": 1, "input": "Llion Jones∗", "layout_label": "title"}]
    )
    assert contexts == []
    assert required_ids == set()
    assert not classify_row("Attention Is All You Need", "title").evidence
    # A title-labelled heading without contact/marker evidence is a
    # heading, not an author row (GPT-3 table of contents, real rows):
    # it is required prose for the gate and an ordinary batch row.
    heading = "<style id='1'>7 Related Work </style><style id='3'>39</style>"
    contexts, required_ids = title_fragment_context(
        [{"id": 7, "input": heading, "layout_label": "title"}]
    )
    assert contexts == []
    assert required_ids == set()
    assert classify_row(heading, "title").should_translate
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
    assert classify_row(gan_row, "plain text").evidence == "affiliation"
    assert not classify_row(gan_row, "plain text").should_translate
    # Output inspection classifies the flattened PDF text instead,
    # where the accented letters are present rather than hidden in
    # markers; both serializations must reach the same evidence or
    # the gate rejects the echo the routing accepted (real105).
    assert (
        classify_row(
            "Ian J. Goodfellow, Jean Pouget-Abadie∗, Mehdi Mirza, Bing Xu, "
            "David Warde-Farley, Sherjil Ozair†, Aaron Courville, "
            "Yoshua Bengio‡ D ́epartement d’informatique et de recherche "
            "op ́erationnelle Universit ́e de Montr ́eal Montr ́eal, "
            "QC H3C 3J7",
            "plain text",
        ).evidence
        == "affiliation"
    )
    # A single author with the same affiliation shape.
    assert (
        classify_row(
            "Yoshua Bengio Departement d'informatique et de recherche "
            "operationnelle Universite de Montreal",
            "plain text",
        ).evidence
        == "affiliation"
    )
    # Sentence prose sharing a row with an affiliation stays
    # translatable: contribution footnotes and body sentences carry
    # English sentence apparatus the noun phrase never does.
    assert not classify_row(
        "Jean Pouget-Abadie is visiting Universite de Montreal from Ecole Polytechnique.",
        "abandon",
    ).evidence
    assert not classify_row(
        "John Smith, Mary Lee, Department of Statistics, show that the method improves accuracy",
        "plain text",
    ).evidence
    # Venue footers are bibliographic metadata with retention evidence.
    assert (
        classify_row(
            "31st Conference on Neural Information Processing Systems "
            "(NIPS 2017), Long Beach, CA, USA.",
            "abandon",
        ).evidence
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
    assert classify_row(footnote, "abandon").evidence == "affiliation"
    assert not classify_row("Therefore, H{v1}H{v2}with probability one.", "plain text").evidence
    assert not classify_row("Related Work{v1}", "title").evidence
    assert not classify_row("3 University Partnerships {v1}", "title").evidence
    assert classify_row("Llion Jones{v1}", "title").evidence == "marked_name"
    # An accented affiliation letter hidden in a placeholder splits
    # its word ("Z{v3}urich"); the lowercase fragment must not read
    # as prose and send the author block to translation (CoVe, EMNLP:
    # the model's echo of this row failed whole-paper coverage).
    assert (
        classify_row(
            "Shehzaad Dhuliawala<style id='1'>Meta AI & ETH Z</style>"
            "{v3}<style id='4'>urich</style>",
            "plain text",
        ).evidence
        == "marked_name"
    )
    # The same placeholder shape inside prose stays accountable.
    assert classify_row("Therefore, H{v1}H{v2}with probability one.", "plain text").evidence is None
    # The coverage gate judges the flattened pdf_unicode form, where
    # the accent is a combining mark ("Z \u0308urich") and no marker
    # remains; it must reach the same retention verdict as routing,
    # as must the fallback line cut before the accented fragment.
    assert (
        classify_row("Shehzaad Dhuliawala Meta AI & ETH Z \u0308urich", "plain text").evidence
        == "affiliation"
    )
    assert (
        classify_row("Shehzaad Dhuliawala Meta AI & ETH Z", "fallback_line").evidence
        == "affiliation"
    )


def test_author_lines_need_more_than_a_bare_name_sequence():
    attention_authors = (
        "Ashish Vaswani∗ Noam Shazeer∗ Niki Parmar∗ Jakob Uszkiewicz∗ "
        "Llion Jones∗ Aidan N. Gomez∗ Łukasz Kaiser∗ Illia Polosukhin∗"
    )
    bert_authors = "Jacob Devlin Ming-Wei Chang Kenton Lee Kristina Toutanova"
    assert is_author_line(attention_authors)
    assert is_author_line(bert_authors)
    assert classify_row(attention_authors, "plain text").evidence
    assert classify_row(bert_authors, "plain text").evidence == "name_sequence"
    assert not classify_row(bert_authors, "plain text").preserve
    assert classify_row(bert_authors, "plain text").should_translate
    # A title-case heading is not an author line and must be translated.
    assert not is_author_line("Model Architecture")
    assert classify_row("3 Model Architecture", "plain text").should_translate
    assert classify_row("3.1 Encoder and Decoder Stacks", "plain text").should_translate
    assert classify_row("Experimental Setup", "plain text").should_translate
    assert classify_row("Ablation Studies", "plain text").should_translate
