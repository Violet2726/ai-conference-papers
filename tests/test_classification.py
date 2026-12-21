import pymupdf
import pytest

from scisvc.babeldoc_adapter import _document_labels
from scisvc.content_classification import (
    BibliographyProvenance,
    FigureTextProvenance,
    _is_bibliographic_reference,
    _is_proceedings_masthead,
    _preserve_source_content,
    _retention_evidence,
    _should_translate,
    bibliography_line_regions,
    bibliography_region,
    bibliography_row_key,
    bibliography_selection_state,
    bibliography_spans,
    classify_row,
    figure_retention_applies,
    is_author_line,
    is_code_fragment,
    preserve_document_label,
    title_fragment_context,
)
from scisvc.errors import ServiceError
from scisvc.output_inspection import _has_retained_english_annotation, _unchanged_english_run
from scisvc.paragraph_validation import validate_paragraph
from scisvc.protection import protect
from scisvc.text_shape import is_uppercase_heading
from scisvc.translation_quality import _is_refusal


def test_standalone_section_title_is_an_ordinary_batch_row():
    # Only a title split across two visual rows needs unit translation.
    # A standalone heading shares the paragraph batch request with its
    # neighbouring prose instead of costing its own title request
    # (31 of 146 requests on the BERT full-paper run); the coverage
    # gate still requires it via _should_translate.
    source = "C. Martingale Posteriors: A Review"
    contexts, required_ids = title_fragment_context(
        [{"id": 3, "input": source, "layout_label": "title"}]
    )

    assert contexts == []
    assert required_ids == set()
    assert _should_translate(source, "title")


def test_compact_unicode_minus_does_not_hide_surrounding_prose():
    prose = f"offset along x{chr(0x2212)}y"
    one_letter_start = f"A variable x{chr(0x2212)}y"
    expression = f"x{chr(0x2212)}y"
    function_difference = f"log p {chr(0x2212)} log q"
    prose_around_function_difference = f"We compare log p {chr(0x2212)} log q with baseline."
    function_application_difference = f"log p(x) {chr(0x2212)} log q(x)"
    prose_around_function_application = f"Offset {function_application_difference}"
    nested_function_difference = f"log p(f(x)) {chr(0x2212)} log q(f(x))"
    prose_around_nested_function = f"Offset {nested_function_difference}"
    parenthetical_difference = f"p(x) {chr(0x2212)} q(x)"
    labeled_parenthetical_difference = f"Difference: {parenthetical_difference}"
    wrapped_difference = f"({parenthetical_difference})"
    labeled_wrapped_difference = f"Difference: {wrapped_difference}"
    unary_right_difference = f"theta {chr(0x2212)} {chr(0x2212)}theta"
    nested_unary_right_difference = f"p(f(x)) {chr(0x2212)} {chr(0x2212)}q(g(x))"
    parenthesized_unary_difference = f"theta {chr(0x2212)} ({chr(0x2212)}theta)"
    unary_left_difference = f"{chr(0x2212)}theta {chr(0x2212)} phi"
    symbol_labeled_difference = f"f: {wrapped_difference}"
    symbol_labeled_function_difference = f"f: log p(x) {chr(0x2212)} log q(x)"
    colonless_prose_label = f"Difference (x+y) {chr(0x2212)} (z+w)"
    imperative_formula = f"Compute x{chr(0x2212)}y"
    additive_expression = f"x + y {chr(0x2212)} z + w"
    prose_additive_expression = f"Compute {additive_expression}"
    addition_only_functions = "max(x) + min(y)"
    prose_addition = "Compute x+y"
    temperature_difference = f"temperature {chr(0x2212)} baseline"
    temperature_addition = "temperature + baseline"
    mixed_operator_temperature_expression = f"temperature + baseline {chr(0x2212)} reference"
    prose_mixed_operator_expression = f"Compute temperature + baseline {chr(0x2212)} reference"

    assert classify_row(prose, "plain text").should_translate
    assert classify_row(one_letter_start, "plain text").should_translate
    assert classify_row(expression, "plain text").evidence == "no_prose"
    assert not classify_row(expression, "plain text").should_translate
    formula_classification = classify_row(function_difference, "plain text")
    assert formula_classification.evidence == "no_prose"
    assert not formula_classification.should_translate
    assert classify_row(prose_around_function_difference, "plain text").should_translate
    application_classification = classify_row(function_application_difference, "plain text")
    assert application_classification.evidence == "no_prose"
    assert not application_classification.should_translate
    assert classify_row(prose_around_function_application, "plain text").should_translate
    nested_classification = classify_row(nested_function_difference, "plain text")
    assert nested_classification.evidence == "no_prose"
    assert not nested_classification.should_translate
    assert classify_row(prose_around_nested_function, "plain text").should_translate
    assert classify_row(parenthetical_difference, "plain text").evidence == "no_prose"
    assert classify_row(labeled_parenthetical_difference, "plain text").should_translate
    assert classify_row(wrapped_difference, "plain text").evidence == "no_prose"
    assert classify_row(labeled_wrapped_difference, "plain text").should_translate
    assert classify_row(colonless_prose_label, "plain text").should_translate
    for formula in (
        unary_right_difference,
        nested_unary_right_difference,
        parenthesized_unary_difference,
        unary_left_difference,
        symbol_labeled_difference,
        symbol_labeled_function_difference,
        additive_expression,
        f"log x + y {chr(0x2212)} z + w",
    ):
        classification = classify_row(formula, "plain text")
        assert classification.evidence == "no_prose", (formula, classification)
        assert not classification.should_translate, (formula, classification)
    assert classify_row(imperative_formula, "plain text").should_translate
    assert classify_row(prose_additive_expression, "plain text").should_translate
    addition_formula_classification = classify_row(addition_only_functions, "plain text")
    assert addition_formula_classification.evidence == "no_prose"
    assert not addition_formula_classification.should_translate
    assert classify_row(prose_addition, "plain text").should_translate
    for formula in (
        temperature_difference,
        temperature_addition,
        mixed_operator_temperature_expression,
    ):
        classification = classify_row(formula, "plain text")
        assert classification.evidence == "no_prose", (formula, classification)
        assert not classification.should_translate, (formula, classification)
    assert classify_row(prose_mixed_operator_expression, "plain text").should_translate


def test_unicode_negative_values_in_prose_are_translated():
    compact_negative = f"A {chr(0x2212)}3 {chr(0x00B0)}C change"
    spaced_negative = f"The temperature was {chr(0x2212)} 3 {chr(0x00B0)}C."
    single_word_temperature = f"temperature {chr(0x2212)}3 {chr(0x00B0)}C"
    imperative = f"Use {chr(0x2212)}3."
    temperature_equality = f"temperature = {chr(0x2212)}3 {chr(0x00B0)}C"
    prose_equality = f"We observed temperature = {chr(0x2212)}3 {chr(0x00B0)}C."
    code_temperature_literal = f'temperature = "{chr(0x2212)}3 {chr(0x00B0)}C"'
    backtick_temperature_literal = f"temperature = `{chr(0x2212)}3 {chr(0x00B0)}C`"
    const_backtick_temperature_literal = f"const temperature = `{chr(0x2212)}3 {chr(0x00B0)}C`"
    const_temperature_assignment = f"const temperature = {chr(0x2212)}3 {chr(0x00B0)}C"
    quoted_value_with_prose_continuation = (
        f'temperature = "{chr(0x2212)}3 {chr(0x00B0)}C" was observed at baseline'
    )
    formula_equality = f"x = {chr(0x2212)}3 {chr(0x00B0)}C"
    uppercase_symbol_equality = f"Is = {chr(0x2212)}3 {chr(0x00B0)}C"

    for source in (
        compact_negative,
        spaced_negative,
        single_word_temperature,
        imperative,
        temperature_equality,
        prose_equality,
        quoted_value_with_prose_continuation,
    ):
        assert classify_row(source, "plain text").should_translate
    for formula in (
        f"max {chr(0x2212)} 3",
        f"max {chr(0x2212)} 3 {chr(0x00B0)}C",
        f"A {chr(0x2212)} 3 {chr(0x00B0)}C",
        f"max value {chr(0x220F)} {chr(0x2212)} 3",
        formula_equality,
        uppercase_symbol_equality,
    ):
        classification = classify_row(formula, "plain text")
        assert not classification.should_translate, (formula, classification)
    for code in (
        code_temperature_literal,
        backtick_temperature_literal,
        const_backtick_temperature_literal,
        const_temperature_assignment,
    ):
        code_classification = classify_row(code, "plain text")
        assert code_classification.evidence == "code", (code, code_classification)
    assert not code_classification.should_translate


def test_ascii_negative_temperature_assignment_is_not_routed_as_code():
    prose = "temperature = -3 °C"
    prose_sentence = "We observed temperature = -3 °C."
    formula = "x = -3 °C"
    code = 'temperature = "-3 °C"'

    assert classify_row(prose, "plain text").should_translate
    assert classify_row(prose_sentence, "plain text").should_translate
    assert not classify_row(formula, "plain text").should_translate
    code_classification = classify_row(code, "plain text")
    assert code_classification.evidence == "code"
    assert not code_classification.should_translate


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
    assert _retention_evidence("Llion Jones⟪SVCabcdef000001-0000⟫", "title") == "marked_name"
    # A styled heading carrying the same marker shape stays required
    # prose: heading words disqualify the name reading.
    assert not _retention_evidence("Related Work⟪SVCabcdef000002-0000⟫", "title")
    assert not _retention_evidence("Model Architecture⟪SVCabcdef000003-0000⟫", "title")
    # Evidence outranks the title label in the requirement decision
    # too: an author name mislabelled "title" is not required prose,
    # while a heading carrying the same marker shape still is.
    assert not _should_translate("Llion Jones⟪SVCabcdef000004-0000⟫", "title")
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
    assert _should_translate("Related Work⟪SVCabcdef000005-0000⟫", "title")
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
        "Ian J. Goodfellow, Jean Pouget-Abadie⟪SVCabcdef000006-0000⟫, "
        "Mehdi Mirza, Bing Xu, David Warde-Farley, "
        "Sherjil Ozair⟪SVCabcdef000007-0000⟫, Aaron Courville, "
        "Yoshua Bengio⟪SVCabcdef000008-0000⟫⟪SVCd3ffde8e66d715c1-0000⟫"
        "D⟪SVCd3ffde8e66d715c1-0001⟫⟪SVCabcdef000009-0000⟫"
        "⟪SVCd3ffde8e66d715c1-0002⟫epartement d’informatique et de "
        "recherche op⟪SVCd3ffde8e66d715c1-0003⟫⟪SVCabcdef000010-0000⟫"
        "⟪SVCd3ffde8e66d715c1-0004⟫erationnelle "
        "Universit⟪SVCd3ffde8e66d715c1-0005⟫⟪SVCabcdef000011-0000⟫"
        "⟪SVCd3ffde8e66d715c1-0006⟫e de Montr⟪SVCd3ffde8e66d715c1-0007⟫"
        "⟪SVCabcdef000012-0000⟫⟪SVCd3ffde8e66d715c1-0008⟫eal "
        "Montr⟪SVCd3ffde8e66d715c1-0009⟫⟪SVCabcdef000013-0000⟫"
        "⟪SVCd3ffde8e66d715c1-0010⟫eal, ⟪SVCd3ffde8e66d715c1-0011⟫ "
        "⟪SVCd3ffde8e66d715c1-0012⟫ ⟪SVCd3ffde8e66d715c1-0013⟫7"
        "⟪SVCd3ffde8e66d715c1-0014⟫"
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
        "The model uses `torch.matmul` to compute attention scores.",
        "Set `num_workers` to 4 before training the classifier.",
        "We compare `AdamW` with `SGD` under the same learning schedule.",
    ),
)
def test_inline_code_does_not_preserve_the_surrounding_research_paragraph(source):
    assert not is_code_fragment(source)
    assert not _preserve_source_content(source)
    assert _should_translate(source)


