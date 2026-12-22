from scisvc.classification.decision import (
    _should_translate,
    classify_row,
)
from scisvc.classification.rows import title_fragment_context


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
