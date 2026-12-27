import pytest

from scisvc.classification.annotations import is_code_fragment
from scisvc.classification.decision import (
    _preserve_source_content,
    _retention_evidence,
    _should_translate,
    classify_row,
)
from scisvc.inspection.annotations import _has_retained_english_annotation
from scisvc.inspection.english import _unchanged_english_run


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


def test_several_variables_do_not_turn_a_prose_step_into_an_assignment():
    source = "Serve {v1} using {v2}, {v3}"
    assert not is_code_fragment(source)
    assert not classify_row(source, "list_item").preserve