def test_a_paragraph_that_is_only_code_remains_protected():
    assert is_code_fragment("<code>def score(x): return x.argmax()</code>")
    assert is_code_fragment("def score(x): return x.argmax()")
    assert is_code_fragment("const temperature = -3 °C")
    assert is_code_fragment("score(x)")
    assert is_code_fragment("import numpy as np")
    assert is_code_fragment("for (let i = 0; i < n; i++) { score(x[i]); }")
    # Natural-language pseudocode control lines are instruction
    # prose, not code; they translate in their line band.
    for control in ("end if", "end for", "end while"):
        assert not is_code_fragment(control)
        assert classify_row(control, "plain text").should_translate


def test_code_listing_rows_with_engine_placeholders_are_code():
    # BabelDOC hides the styled runs of a code listing behind {vN}
    # placeholders -- identifier glue and operators -- so the rows
    # match no code shape as written. Sent as required prose, the
    # model's correct echo of the code was rejected as a language
    # mismatch through the whole repair chain and failed the paper
    # at the coverage gate (DPO appendix listing).
    for source in (
        'def dpo{v1}loss(pi{v2}logps, ref{v3}logps, yw{v4}idxs, yl{v5}idxs, beta): """',
        "pi{v1}logratios {v2}pi{v3}yw{v4}logps - pi{v5}yl{v6}logps "
        "ref{v7}logratios {v8}ref{v9}yw{v10}logps - ref{v11}yl{v12}logps",
        "losses {v1}-F.logsigmoid(beta * (pi{v2}logratios - ref{v3}logratios)) "
        "rewards {v4}beta* (pi{v5}logps - ref{v6}logps).detach()",
    ):
        assert is_code_fragment(source)
        assert _retention_evidence(source, "plain text") == "code"
        assert _preserve_source_content(source, "plain text")
    # The docstring prose inside the same listing, and formula-dense
    # prose generally, carries the sentence apparatus code never
    # has and stays required translation.
    for source in (
        "Each pair of (yw{v1}idxs{v2}i{v3}yl{v4}idxs{v5}i{v6}) represents the",
        "The loss {v1} where {v2} denotes the reference policy and {v3} the reward",
    ):
        assert not is_code_fragment(source)
        assert _should_translate(source, "plain text")


def test_listing_return_line_and_parameter_docstring_are_code():
    # The closing line and the parameter docstring of the DPO listing
    # were the two rows still sent as prose after the placeholder
    # shapes above: "return losses, rewards" came back translated,
    # and the docstring's glued identifiers were rendered in Chinese
    # (pi_yw_对数概率), corrupting the listing they document. Both
    # are retained with the listing.
    for source in (
        "return losses, rewards",
        "pi{v1}logps: policy logprobs, shape (B,) ref{v2}logps: reference "
        "model logprobs, shape (B,) yw{v3}idxs: preferred completion "
        "indices, yl{v4}idxs: dispreferred completion indices",
    ):
        assert is_code_fragment(source)
        assert _retention_evidence(source, "plain text") == "code"
        assert _preserve_source_content(source, "plain text")
    # Prose opening with "return", and a lone styled identifier entry,
    # stay required translation.
    for source in (
        "Return to the original distribution, and sample again.",
        "return the value, however",
        "the pi{v1}logps: policy logprobs for the chosen completion",
    ):
        assert not is_code_fragment(source)


def test_wrapped_author_list_fragment_is_retained():
    # A bibliography author list wrapped onto its own fallback line
    # was sent as required prose; the model echoed the names and the
    # repair chain burned requests on it (DPO, and again in SAC's
    # references). Name segments with initials and a trailing comma
    # are retained like the reference they came from; a concept list
    # without initials stays translatable.
    source = "iyarov, aaronrmm, F. Milo, Daniel, D. King, D. Shin, E. Kim, J. Wei,"
    assert _retention_evidence(source, "fallback_line") == "author_fragment"
    assert _preserve_source_content(source, "fallback_line")
    assert not _should_translate(source, "fallback_line")
    for prose in (
        "Precision, Recall, and Accuracy, F1 Score, AUROC,",
        "temperature, pressure, volume, density, viscosity,",
    ):
        assert _retention_evidence(prose, "fallback_line") != "author_fragment"
    # Surname-initial author list cut before its title, extracted as
    # a plain-text row (SAC references): retained the same way.
    surname_initial = "Schulman, J., Wolski, F., Dhariwal, P., Radford, A., and"
    assert _retention_evidence(surname_initial, "plain text") == "author_fragment"
    assert _preserve_source_content(surname_initial, "plain text")
    # A pseudocode control line extracted on its own (SAC Algorithm 1)
    # is instruction prose and translates.
    assert not is_code_fragment("for each iteration do")
    assert classify_row("for each iteration do", "fallback_line").should_translate


def test_pseudocode_block_is_retained_not_reflowed():
    # A whole algorithm body that reaches classification as one
    # glued paragraph row (the layout split could not run) would
    # reflow every line together if sent (Adam real111), so it is
    # retained and reported for review -- the same verdict the
    # final-PDF check derives -- while the caption, prose about the
    # algorithm, and the split per-line rows still translate.
    adam = (
        "Require: α: Stepsize Require: β1, β2: Exponential decay rates "
        "Require: f(θ): Stochastic objective function "
        "(Initialize moment vector) while θ not converged do "
        "(Get gradients) (Update parameters) end while return θ"
    )
    batchnorm = (
        "Input: Network N with trainable parameters Output: "
        "Batch-normalized network for inference // Training network: "
        "for each mini-batch do Add transformation end for return N"
    )
    for source in (adam, batchnorm):
        assert _retention_evidence(source) == "code"
        assert _preserve_source_content(source)
        assert not _should_translate(source)
        assert _has_retained_english_annotation([source], [source])
    for prose in (
        "Algorithm 1: Adam, our proposed algorithm for stochastic "
        "optimization. See section 2 for details.",
        "The input: a minibatch of examples. The output: class "
        "probabilities, which we return to the caller for scoring.",
        "We require that the stepsize decays while training proceeds, "
        "and return the final parameters when the loss converges.",
    ):
        assert _retention_evidence(prose) != "code"
        assert not _preserve_source_content(prose)
        assert _should_translate(prose)


def test_algorithm_lines_translate_instructions_and_annotations():
    # Once the layout model splits an algorithm box into line bands,
    # each row is judged on its own content: instruction lines and
    # parenthetical annotations are prose, expressions stay verbatim,
    # and a bare assignment has nothing to translate.
    for source in (
        "Require: α: Stepsize",
        "Require: β1, β2 ∈[0, 1): Exponential decay rates for the moment estimates",
        "Input: Network N with trainable parameters",
        "while θt not converged do",
        "for each iteration do",
        "end while",
        "m0 ←0 (Initialize 1st moment vector)",
        "gt ←∇θft(θt−1) (Get gradients w.r.t. stochastic objective at timestep t)",
        "return θt (Resulting parameters)",
    ):
        classification = classify_row(source, "plain text")
        assert not classification.preserve, source
        assert classification.should_translate, source
    for source in ("t ←t + 1", "return losses, rewards", "while x < 10:"):
        classification = classify_row(source, "plain text")
        assert classification.preserve, source
        assert not classification.should_translate, source
    # A citation parenthetical is not an annotation to isolate.
    assert classify_row("x = compute(y) (Smith et al., 2020)").evidence == "code"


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
        protected, markers = protect(source, "0123456789abcdef")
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


@pytest.mark.parametrize(
    "source",
    (
        "μi − maxj,k vijk.",
        "min{ 2 3 nbi, ˆvi(j | Ai)}",
        "x_i = 3.14 × y_i.",
        "r (cid:0)Lg[s], Ksg[a](cid:1) = Is,ag [r(s, a)] , o (Lg[s]) =",
    ),
)
def test_math_only_fragments_with_unicode_operators_are_not_reported_as_untranslated(source):
    classification = classify_row(source)
    assert classification.evidence == "no_prose"
    assert not classification.should_translate


def test_math_with_prose_connectors_remains_required_translation():
    for source in (
        "Therefore, for every i, x_i ≤ max_j y_j.",
        "The value x_i = 3.14.",
    ):
        classification = classify_row(source)
        assert classification.evidence is None
        assert classification.should_translate


def test_algorithm_comment_with_all_is_translated_not_retained_as_math():
    classification = classify_row("// all remaining agent-good pairs", "fallback_line")
    assert classification.evidence is None
    assert classification.should_translate


def test_algorithm_step_label_with_formula_is_translated():
    classification = classify_row("2 Truncation: ˆvi := vi↓nbi", "fallback_line")
    assert classification.evidence is None
    assert classification.should_translate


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


def test_numbered_pseudocode_continuation_split_by_pdf_blocks_is_retained():
    continuation = (
        "Bi))W(l))\n7:\nend for\n8:\nCompute the mini-batch loss\n"
        "9:\nUpdate parameters by backward propagation\n10: end for"
    )

    assert _retention_evidence(continuation) == "code"
    assert _preserve_source_content(continuation)
    assert not _should_translate(continuation)
    assert _unchanged_english_run([continuation], [continuation])[0] == 0
    assert _has_retained_english_annotation([continuation], [continuation])
    translated = continuation.replace("Compute the mini-batch loss", "计算小批次损失").replace(
        "Update parameters by backward propagation", "通过反向传播更新参数"
    )
    assert not _has_retained_english_annotation([continuation], [translated])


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
        assert _retention_evidence(source, "fallback_line") == "annotation"
        assert _preserve_source_content(source, "fallback_line")
        assert not _should_translate(source, "fallback_line")
        validate_paragraph(source, source, layout_label="fallback_line")


def test_prose_mentioning_latexit_still_translates():
    source = (
        "We typeset the figure equations with latexit and export each "
        "annotation as /latexit-delimited metadata for later editing."
    )
    assert not _preserve_source_content(source)
    assert _should_translate(source)
    with pytest.raises(ServiceError):
        validate_paragraph(source, source)


def test_technical_prose_with_control_words_and_math_is_not_code():
    source = (
        "for ‘temperatures’ T < 1, and demonstrate that approximate tempered "
        "posteriors outperform the Bayes posterior"
    )
    assert not is_code_fragment(source)
    assert not _preserve_source_content(source)
    assert _should_translate(source)


def test_all_caps_section_and_table_headings_are_translated():
    assert is_uppercase_heading("K.1.2. EXISTING EVIDENCE")
    assert is_uppercase_heading("LAPLACE PRIOR")
    assert not is_uppercase_heading("CIFAR-100 VI")
    assert not is_uppercase_heading("MAP")
    assert _should_translate("K.1.2. EXISTING EVIDENCE", "plain text")
    assert _should_translate("LAPLACE PRIOR", "plain text")
    assert not _should_translate("CIFAR-100 VI", "plain text")
    assert not _should_translate("MAP", "plain text")
    protected, markers = protect("HUMAN EVAL.", "0123456789abcdef")
    assert protected == "HUMAN EVAL."
    assert markers == {}
    assert protect("BLEU", "0123456789abcdef")[1]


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
    assert _preserve_source_content(column, "plain text")
    assert not _should_translate(column, "plain text")
    # Body prose citing two papers is not a bibliography column.
    prose = (
        "Deng, Bakhtin, and Szlam proposed residual energy models in 2020, "
        "while Dinh, Krueger, and Bengio introduced NICE in 2014; we build "
        "on both lines of work and compare against them in the experiments."
    )
    assert not _is_bibliographic_reference(prose)
    assert _should_translate(prose)


def test_multi_affiliation_footnote_with_markers_has_retention_evidence():
    # A first-page affiliation footnote (several institutions plus a
    # correspondence line) whose superscripts and email arrive as
    # markers is not an author line, and marker presence alone must
    # not disqualify it: on a real ICML paper the model's mostly
    # proper-noun rendering failed language validation, repair echoed,
    # and the whole task failed coverage. The same marker on prose or
    # a heading stays accountable.
    footnote = (
        "⟪SVCabcdef000014-0000⟫School of Computer Science, Carnegie Mellon University, "
        "Pittsburgh, ⟪SVC324b05be571799a2-0000⟫ ⟪SVCabcdef000015-0000⟫School of "
        "Environment and Society, Institute of Science Tokyo, Tokyo, Japan "
        "⟪SVCabcdef000016-0000⟫Japan Society for the Promo- tion of Science, Tokyo, "
        "Japan. Correspondence to: Yuxuan Li⟪SVCabcdef000017-0000⟫"
        "⟪SVC324b05be571799a2-0001⟫⟪SVCabcdef000018-0000⟫."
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
    assert (
        _retention_evidence("Therefore, H{v1}H{v2}with probability one.", "plain text")
        is None
    )
    # The coverage gate judges the flattened pdf_unicode form, where
    # the accent is a combining mark ("Z \u0308urich") and no marker
    # remains; it must reach the same retention verdict as routing,
    # as must the fallback line cut before the accented fragment.
    assert (
        _retention_evidence(
            "Shehzaad Dhuliawala Meta AI & ETH Z \u0308urich", "plain text"
        )
        == "affiliation"
    )
    assert (
        _retention_evidence(
            "Shehzaad Dhuliawala Meta AI & ETH Z", "fallback_line"
        )
        == "affiliation"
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


def test_refusal_detection_is_source_aware_and_author_lines_are_preserved():
    assert _is_refusal("我无法翻译这段内容。", "Please translate this paragraph.")
    assert not _is_refusal(
        "本文讨论模型回答‘我无法帮助’的情形。",
        "The paper quotes the reply, 'I cannot help.'",
    )
    assert is_author_line("Gábor Pituk 1 Vik Shirvaikar 1 Tom Rainforth 1")
    assert is_author_line("J. R. Smith, G. T. Jones")
    contact_line = (
        "1Department of Statistics, University of Oxford, Oxford, UK.\n"
        "Correspondence to: Gábor Pituk <pitukgabor@gmail.com>."
    )
    assert is_author_line(contact_line, allow_single=True)
    assert _retention_evidence(contact_line, "abandon")


@pytest.mark.parametrize("layout_label", ["fallback_line", "plain text"])
@pytest.mark.parametrize(
    "source",
    [
        "{v1} for every",
        "{v1}<style id='2'>,</style>{v4}. If {v5}({v6}), n",
        "where {v1}and {v2}.",
        "Therefore, <style id='1'>H</style>{v3}<style id='4'>H</style>{v6}with probability one.",
    ],
)
def test_formula_placeholders_in_prose_are_not_affiliation_markers(source, layout_label):
    row = classify_row(source, layout_label)

    assert row.evidence is None
    assert row.should_translate


@pytest.mark.parametrize("layout_label", ["fallback_line", "plain text"])
def test_author_name_with_formula_style_marker_is_still_retainable_in_fallback(layout_label):
    row = classify_row("John Smith{v1}", layout_label)

    assert row.evidence == "marked_name"
    assert not row.should_translate


@pytest.mark.parametrize(
    "source",
    [
        # One table's three column headers (DDPM gen-1030): the
        # slash joins English unit words, the placeholder inside
        # the parentheses is a formula, and the lowercase prose
        # label was already required. All three are the same kind
        # of row and must share one fate.
        "Rate (bits/dim)",
        "Distortion (RMSE {v1})",
        "Reverse process time ({v1})",
        "Accuracy (%)",
        "Time (s)",
        "Loss (nats/token)",
        "Speed (m/s)",
        "Acceleration (m/s^2)",
        "Throughput (tokens/s)",
        "Distortion (RMSE)",
        "Memory (GB)",
        "Sample rate (kHz)",
        "mean accuracy (AUC)",
        "bits/dim",
        "precision/recall",
    ],
)
def test_parenthetical_unit_labels_are_required_prose(source):
    row = classify_row(source, "fallback_line")

    assert row.evidence is None
    assert not row.preserve
    assert row.should_translate


@pytest.mark.parametrize(
    "source",
    [
        # Real name and institution rows keep their retention
        # evidence: the unit-label rule must not turn an author
        # echo into a coverage failure. A bare acronym in
        # parentheses is institution-shaped when the label is a
        # name-shaped multi-word title, metric-shaped only when
        # it is not.
        "John Smith{v1}",
        "Jane Doe {v1}",
        "Alice Liddell{v1} {v2}",
        "John Smith (MIT)",
        "John Smith (MIT){v1}",
        "Mary Ann Smith (MIT)",
        "Department of Computer Science (MIT)",
        "University of Oxford{v1}",
        "Google DeepMind{v1}",
        "Meta AI{v1}",
        # Division between variables is still math-only; only a
        # slash joining English words lost that evidence.
        "x/y",
        "p(x)/q(x)",
    ],
)
def test_name_and_formula_rows_are_not_unit_labels(source):
    row = classify_row(source, "fallback_line")

    assert row.evidence is not None
    assert not row.should_translate


def test_math_only_fallback_rows_are_preserved_but_math_prose_is_translated():
    formula = "δ ← min{g, (Aj − τ)/k, mina:ca>0 Ra/ca}"
    prose = "If J < D(Ew), no sufficiently small alternative can exist."

    formula_row = classify_row(formula, "fallback_line")
    prose_row = classify_row(prose, "fallback_line")

    assert formula_row.evidence == "no_prose"
    assert not formula_row.should_translate
    assert prose_row.evidence is None
    assert prose_row.should_translate


@pytest.mark.parametrize(
    "source",
    [
        "+ Freq-Exponential (Gu et al., 2020)",
        "+ Freq-Chi-Square (Gu et al., 2020)",
        "+ BMI-adaptive (Xu et al., 2021)",
        "+ MixCrossEntropy (Li and Lu, 2021)",
        "+ CBMI-adaptive (Zhang et al., 2022a)",
        "+ SPL (Wan et al., 2020)",
    ],
)
def test_cited_method_table_labels_are_retained_in_fallback_rows(source):
    row = classify_row(source, "fallback_line")

    assert row.evidence == "no_prose"
    assert row.preserve
    assert not row.should_translate


def test_prose_mentioning_a_cited_method_is_still_translated():
    source = "We compare + Freq-Exponential (Gu et al., 2020) with our method."
    row = classify_row(source, "fallback_line")

    assert row.evidence is None
    assert not row.preserve
    assert row.should_translate


def test_formal_proceedings_masthead_is_preserved_but_body_prose_is_translated():
    masthead = (
        "Proceedings of the61st Annual Meeting of the Association for Computational Linguistics "
        "Volume 2: Short Papers, pages 841–850 July9-14, 2023©2023 Association for Computational "
        "Linguistics"
    )
    row = classify_row(masthead, "abandon")

    assert row.evidence == "proceedings_masthead"
    assert row.preserve
    assert not row.should_translate

    prose = (
        "Proceedings of the annual meeting, which span several research areas and report "
        "findings from 2023, also illustrate how these methods generalize."
    )
    prose_row = classify_row(prose, "abandon")

    assert not _is_proceedings_masthead(prose)
    assert not prose_row.preserve


def test_abandon_figure_legend_is_not_required_prose():
    # Figure-interior legends are capitalized phrase lists, which the
    # phrase-list heuristic reads as required prose; the layout
    # engine's abandon verdict is the stronger structural evidence.
    # The row still reaches the model, but an empty or echoed result
    # retains the source instead of failing the whole paper.
    for legend in (
        "TL;DR Summarization Win Rate vs Reference",
        "DPO (Ours) Unlikelihood PPO (Our impl.)",
    ):
        row = classify_row(legend, "abandon")
        assert row.evidence == "layout_abandon"
        assert not row.should_translate
    # The same text as body prose stays required.
    assert classify_row(
        "DPO (Ours) Unlikelihood PPO (Our impl.)", "plain text"
    ).should_translate
    # A footnote URL fragment split across lines is lowercase-shaped,
    # so the lowercase-prose screen used to return no evidence before
    # the abandon verdict was reached; the model's empty result then
    # failed a whole 27-page paper at the coverage gate.
    fragment = classify_row("gingface.co/CarperAI/openai_summarize_tld", "abandon")
    assert fragment.evidence == "layout_abandon"
    assert not fragment.should_translate
    assert classify_row(
        "gingface.co/CarperAI/openai_summarize_tld", "plain text"
    ).should_translate


def test_bibliography_region_is_document_structure_not_row_shape():
    rows = [
        ("1 Introduction", "title"),
        ("We propose a method and evaluate it.", "plain text"),
        ("REFERENCES", "title"),
        ("Smith, J. A paper title. In Proceedings of ACL, 2020.", "plain text"),
        ("insic Dimensionality and Subspace Regularization", "plain text"),
        ("Figure 1: Overview of the method.", "figure_caption"),
        ("A Additional Experiments", "title"),
        ("We report further results here.", "plain text"),
        ("7 Bibliography", "plain text"),
        ("Doe, J. Another title. Journal of Examples, 2021.", "plain text"),
    ]
    assert bibliography_region(rows) == [
        False,
        False,
        False,
        True,
        True,
        False,
        False,
        False,
        False,
        True,
    ]
    # A selection starting inside the bibliography has no heading to
    # open a region; per-row evidence remains the only authority.
    assert bibliography_region(rows[3:5]) == [False, False]


def test_bibliography_region_closes_on_mislabelled_appendix_heading():
    # The layout engine does not always label an appendix heading
    # as a title. Closing only on title labels swallowed the
    # appendix into the region and the gate excused its
    # untranslated prose; heading shape closes it instead, while
    # author fragments and numbered entries never do.
    rows = [
        ("R EFERENCES", "plain text"),
        ("Smith, J. A paper title. In Proceedings of ACL, 2020.", "plain text"),
        ("J. Smith", "plain text"),
        ("1. Doe, J., et al. Another title. Journal of Examples, 2021.", "plain text"),
        ("A PPENDIX", "plain text"),
        ("We report further results here.", "plain text"),
        ("7 Bibliography", "plain text"),
        ("Roe, K. A third title. In Proceedings of EMNLP, 2022.", "plain text"),
        ("A.1. Datasets", "fallback_line"),
        ("The appendix prose continues.", "plain text"),
    ]
    assert bibliography_region(rows) == [
        False,
        True,
        True,
        True,
        False,
        False,
        False,
        True,
        False,
        False,
    ]
    # A selection starting inside the bibliography carries the
    # region state in; the same rows without it are body prose.
    fragment = [("insic Dimensionality and Subspace Regularization", "plain text")]
    assert bibliography_region(fragment, initial_inside=True) == [True]
    assert bibliography_region(fragment) == [False]


def test_bibliography_spans_from_document_lines():
    lines = [
        (1, "Attention Is All You Need", 17.0),
        (9, "We conclude the paper here.", 10.0),
        (9, "R EFERENCES", 12.0),
        (10, "Smith, J. A paper title. 2020.", 9.0),
        (10, "Limitations of the approach are discussed in the appendix.", 9.0),
        (12, "A PPENDIX", 12.0),
        (12, "We report further results.", 10.0),
    ]
    assert bibliography_spans(lines) == [(9, 12)]
    assert bibliography_spans(lines[:4]) == [(9, None)]
    assert bibliography_spans(lines[:2]) == []
    # A merged supplement carries its own References after the
    # appendix: the second bibliography is a second span, and a
    # selection starting inside it carries the region state just
    # like the first -- while appendix prose between the spans
    # carries nothing.
    supplement = lines + [
        (14, "A.1 Additional Results", 12.0),
        (15, "REFERENCES", 12.0),
        (16, "Doe, J. Another paper title. 2021.", 9.0),
    ]
    spans = bibliography_spans(supplement)
    assert spans == [(9, 12), (15, None)]
    assert bibliography_selection_state(spans, 16, 16) == (True, True)
    assert bibliography_selection_state(spans, 13, 14) == (False, False)
    assert bibliography_selection_state(spans, 10, 11) == (True, True)
    # Crossing the closing heading keeps the carry, not the
    # bibliography-only routing fact; starting on a heading page
    # needs no carry at all.
    assert bibliography_selection_state(spans, 10, 13) == (True, False)
    assert bibliography_selection_state(spans, 9, 10) == (False, False)
    assert bibliography_selection_state(spans, 15, 16) == (False, False)
    # Numbered appendix headings after the bibliography close the
    # span too -- extraction may split the bare number onto its
    # own line ("7" / "COVE - FURTHER DETAILS", both at heading
    # size on a real EMNLP paper), and a combined row must close
    # the row region the same way. A numbered reference entry
    # must not.
    numbered = [
        (10, "REFERENCES", 12.0),
        (11, "7. Smith, J., Doe, A. A paper title. 2020", 12.0),
        (13, "7", 12.0),
        (13, "COVE - FURTHER DETAILS", 12.0),
        (13, "We report further results.", 10.0),
    ]
    assert bibliography_spans(numbered) == [(10, 13)]
    rows = [
        ("REFERENCES", "title"),
        ("Smith, J. A paper title. 2020.", "plain text"),
        ("7 COVE - FURTHER DETAILS", "plain text"),
        ("We report further results.", "plain text"),
    ]
    assert bibliography_region(rows) == [False, True, False, False]
    # Heading-shaped lines below heading size never close the
    # line region: a reference-entry fragment opening with an
    # author initial ("P. Benchmarking deep reinforcement
    # learning...", entry size on a real paper) and an appendix
    # table value split from its cited-method cell ("37.52" /
    # "StyleGAN [28]") both closed it early, stripping later
    # reference lines of provenance. The real appendix heading
    # at heading size still closes it, and spans agree.
    guarded = [
        (9, "References", 12.0),
        (9, "P. Benchmarking deep reinforcement learning for", 9.9),
        (9, "continuous control. arXiv preprint, 2016.", 9.9),
        (13, "37.52", 10.0),
        (13, "StyleGAN [28]", 10.0),
        (13, "A", 12.0),
        (13, "Extended derivations", 12.0),
        (13, "We report further results.", 10.0),
    ]
    assert bibliography_line_regions(guarded) == [
        False,
        True,
        True,
        True,
        True,
        False,
        False,
        False,
    ]
    assert bibliography_spans(guarded) == [(9, 13)]
    # A peer section heading at the References heading's own
    # size closes the region whatever its words: "Extra
    # information" opening a supplement before the lettered
    # appendix (same 12pt as References on a real NeurIPS
    # paper) matched no word-shape rule, so the supplement's
    # first paragraph stayed inside and provenance retained it
    # untranslated. Entry lines below heading size and a
    # numbered entry set large do not close it.
    peer = [
        (9, "References", 12.0),
        (9, "Smith, J. A paper title. 2020.", 9.9),
        (13, "Extra information", 12.0),
        (13, "FID scores are included in Table 3.", 10.0),
    ]
    assert bibliography_line_regions(peer) == [False, True, False, False]
    assert bibliography_spans(peer) == [(9, 13)]


def test_bibliography_provenance_proves_row_across_protected_spans():
    # Protection hides venue and year behind markers before
    # routing, so a merged reference row's key has gaps where
    # the region text has words and the whole-row span proof
    # never matches -- nearly every reference row of a
    # two-column CVPR paper reached the model and rendered
    # half-translated. A marker-free segment long enough to be
    # unique still proves the row; the same segment quoted in
    # the body vetoes it.
    region = (
        "khexiangyuzhangsrenandjsundeepresiduallearningforimage"
        "recognitionincvpr2016"
    )
    row = (
        "K. He, Xiangyu Zhang, S. Ren, and J. Sun. Deep residual "
        "learning for image recognition. In⟪SVC0123456789abcdef-0000⟫, "
        "⟪SVC0123456789abcdef-0001⟫."
    )
    provenance = BibliographyProvenance(frozenset(), region, ("body text",))
    assert provenance.proves_reference_row(row)
    quoting_body = BibliographyProvenance(
        frozenset(),
        region,
        (
            "quotedkhexiangyuzhangsrenandjsundeepresiduallearning"
            "forimagerecognitioninbody",
        ),
    )
    assert not quoting_body.proves_reference_row(row)


def test_bibliography_provenance_proves_cross_page_merged_entries():
    # DDPM gen-0745: BabelDOC merged the last entry of page 9
    # with the first of page 10 into one cross_page row. The row
    # carries no page furniture, but the region text splices the
    # page number between the entries, so the joined key was no
    # contiguous span, both entries reached the model, and a
    # glued space inside an arXiv identifier failed the whole
    # paper. The seam proof covers the whole key in order,
    # skipping only the furniture.
    first = (
        "[7] Rewon Child, Scott Gray, Alec Radford, and Ilya "
        "Sutskever. Generating long sequences with sparse "
        "transformers. arXiv preprint arXiv:1904.10509, 2019."
    )
    second = (
        "[8] Yuntian Deng, Anton Bakhtin, Myle Ott, Arthur "
        "Szlam, and Marc'Aurelio Ranzato. Residual energy-based "
        "models for text generation. arXiv preprint "
        "arXiv:2004.11714, 2020."
    )
    region = (
        bibliography_row_key(first) + "9" + bibliography_row_key(second)
    )
    provenance = BibliographyProvenance(frozenset(), region, ("bodytext",))
    assert provenance.proves_reference_row(first + " " + second)
    # A single entry split across the boundary, short tail on
    # the next page, proves the same way.
    split_region = (
        bibliography_row_key(
            "[28] Tero Karras, Samuli Laine, and Timo Aila. "
            "A style-based generator architecture for generative "
            "adversarial networks. In Proceedings of the IEEE "
            "Conference on Computer Vision and Pattern "
            "Recognition, pages"
        )
        + "10"
        + bibliography_row_key("4401-4410, 2019.")
    )
    split = BibliographyProvenance(frozenset(), split_region, ("bodytext",))
    assert split.proves_reference_row(
        "[28] Tero Karras, Samuli Laine, and Timo Aila. "
        "A style-based generator architecture for generative "
        "adversarial networks. In Proceedings of the IEEE "
        "Conference on Computer Vision and Pattern Recognition, "
        "pages 4401-4410, 2019."
    )
    # A running head spliced at the seam is furniture too.
    headed = BibliographyProvenance(
        frozenset(),
        bibliography_row_key(first)
        + bibliography_row_key("Denoising Diffusion Probabilistic Models 9")
        + bibliography_row_key(second),
        ("bodytext",),
    )
    assert headed.proves_reference_row(first + " " + second)


def test_bibliography_seam_proof_rejects_prose_and_partial_coverage():
    # The seam tolerance must not weaken the proof: full
    # coverage in order is still required, so body prose
    # impersonating a reference, an entry joined to prose, a
    # partial entry continued as prose, and two entries
    # stitched across a whole skipped entry all fail open to
    # translation. A body page quoting either half vetoes.
    first = (
        "[7] Rewon Child, Scott Gray, Alec Radford, and Ilya "
        "Sutskever. Generating long sequences with sparse "
        "transformers. arXiv preprint arXiv:1904.10509, 2019."
    )
    second = (
        "[8] Yuntian Deng, Anton Bakhtin, Myle Ott, Arthur "
        "Szlam, and Marc'Aurelio Ranzato. Residual energy-based "
        "models for text generation. arXiv preprint "
        "arXiv:2004.11714, 2020."
    )
    third = (
        "[9] Laurent Dinh, David Krueger, and Yoshua Bengio. "
        "NICE: Non-linear independent components estimation. "
        "arXiv preprint arXiv:1410.8516, 2014."
    )
    prose = (
        "We show that the proposed method improves sample "
        "quality substantially over prior approaches on every "
        "benchmark considered in this study."
    )
    region = (
        bibliography_row_key(first)
        + "9"
        + bibliography_row_key(second)
        + bibliography_row_key(third)
    )
    provenance = BibliographyProvenance(frozenset(), region, ("bodytext",))
    assert not provenance.proves_reference_row(prose)
    assert not provenance.proves_reference_row(first + " " + prose)
    assert not provenance.proves_reference_row(first[:80] + " " + prose)
    assert not provenance.proves_reference_row(first + " " + third)
    # Marker-hidden spans do not rescue a prose continuation:
    # every long visible segment must prove.
    assert not provenance.proves_reference_row(
        first + " ⟪SVC0123456789abcdef-0000⟫ " + prose
    )
    quoting = BibliographyProvenance(
        frozenset(), region, (bibliography_row_key(first),)
    )
    assert not quoting.proves_reference_row(first + " " + second)


def test_bibliography_body_proof_tolerates_page_seam():
    # Mirror image: a body paragraph merged across a page
    # boundary is a span of no single outside page; the seam
    # form over the joined pages still proves it body content
    # for batch voting.
    head = "The proposed estimator remains consistent under the"
    tail = "regularity conditions stated in the appendix proof."
    provenance = BibliographyProvenance(
        frozenset(),
        bibliography_row_key("[1] Smith, J. A paper title. 2020."),
        (
            bibliography_row_key(head) + "8",
            bibliography_row_key(tail),
        ),
    )
    assert provenance.proves_body_row(bibliography_row_key(head + " " + tail))
    assert not provenance.proves_body_row(
        bibliography_row_key("[1] Smith, J. A paper title. 2020.")
    )


def test_legal_notice_row_has_retention_evidence():
    row = (
        "Proceedings of the 42nd International Conference on Machine Learning, "
        "PMLR 267, 2025. Copyright 2025 by the author(s). License: CC BY 4.0."
    )
    assert _retention_evidence(row, "abandon") == "legal"
    assert not _should_translate(row, "abandon")


def test_title_repeated_as_running_head_is_not_preserved_by_text_alone():
    title = "Evaluating new methods on historical data"
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 120), title)
        for _ in range(2):
            document.new_page().insert_text((72, 28), title)
        labels = _document_labels(document)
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
        labels = _document_labels(document)
    assert header.lower() in labels
    assert preserve_document_label(header, "plain text", labels)


def test_author_row_mislabeled_as_title_is_still_preserved():
    author = "Feng Liu"
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 120), f"{author}\nThe University of Melbourne")
        labels = _document_labels(document)

    assert author.lower() in labels
    assert preserve_document_label(f"<style id='1'>{author}</style>{{v1}}", "title", labels)


def test_formal_bibliography_entries_stay_verifiable_but_body_citations_translate():
    reference = (
        "Fragoso, T. M., Bertoli, W., and Louzada, F. "
        "Bayesian model averaging: A systematic review "
        "and conceptual classification. International Statistical Review, 86(1): 1–28, 2018."
    )
    reference_with_doi = (
        "Rainforth, T., Foster, A., Ivanova, D. R., and Smith, F. B. "
        "Modern Bayesian Experimental Design. Statistical Science, 39(1):100–114, 2024. "
        "doi: 10.1214/23-STS915."
    )
    reference_column_fragment = (
        "Blundell, C., Cornebise, J., Kavukcuoglu, K., and Wierstra, D. "
        "Weight uncertainty in neural network. In Proceedings of the 32nd International "
        "Conference on Machine Learning"
    )
    reference_column_continuation = (
        "Learning, volume 37 of Proceedings of Machine Learning Research, pp. 1613–1622, "
        "Lille, France, 07–09 Jul 2015. PMLR. Chen, P.-H., Wei, W., Hsieh, C.-J., and Dai, B. "
        "Overcoming catastrophic forgetting by Bayesian generative regularization."
    )
    reference_compound_surname = (
        "Bickford Smith, F., Kirsch, A., Farquhar, S., Gal, Y., Foster, A., and Rainforth, T. "
        "Prediction-oriented Bayesian active learning. In Proceedings of The 26th International "
        "Conference on Artificial Intelligence and Statistics, volume 206 of Proceedings of "
        "Machine Learning Research, pp. 7331–7348. PMLR, 25–27 Apr 2023."
    )
    body = "Fragoso et al. (2018) discuss Bayesian model averaging in our analysis."
    # Author-list + year shape (ACL/NAACL/NeurIPS bibliographies): no
    # surname-initial pattern, hyphen-split surnames, venue acronyms,
    # and technical reports must still be recognized, or every entry
    # reaches the model, stays English, and fails the Han gate, repair,
    # and sentence decomposition in turn.
    author_list = (
        "Yukun Zhu, Ryan Kiros, Rich Zemel, Ruslan Salakhut- dinov, Raquel Urtasun, "
        "Antonio Torralba, and Sanja Fidler. 2015. Aligning books and movies: Towards "
        "story-like visual explanations by watching movies and reading books. In "
        "Proceedings of the IEEE international conference on computer vision, pages 19–27."
    )
    author_list_venue_acronym = (
        "Minjoon Seo, Aniruddha Kembhavi, Ali Farhadi, and Hannaneh Hajishirzi. 2017. "
        "Bidirectional attention flow for machine comprehension. In ICLR."
    )
    author_list_technical_report = (
        "Alec Radford, Karthik Narasimhan, Tim Salimans, and Ilya Sutskever. 2018. "
        "Improving language understanding with unsupervised learning. "
        "Technical report, OpenAI."
    )
    author_list_body = (
        "Jacob Devlin, Ming-Wei Chang, Kenton Lee, and Kristina Toutanova. 2019. "
        "introduced BERT in this paper and we build on their findings throughout "
        "the following sections of our analysis."
    )

    assert _is_bibliographic_reference(author_list)
    assert _preserve_source_content(author_list)
    assert not _should_translate(author_list)
    # Author-title-venue-year shape (ICLR bibliography): the year
    # closes the entry, and venue/year may hide behind protection
    # markers. Unrecognized, these entries reached the model while
    # their neighbours were retained, then failed the final
    # unchanged-English check on the kept author names.
    author_title_venue = (
        "Qiang Wang, Bei Li, Tong Xiao, Jingbo Zhu, Changliang Li, Derek F. "
        "Wong, and Lidia S. Chao. Learning deep transformer models for "
        "machine translation. In ACL, 2019."
    )
    author_title_arxiv = (
        "Huiyu Wang, Yukun Zhu, Bradley Green, Hartwig Adam, Alan Yuille, "
        "and Liang-Chieh Chen. Axial-deeplab: Stand-alone axial-attention "
        "for panoptic segmentation. arXiv preprint arXiv:2003.07853, 2020b."
    )
    author_title_marker_venue = (
        "Xiaolong Wang, Ross Girshick, Abhinav Gupta, and Kaiming He. "
        "Non-local neural networks. In , ."
    )
    # The same entry cut mid-surname with the venue and year visible
    # (the pdf_unicode serialization) must agree with the
    # marker-hidden form above: retained, not sent to the model.
    # In the ViT full-paper run only this entry on the bibliography
    # page was translated, over its retained neighbours. A longer
    # lowercase opener is prose, not surname debris, and translates.
    author_title_leading_debris = "ta, and Kaiming He. Non-local neural networks. In CVPR, 2018."
    leading_debris_body = "accuracy, and Kaiming He. Non-local neural networks. In CVPR, 2018."
    assert _is_bibliographic_reference(author_title_leading_debris, "plain text")
    assert _preserve_source_content(author_title_leading_debris, "plain text")
    assert not _should_translate(author_title_leading_debris, "plain text")
    assert not _is_bibliographic_reference(leading_debris_body, "plain text")
    assert _should_translate(leading_debris_body, "plain text")
    assert _is_bibliographic_reference(author_title_venue)
    assert _preserve_source_content(author_title_venue)
    assert not _should_translate(author_title_venue)
    # Question-mark title plus a full-version tail, and the same
    # entry with extraction-glued author conjunction and names (the
    # flattened pdf_unicode spacing): both representations must be
    # retained, or the model echoes the entry and the language gate
    # fails the whole document (LoRA full-paper run, page 13).
    author_title_question_full_version = (
        "Zeyuan Allen-Zhu and Yuanzhi Li. What Can ResNet Learn "
        "Efficiently, Going Beyond Kernels? In NeurIPS, 2019. "
        "Full version available at http://arxiv.org/abs/1905.10337."
    )
    author_title_question_glued = (
        "ZeyuanAllen-ZhuandYuanzhiLi. WhatCanResNetLearnEfficiently, "
        "GoingBeyondKernels? InNeurIPS, 2019. "
        "Fullversionavailableat http://arxiv.org/abs/1905.10337."
    )
    # Glued conjunction before the last author ("andNandodeFreitas")
    # in an otherwise ordinary title-year entry.
    author_title_year_glued_conjunction = (
        "MishaDenil, BabakShakibi, Laurent Dinh, Marc’Aurelio Ranzato, "
        "andNandodeFreitas. Predicting parameters in deep learning, 2014."
    )
    for entry in (
        author_title_question_full_version,
        author_title_question_glued,
        author_title_year_glued_conjunction,
    ):
        assert _is_bibliographic_reference(entry, "plain text")
        assert _preserve_source_content(entry, "plain text")
        assert not _should_translate(entry, "plain text")
    # A question title and full-version mention in body prose after
    # an author mention still translate: the author segment is not
    # exclusively name-shaped.
    question_body = (
        "We thank Smith and Lee. What can models learn? In this "
        "paper, 2024. Full version available at our website."
    )
    assert not _is_bibliographic_reference(question_body, "plain text")
    assert _should_translate(question_body, "plain text")
    # Continuation fragments whose tail is an arXiv identifier, a
    # URL, or page numbers: the entry was split before its author
    # segment, so only the publication tail remains. Unrecognized,
    # the model echoes the fragment and the language gate fails the
    # whole document (LoRA full-paper run, page 13 paragraph 3).
    continuation_fragments = [
        "insic Dimensionality Explains the Effectiveness of Language "
        "Model Fine-Tuning. arXiv:2012.13255 [cs], December 2020. "
        "URL http://arxiv.org/abs/2012.13255.",
        "ms deep learning. arXiv preprint arXiv:2001.04413, 2020a.",
        "mohammadi, and San- jeev Khudanpur. Semi-orthogonal low-rank "
        "matrix factorization for deep neural networks. In "
        "Interspeech, pp.3743–3747,2018.",
        "ks. In 2016 IEEE International Conference on Acoustics, "
        "Speech and Signal Processing (ICASSP), pp. 5005–5009.IEEE,2016.",
    ]
    for fragment in continuation_fragments:
        assert _is_bibliographic_reference(fragment, "plain text")
        assert _preserve_source_content(fragment, "plain text")
    # Journal-on venue with volume(issue):pages tail, and a backtick
    # accent fragment inside a surname.
    journal_on_entry = (
        "Jian-Feng Cai, Emmanuel J Cand`es, and Zuowei Shen. A "
        "singular value thresholding algorithm for matrix completion. "
        "SIAM Journal on optimization, 20(4):1956–1982, 2010."
    )
    assert _is_bibliographic_reference(journal_on_entry, "plain text")
    assert _preserve_source_content(journal_on_entry, "plain text")
    # A lowercase body continuation that merely cites an arXiv
    # identifier still translates.
    citing_body = (
        "results improve over the baseline. arXiv:2012.13255 is "
        "cited for the dataset split we follow in our experiments here."
    )
    assert not _is_bibliographic_reference(citing_body, "plain text")
    assert _should_translate(citing_body, "plain text")
    assert _is_bibliographic_reference(author_title_arxiv)
    assert _is_bibliographic_reference(author_title_marker_venue)
    # Body prose after an author mention is not a reference entry.
    author_mention_body = (
        "John Smith, Jane Doe, and Richard Roe. We study translation "
        "quality in depth. In this paper we show improvements across "
        "every benchmark we evaluate."
    )
    assert not _is_bibliographic_reference(author_mention_body)
    assert _should_translate(author_mention_body)
    assert _is_bibliographic_reference(author_list_venue_acronym)
    assert _is_bibliographic_reference(author_list_technical_report)
    assert not _is_bibliographic_reference(author_list_body)
    # Inverted bibliography names ("Surname, Given, Surname, Given")
    # split into single-token pairs; unrecognized, their titles were
    # translated while neighbouring entries stayed English. The
    # marker-split surname ("Schl⟪SVC…⟫uter") and the marker-hidden
    # volume(issue):pages shell are the same entry shapes.
    inverted = (
        "Srivastava, Nitish, Hinton, Geoffrey, Krizhevsky, Alex, "
        "Sutskever, Ilya, and Salakhutdinov, Ruslan. Dropout: A simple "
        "way to prevent neural networks from overfitting. J. Mach. "
        "Learn. Res., ( ): – , January ."
    )
    inverted_marker_surname = (
        "Wiesler, Simon, Richard, Alexander, Schl⟪SVCabcdef000019-0000⟫uter, "
        "Ralf, and Ney, Hermann. Mean-normalized stochastic gradient "
        "for large-scale deep learning. In International Conference on "
        "Acoustics, Speech, and Signal Processing, pp. – , Florence, "
        "Italy, May ."
    )
    inverted_title_stump = (
        "Duchi, John, Hazan, Elad, and Singer, Yoram. Adaptive "
        "subgradient methods for online learning and stochastic"
    )
    assert _is_bibliographic_reference(inverted)
    assert _is_bibliographic_reference(inverted_marker_surname)
    assert _is_bibliographic_reference(inverted_title_stump)
    # An issue range ("13(5-6):69-117") is the same volume(issue):
    # pages apparatus in both serializations: marker-hidden it
    # leaves the "( - ): –" skeleton, in pdf_unicode the numbers
    # stay. Either form unrecognized sends the entry to the model,
    # which translates the title while neighbours stay English
    # (BatchNorm full-paper run).
    issue_range = (
        "Hyvärinen, A. and Oja, E. Independent component analysis: "
        "Algorithms and applications. Neural Netw., 13(5-6):69–117, "
        "May 2000."
    )
    issue_range_skeleton = (
        "Hyvarinen, A. and Oja, E. Independent component analysis: "
        "Algorithms and applications. Neural Netw., ( - ): – , May ."
    )
    assert _is_bibliographic_reference(issue_range, "plain text")
    assert _preserve_source_content(issue_range, "plain text")
    assert _is_bibliographic_reference(issue_range_skeleton, "plain text")
    assert _preserve_source_content(issue_range_skeleton, "plain text")
    # A bare ratio after a heading-shaped segment is body prose,
    # not volume:pages apparatus.
    ratio_body = (
        "Practical Benefits and Limitations. The most significant "
        "benefit comes from the reduction in memory and storage "
        "usage. For a large Transformer trained with Adam, we "
        "reduce that usage by up to 12:30 in practice."
    )
    assert not _is_bibliographic_reference(ratio_body, "plain text")
    assert _should_translate(ratio_body, "plain text")
    # The same entry split before its author segment leaves only
    # the hidden volume:pages skeleton as a continuation fragment;
    # body prose carrying the skeleton shape still translates.
    volume_pages_fragment = "optimization. J. Mach. Learn. Res., : – ,July . - ."
    assert _is_bibliographic_reference(volume_pages_fragment, "plain text")
    assert _preserve_source_content(volume_pages_fragment, "plain text")
    skeleton_body = (
        "We sweep the ratio, : – , and report the best setting for "
        "each model in the table that follows here."
    )
    assert not _is_bibliographic_reference(skeleton_body, "plain text")
    assert _should_translate(skeleton_body, "plain text")
    # An odd single-word concept list is not an inverted author
    # list, and a complete body sentence after paired names (no
    # publication apparatus, proper ending) stays translatable.
    concept_list_body = (
        "Precision, Recall, and Accuracy. We report all three metrics "
        "for every model in the comparison that follows here."
    )
    paired_names_body = (
        "Smith, John, Doe, Jane. Translation quality improves across "
        "every benchmark we evaluate in this study."
    )
    assert not _is_bibliographic_reference(concept_list_body)
    assert _should_translate(concept_list_body)
    assert not _is_bibliographic_reference(paired_names_body)
    assert _should_translate(paired_names_body)
    assert _is_bibliographic_reference(reference)
    assert _is_bibliographic_reference(reference_with_doi)
    assert _is_bibliographic_reference(reference_column_fragment)
    assert _is_bibliographic_reference(reference_column_continuation)
    assert _is_bibliographic_reference(reference_compound_surname)
    assert _preserve_source_content(reference_column_continuation)
    assert not _should_translate(reference_column_continuation)
    assert _preserve_source_content(reference)
    assert not _is_bibliographic_reference(body)
    assert _should_translate(body)


def test_author_shaped_fragments_require_structural_provenance():
    # Without document-level bibliography provenance, author-shaped rows
    # are ambiguous with title-cased concept lists and must be translated.
    # Exact whole-line bibliography evidence is handled by the adapter.
    fragments = [
        "Jacob Devlin, Ming-Wei Chang, Kenton Lee, and K",
        "eet Singh, Julian Michael, Felix Hill, Ome",
        "Elad Ben Zaken, Shauli Ravfogel, and Yoav Goldbe",
        "asimhan, Tim Salimans, and Ilya Sutskeve",
    ]
    for fragment in fragments:
        assert not _is_bibliographic_reference(fragment, "plain text")
        assert not _preserve_source_content(fragment, "plain text")
        assert _should_translate(fragment, "plain text")
    # A comma list of single-word concepts is not an author list, a
    # lowercase prose word after the names makes the row body text,
    # and a title-labelled heading still translates.
    assert not _is_bibliographic_reference("Precision, Recall, and Accuracy", "plain text")
    body = "Jacob Devlin, Ming-Wei Chang, and Kenton Lee introduced BERT in this work"
    assert not _is_bibliographic_reference(body, "plain text")
    assert _should_translate(body, "plain text")
    heading = "Input Embeddings, Output Embeddings, and Attention Layers"
    assert not _is_bibliographic_reference(heading, "title")
    assert _should_translate(heading, "title")

    # Authors. Title, YEAR. entries (plain natbib) match neither the
    # author-year nor the author-title-venue shape. Unrecognized,
    # the model translates the title and may complete the entry from
    # memory with an identifier the source never contained.
    title_year = (
        "Levy, and Samuel R. Bowman. Superglue: A stickier benchmark for "
        "general-purpose language understanding systems, 2019."
    )
    title_year_marker_hidden = (
        "Levy, and Samuel R. Bowman. Superglue: A stickier benchmark for "
        "general-purpose language understanding systems, ."
    )
    short_title_year = (
        "Jimmy Lei Ba, Jamie Ryan Kiros, and Geoffrey E. Hinton. Layer normalization, 2016."
    )
    for entry in (title_year, title_year_marker_hidden, short_title_year):
        assert _is_bibliographic_reference(entry, "plain text")
        assert _preserve_source_content(entry, "plain text")
        assert not _should_translate(entry, "plain text")
    # Body prose after an author mention stays translatable even
    # when it ends in a comma-year.
    mention = "John Smith, Jane Doe, and Richard Roe. We study translation quality in depth, 2019."
    assert not _is_bibliographic_reference(mention, "plain text")
    assert _should_translate(mention, "plain text")

    # Authors. Title. <publication tail> entries continue past the
    # venue with pages, a DOI, a URL, or an arXiv identifier, so the
    # venue-anchored shape misses them; the model then translates
    # the title and can write a protected identifier literally
    # beside its marker, failing the identifier gate.
    publication_tails = [
        "Greg Yang and Edward J. Hu. Feature Learning in Infinite-Width "
        "Neural Networks. arXiv:2011.14522 [cond-mat] May 2021. "
        "URL http://arxiv.org/abs/2011.14522. arXiv: 2011.14522.",
        "Ashish Vaswani, Noam Shazeer, Niki Parmar, Jakob Uszkoreit, "
        "Llion Jones, Aidan N Gomez, Łukasz Kaiser, and Illia "
        "Polosukhin. Attention is all you need. In Proceedings of the "
        "31st International Conference on Neural Information "
        "Processing Systems, pp. 6000-6010, 2017.",
        "Victor Zhong, Caiming Xiong, and Richard Socher. Seq2sql: "
        "Generating structured queries from natural language using "
        "reinforcement learning. CoRR, abs/1709.00103, 2017.",
    ]
    for entry in publication_tails:
        assert _is_bibliographic_reference(entry, "plain text")
        assert _preserve_source_content(entry, "plain text")
        assert not _should_translate(entry, "plain text")
    # Body prose after an author mention has no publication
    # apparatus in its tail and stays translatable.
    # A long collaboration's author segment exceeds the old length
    # cap (22 authors, 331 characters) while remaining exclusively
    # name-shaped; the entry must still be retained whole instead
    # of partially translated.
    long_authors = (
        "Thomas Wolf, Lysandre Debut, Victor Sanh, Julien Chaumond, "
        "Clement Delangue, Anthony Moi, Pierric Cistac, Tim Rault, "
        "Remi Louf, Morgan Funtowicz, Joe Davison, Sam Shleifer, "
        "Patrick von Platen, Clara Ma, Yacine Jernite, Julien Plu, "
        "Canwen Xu, Teven Le Scao, Sylvain Gugger, Mariama Drame, "
        "Quentin Lhoest, and Alexander M. Rush. Transformers: "
        "State-of-the-art natural language processing. In Proceedings "
        "of the 2020 Conference on Empirical Methods in Natural "
        "Language Processing: System Demonstrations, pp. 38-45, "
        "Online, October 2020. Association for Computational "
        "Linguistics. URL https://www.aclweb.org/anthology/"
        "2020.emnlp-demos.6."
    )
    assert _is_bibliographic_reference(long_authors, "plain text")
    assert _preserve_source_content(long_authors, "plain text")
    assert not _should_translate(long_authors, "plain text")
    for body_tail in (
        "John Smith, Jane Doe, and Richard Roe. Translation quality "
        "improves steadily. In this paper we evaluate every benchmark.",
        "John Smith, Jane Doe, and Richard Roe. Translation quality "
        "improves steadily. In Section 3 we describe the procedure.",
    ):
        assert not _is_bibliographic_reference(body_tail, "plain text")
        assert _should_translate(body_tail, "plain text")


def test_reference_continuation_fragments_are_retained():
    # Extraction splits bibliography entries across rows, leaving a
    # continuation row that begins mid-surname or mid-title and ends
    # in publication apparatus, with no author segment for the
    # whole-entry shapes to recognize. Sent to the model, the
    # fragment invites completion from memory (an arXiv identifier
    # the source never contained), the identifier gate rejects it,
    # and repair and sentence decomposition fail the same way.
    continuations = [
        "achini. The webnlg challenge: Generating text from rdf data. "
        "In Proceedings of International Conference on Natural "
        "Language Generation , pp. – , .",
        "obust deep learning. arXiv preprint , b.",
        "cond-mat May . : .",
        "aining of Deep Bidirectional Transformers for Language Understanding. cs May b. : .",
        "eit, Llion Jones, Aidan N Gomez, and Illia Polosukhin. "
        "Attention is all you need. In Proceedings of the st "
        "International Conference on Neural Information Processing "
        "Systems , pp. – , .",
        "mohammadi, and Sanjeev Khudanpur. Semi-orthogonal low-rank "
        "matrix factorization for deep neural networks. "
        "In Interspeech , – , .",
        # Author segment present, but the journal volume/pages shell
        # matches no whole-entry tail shape.
        "Jian-Feng Cai, Emmanuel J Candes, and Zuowei Shen. "
        "A singular value thresholding algorithm for matrix "
        "completion. Journal on optimization , ( ): – , .",
    ]
    for fragment in continuations:
        assert _is_bibliographic_reference(fragment, "plain text")
        assert _preserve_source_content(fragment, "plain text")
        assert not _should_translate(fragment, "plain text")
    # Body prose that cites a proceedings volume opens like prose
    # and stays translatable, as do headings and captions carrying
    # the same apparatus.
    body_rows = [
        "We evaluate on the benchmark described in Proceedings of "
        "the workshop, pp. 10–20, and report accuracy.",
        "accuracy improves over the baseline. In Proceedings of the "
        "workshop, pp. – , we describe the method in detail.",
        "The method was published in Proceedings of the conference, "
        "pp. – , and improves accuracy on every dataset we tried.",
    ]
    for body in body_rows:
        assert not _is_bibliographic_reference(body, "plain text")
        assert _should_translate(body, "plain text")
    heading = "deep learning. arXiv preprint , a."
    assert not _is_bibliographic_reference(heading, "title")
    assert not _is_bibliographic_reference(heading, "figure_caption")


def test_reference_title_fragments_are_retained():
    # A bibliography row cut inside the title carries no publication
    # apparatus: only an author segment and a title stump, or a
    # title stump ending in the hidden-year shell. The model echoes
    # the stump as names and one stump fails whole-document coverage.
    fragments = [
        "Zeyuan Allen-Zhu and Yuanzhi Li. Backwa",
        "Adina Williams, Nikita Nangia, and Samuel Bowman. A b",
        "William B. Dolan and Ch",
        "t and Jason Weston. A unified a",
        "-efficient fine-tuning for transformer-based masked language-models, .",
        "aining of deep bidirectional transformers for language understanding, a.",
        "- standing by Generative Pre-Training. pp. , a.",
    ]
    for fragment in fragments:
        assert _is_bibliographic_reference(fragment, "plain text")
        assert _preserve_source_content(fragment, "plain text")
        assert not _should_translate(fragment, "plain text")
    # Body sentences after a name, and lowercase body continuations,
    # stay translatable.
    body_rows = [
        "John Smith. Translation quality improves steadily on every benchmark.",
        "where represents the columns of corresponding to the top- singular vectors.",
        "attention to the effect of",
        "We make an important observation from Figure .",
    ]
    for body in body_rows:
        assert not _is_bibliographic_reference(body, "plain text")
        assert _should_translate(body, "plain text")


def test_formula_placeholders_do_not_create_a_hidden_year_reference():
    source = "lower-semicontinuous, and {v1}-convex on {v2},{v3}."
    rendered = "lower-semicontinuous, and \u03bc-convex on X, \u03bc \u2265 0."
    engine_row = classify_row(source, "plain text")
    rendered_row = classify_row(rendered, "plain text")

    assert not _is_bibliographic_reference(source, "plain text")
    assert engine_row.should_translate
    assert rendered_row.should_translate
    assert not engine_row.preserve and not rendered_row.preserve

    # A lone terminal placeholder can still represent a hidden reference
    # year; placeholders inside the sentence invalidate that weak cue.
    hidden_year = "-efficient fine-tuning for transformer-based masked language-models, {v1}."
    assert _is_bibliographic_reference(hidden_year, "plain text")


@pytest.mark.parametrize(
    "source",
    [
        "at",
        "below",
        "corresponding",
        "corresponding2D",
        "corresponding 2D",
        "Existing",
        "from",
        "From",
        "new",
        "New",
        "Samples",
        "versus",
    ],
)
def test_confirmed_short_prose_fragments_are_required(source):
    assert classify_row(source, "plain text").should_translate


def test_split_residual_fragment_is_not_classified_as_nonprose():
    classification = classify_row("a t", "plain text")

    assert not classification.preserve
    assert classification.should_translate


def test_repeated_affiliation_with_detached_final_superscript():
    assert classify_row("Dingyang Chen1 Qi Zhang 1", "title").evidence == "marked_name"
    assert classify_row("Dingyang Chen1 Qi Zhang 39", "title").should_translate
    assert classify_row("7 Related Work 39", "title").should_translate


def test_figure_architecture_tuple_does_not_hide_legend_prose():
    assert classify_row("[SEGNN,SEGNN]", "fallback_line").preserve
    assert classify_row("(b) Ogbn-arxiv & GAT", "fallback_line").preserve
    assert classify_row("(c) Ogbn-products & SAGE", "fallback_line").preserve
    assert classify_row("(c) Ogbn-products & SAGE results", "fallback_line").should_translate
    assert classify_row("[SEGNN,SEGNN] with transfer learning", "fallback_line").should_translate


def test_numbered_heading_with_superscript_is_not_an_author():
    row = classify_row("B.2. <style id='1'>S</style>{v3}-Symmetric MGs", "title")
    assert row.evidence is None
    assert row.should_translate


def test_bibliography_column_with_abbreviated_venues():
    column = " ".join(
        f"[{n}] Jane Doe, Alan Smith, and John Lee. Scene parsing. In {venue}, 2020."
        for n, venue in enumerate(["CVPR", "MMSP", "ECCV", "ICCV"], start=1)
    )
    assert _is_bibliographic_reference(column)
    assert not _is_bibliographic_reference(
        "In CVPR, 2020, the authors introduced a new method for scene parsing."
    )


def test_prompt_json_schema_example_is_retained_but_json_prose_translates():
    example = '{"Search Query": ["xxx"], "Intent Inference": "xxx", "User Tag": "xxxx"}'
    row = classify_row(example, "fallback_line")
    assert row.preserve
    assert row.evidence == "no_prose"
    prose = (
        '{"Search Query": ["find a cat"], "Intent Inference": '
        '"user seeks animals", "User Tag": "pet"}'
    )
    assert classify_row(prose, "fallback_line").should_translate


def test_split_dataset_model_legend_tail_is_retained():
    assert classify_row("ogbn-arxiv &", "fallback_line").preserve
    assert classify_row("(b) Ogbn-arxiv &", "fallback_line").preserve
    assert classify_row(
        "ogbn-arxiv & because the dataset is large", "fallback_line"
    ).should_translate


@pytest.mark.parametrize(
    "source",
    [
        "amazon-ratings",
        "roman-empire",
        "minesweeper",
        "tolokers",
        "questions",
        "flickr",
        "yelp",
    ],
)
def test_benchmark_name_stays_an_identifier(source):
    row = classify_row(source, "fallback_line")

    assert row.evidence == "no_prose"
    assert row.preserve
    assert not row.should_translate
    assert classify_row(f"We evaluate {source} on the benchmark.", "fallback_line").should_translate


def test_hyphenated_acronym_method_label_is_not_sent_as_prose():
    row = classify_row("CLUSTER-GCNII", "fallback_line")

    assert row.evidence == "no_prose"
    assert row.preserve
    assert not row.should_translate


@pytest.mark.parametrize(
    "source",
    [
        "TOP (remove valid and test nodes)",
        "CLUSTER (remove valid and test nodes)",
    ],
)
def test_plot_legend_explanation_is_not_misclassified_as_a_function_call(source):
    row = classify_row(source, "fallback_line")

    assert not row.preserve
    assert row.should_translate


def test_research_institute_author_row_is_preserved_as_affiliation():
    row = classify_row("Ruoxi Sun CSIRO’s Data61 Adelaide, SA, Australia", "plain text")
    assert row.evidence == "affiliation"
    assert not row.should_translate
    assert classify_row(
        "CSIRO’s Data61 has introduced a new security framework.",
        "plain text",
    ).should_translate


def _figure_provenance(document_lines, figure_pages):
    keys = [bibliography_row_key(line) for line in document_lines]
    provenance = FigureTextProvenance(keys, "\n".join(keys))
    for page, lines in figure_pages.items():
        provenance.register_page(page, lines)
    return provenance


def test_figure_provenance_proves_only_figure_only_occurrences():
    # Adam gen-1925: legend lines occur only inside figures and
    # retain whole; a word that also occurs as its own body line
    # cannot prove which copy a callback row is and fails open.
    document = [
        "Adam+dropout",
        "iterations over entire dataset",
        "Adam",
        "Adam",
        "We evaluate the optimizer on the full training set.",
    ]
    provenance = _figure_provenance(
        document, {5: ["Adam+dropout", "iterations over entire dataset", "Adam"]}
    )

    assert provenance.proves_figure_row("Adam{v1}dropout")
    assert provenance.proves_figure_row("iterations over entire dataset")
    assert not provenance.proves_figure_row("Adam")
    assert not provenance.proves_figure_row(
        "We evaluate the optimizer on the full training set."
    )
    assert provenance.registered_rows == 3
    assert provenance.retained_lines_by_page() == {
        5: ["Adam+dropout", "iterations over entire dataset", "Adam"]
    }


def test_figure_provenance_span_proof_across_protected_segments():
    # Protection hides "MNIST" and "+" behind markers, so the row
    # key cannot equal the source line; the visible segment is
    # unique to the figure and proves the row the same way.
    document = [
        "MNIST Multilayer Neural Network + dropout",
        "The network is trained on the full dataset for evaluation.",
    ]
    provenance = _figure_provenance(
        document, {6: ["MNIST Multilayer Neural Network + dropout"]}
    )

    assert provenance.proves_figure_row(
        "{v1} Multilayer Neural Network {v2}dropout"
    )
    # A segment that also occurs in body text vetoes the proof.
    quoting = _figure_provenance(
        document + ["Multilayer Neural Network dropout results follow."],
        {6: ["MNIST Multilayer Neural Network + dropout"]},
    )
    assert not quoting.proves_figure_row(
        "{v1} Multilayer Neural Network {v2}dropout"
    )


def test_figure_provenance_proves_merged_figure_lines():
    # A row merging two legend lines is contiguous in neither
    # the figure text nor the document text (both join lines
    # with separators): the same seam tolerance as the
    # bibliography proof, with occurrence counts still agreeing
    # over exact plus seam occurrences. An exact body copy of
    # the merged text vetoes it.
    document = [
        "training loss curve",
        "validation loss curve",
        "We evaluate the optimizer on the full training set.",
    ]
    provenance = _figure_provenance(
        document, {5: ["training loss curve", "validation loss curve"]}
    )
    assert provenance.proves_figure_row(
        "training loss curve validation loss curve"
    )
    quoting = _figure_provenance(
        document + ["training loss curve validation loss curve"],
        {5: ["training loss curve", "validation loss curve"]},
    )
    assert not quoting.proves_figure_row(
        "training loss curve validation loss curve"
    )


def test_figure_retention_sentence_bound_and_caption_label():
    # Sentence-shaped prose inside a figure box (annotation, or
    # body text a misdetected box swallowed) still translates, and
    # captions are prose wherever they sit.
    annotation = "The red curve shows the training loss over the full run."
    caption = "Figure 1: Training cost on the full dataset."
    document = [annotation, caption, "training cost"]
    provenance = _figure_provenance(document, {5: [annotation, "training cost"]})

    assert not provenance.proves_figure_row(annotation)
    assert figure_retention_applies("training cost", "fallback_line", provenance)
    assert not figure_retention_applies(caption, "figure_caption", provenance)
    assert not figure_retention_applies("training cost", "title", provenance)
    # Nothing registered yet (layout has not reached the page):
    # no proof, the row fails open to translation.
    assert not figure_retention_applies(
        "training cost", "fallback_line", FigureTextProvenance()
    )


def test_panel_caption_headings_translate_like_the_caption():
    # CLIP Figure 1: the detector drew a caption box over panel
    # "(1)" only, so "(1)" translated while "(2)"/"(3)" registered
    # as figure interior and retained. Enumerated panel headings
    # are caption prose by shape, box or no box; plain labels and
    # notation under a marker stay figure text.
    panels = [
        "(1) Contrastive pre-training",
        "(2) Create dataset classifier from label text",
        "(3) Use for zero-shot prediction",
        "(a) Training loss curves",
    ]
    labels = ["Text Encoder", "(a) Accuracy", "(1) x + y"]
    provenance = _figure_provenance(panels + labels, {1: panels + labels})

    for panel in panels:
        assert not provenance.proves_figure_row(panel)
        assert not figure_retention_applies(panel, "fallback_line", provenance)
    for label in labels:
        assert provenance.proves_figure_row(label)


def _paged_figure_provenance(page_lines, figure_pages):
    provenance = FigureTextProvenance(
        document_page_line_keys=[
            [bibliography_row_key(line) for line in lines]
            for lines in page_lines
        ]
    )
    for page, lines in figure_pages.items():
        provenance.register_page(page, lines)
    return provenance


def test_figure_proof_is_page_scoped_when_page_known():
    # CLIP Figure 5: "HatefulMemes" is a figure label on one page
    # and a whole body/table line on others, so document-scoped
    # proof failed and the model translated that one label while
    # retaining its siblings. On its own page every occurrence is
    # the figure line, and that proves it; without a page the
    # conservative document scope still fails open.
    body = "We evaluate on the full training set for this comparison."
    provenance = _paged_figure_provenance(
        [
            ["HatefulMemes", body],
            ["HatefulMemes", "CIFAR10", "Score (%)", body],
            ["HatefulMemes", body],
        ],
        {1: ["HatefulMemes", "CIFAR10", "Score (%)"]},
    )

    assert provenance.proves_figure_row("HatefulMemes", 1)
    assert figure_retention_applies(
        "HatefulMemes", "fallback_line", provenance, 1
    )
    assert not provenance.proves_figure_row("HatefulMemes")
    assert not provenance.proves_figure_row("HatefulMemes", 0)
    assert not provenance.proves_figure_row("HatefulMemes", 99)


def test_same_page_body_copy_vetoes_figure_proof():
    # A short body heading sharing the figure label's text on the
    # same page is claimed by a text box and never registers, so
    # the page counts disagree and neither copy is retained on
    # geometry alone.
    provenance = _paged_figure_provenance(
        [["Accuracy", "Accuracy", "training cost"]],
        {0: ["Accuracy", "training cost"]},
    )

    assert not provenance.proves_figure_row("Accuracy", 0)
    assert provenance.proves_figure_row("training cost", 0)


def test_figure_segment_and_merged_rows_prove_against_registry():
    # DDPM Figure 9: the column labels arrive as "Source Rec.",
    # the head of the registered line "Source Rec. λ=0.1 …", and
    # merged rows join whole registered lines. Boundaries come
    # from the registry sequence of the row's page; a same-page
    # body copy of the segment vetoes it, and a caption label
    # never retains however the proof reads.
    registered = ["Source Rec. λ=0.1 λ=0.2", "Rec. Source", "1000 steps"]
    provenance = _paged_figure_provenance(
        [["body text here", *registered]],
        {0: registered},
    )

    assert provenance.proves_figure_row("Source Rec.", 0)
    assert provenance.proves_figure_row("Rec. Source 1000 steps", 0)
    assert not figure_retention_applies(
        "Source Rec.", "figure_caption", provenance, 0
    )

    quoting = _paged_figure_provenance(
        [["Source Rec.", *registered]],
        {0: registered},
    )
    assert not quoting.proves_figure_row("Source Rec.", 0)


def test_identify_pages_requires_two_agreeing_whole_lines():
    provenance = _paged_figure_provenance(
        [
            ["Introduction", "HatefulMemes", "body"],
            ["HatefulMemes", "CIFAR10", "Score (%)"],
            ["HatefulMemes", "CIFAR100"],
        ],
        {},
    )

    # Two whole-line rows agreeing on one page identify it;
    # slices and single matches do not, and rows whose pages
    # disagree identify nothing. A label set repeated across
    # pages leaves every such page a candidate, and retention
    # then requires proof on all of them.
    assert provenance.identify_pages(["{v1}.0", "CIFAR10", "Score (%)"]) == {1}
    assert provenance.identify_pages(["CIFAR10"]) == frozenset()
    assert provenance.identify_pages(["CIFAR10", "CIFAR100"]) == frozenset()
    assert provenance.identify_pages(["a body slice", "another slice"]) == frozenset()
    assert provenance.identify_pages(["HatefulMemes", "CIFAR10"]) == {1}


def test_candidate_pages_must_all_prove():
    # Repeated figure label sets leave several candidate pages;
    # the row retains only when it is figure text on every one,
    # so a body copy on any candidate vetoes the batch verdict
    # and the coverage gate (which knows the true page) agrees.
    provenance = _paged_figure_provenance(
        [
            ["HatefulMemes", "CIFAR10"],
            ["HatefulMemes", "CIFAR10"],
            ["HatefulMemes", "HatefulMemes", "CIFAR10"],
        ],
        {0: ["HatefulMemes", "CIFAR10"], 1: ["HatefulMemes", "CIFAR10"]},
    )

    assert figure_retention_applies(
        "HatefulMemes", "fallback_line", provenance, frozenset({0, 1})
    )
    assert not figure_retention_applies(
        "HatefulMemes", "fallback_line", provenance, frozenset({0, 1, 2})
    )


def test_register_page_replaces_instead_of_double_counting():
    # Layout may run over a page twice; counting its figure lines
    # twice would break occurrence equality and unprove every
    # label on the page.
    provenance = _paged_figure_provenance(
        [["HatefulMemes", "CIFAR10"]],
        {0: ["HatefulMemes", "CIFAR10"]},
    )
    provenance.register_page(0, ["HatefulMemes", "CIFAR10"])

    assert provenance.registered_rows == 2
    assert provenance.proves_figure_row("HatefulMemes", 0)
    assert provenance.retained_lines_by_page() == {
        0: ["HatefulMemes", "CIFAR10"]
    }


def test_layout_registration_resolves_absolute_page_by_content():
    # The engine splits a long paper into part PDFs whose pages
    # renumber from zero, so a later part's page 1 is not the
    # document's page 1. Registering by the engine's number let
    # parts 2 and 3 overwrite part 1's figure registration, and
    # the coverage gate then judged CLIP's Figure 1 "Encoder"
    # labels against another part's lines and failed the paper.
    # Registration matches the layout page's line inventory
    # against the seeded document instead.
    body = "We evaluate on the full training set for this comparison."
    pages = [
        ["Encoder", "Image", body],
        ["HatefulMemes", "CIFAR10", body],
        ["training cost", "validation cost", body],
    ]
    provenance = _paged_figure_provenance(pages, {})

    def keys(page):
        return [bibliography_row_key(line) for line in pages[page]]

    # Part 1 registers its page 1 (document page 1); part 2 then
    # registers its own page 1, which is document page 2. The
    # second registration must not clobber the first.
    assert provenance.register_layout_page(1, keys(1), ["HatefulMemes"]) == (1,)
    assert provenance.register_layout_page(1, keys(2), ["training cost"]) == (2,)
    assert provenance.proves_figure_row("HatefulMemes", 1)
    assert provenance.proves_figure_row("training cost", 2)
    assert provenance.retained_lines_by_page() == {
        1: ["HatefulMemes"],
        2: ["training cost"],
    }

    # A page whose inventory matches nothing seeded registers
    # nothing rather than overwriting a page it is not.
    assert provenance.register_layout_page(
        0, [bibliography_row_key("unrelated page content here")], ["Encoder"]
    ) == ()
    assert not provenance.proves_figure_row("Encoder", 0)


def test_two_token_figure_label_pair_proves_single_token_row():
    # Stacked diagram labels the source extraction merges into
    # one line ("Image Encoder") reach the callback as separate
    # rows; either token of the registered pair proves. A
    # same-page body whole-line copy of the token vetoes it, and
    # one token sliced from a longer registered line still does
    # not prove.
    body = "We evaluate on the full training set for this comparison."
    provenance = _paged_figure_provenance(
        [["Image Encoder", body]],
        {0: ["Image Encoder"]},
    )
    assert provenance.proves_figure_row("Encoder", 0)
    assert provenance.proves_figure_row("Image", 0)

    quoting = _paged_figure_provenance(
        [["Image Encoder", "Encoder", body]],
        {0: ["Image Encoder"]},
    )
    assert not quoting.proves_figure_row("Encoder", 0)

    longer = _paged_figure_provenance(
        [["Image Text Encoder", body]],
        {0: ["Image Text Encoder"]},
    )
    assert not longer.proves_figure_row("Encoder", 0)
    assert longer.proves_figure_row("Text Encoder", 0)
