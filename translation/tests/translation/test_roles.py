"""Role guidance communicates structure, never document-controlled values."""

import pytest

from scisvc.errors import ServiceError
from scisvc.protection import protect, restore
from scisvc.translation.roles import (
    formula_values,
    label_expressions,
    marker_guidance,
    readings,
    shared_readings,
)


def test_citations_supply_a_closed_role_even_across_link_styles():
    source = (
        "Following <style id='1'>Rivers et al.</style><style id='3'>(2022b)</style>, "
        "we used the same protocol (Lake and Field, 2017)."
    )
    text, slots = protect(source)
    assert text.startswith("Following ") and restore(text, slots) == source
    guide = marker_guidance([slots])
    assert "author-year citations" in guide and all(slot in guide for slot in slots)
    assert all(name not in guide for name in ("Rivers", "Lake", "Field", "2022", "2017"))
    assert "citations" not in marker_guidance(
        [{"[[V1]]": "2022", "[[V2]]": "FUNC(2021)", "[[V3]]": "[1, 256]"}]
    )


def test_role_hints_come_only_from_closed_categories():
    guide = marker_guidance(
        [
            {
                "[[V1]]": "2024",
                "[[V2]]": "9.47%",
                "[[V3]]": "80/20",
                "[[V4]]": "untrusted paragraph",
                "not a marker": "2023",
            }
        ]
    )
    assert all(t in guide for t in ("[[V1]]", "[[V2]]", "[[V3]]", "year", "ratio", "rate"))
    for value in ("2024", "9.47", "80/20", "[[V4]]", "untrusted", "not a marker", "2023"):
        assert value not in guide


def test_style_transitions_bind_only_the_connected_markers_in_a_row():
    guide = marker_guidance(
        [
            {
                "[[V1]]": "<style id='1'>",
                "[[V2]]": "plain",
                "[[V3]]": "</style>{v28}<style id='12'>",
                "[[V4]]": "</style>{v31}<style id='13'>:</style>",
            },
            {"[[V5]]": "<b>", "[[V6]]": "</b>", "[[V7]]": "<i>italic</i>"},
        ]
    )
    assert "exact order" in guide
    assert "[[V5]]…[[V6]]" in guide and "[[V1]]…" not in guide
    assert "[[V1]] [[V4]] / [[V5]] [[V6]]" in guide
    assert "inline expressions" in guide and "[[V3]]" in guide
    for value in ("[[V2]]", "[[V7]]", "plain", "italic", "<style", "v28", "v31"):
        assert value not in guide
    assert marker_guidance([{"[[V1]]": "<b>confidential</b>"}]) == ""


def test_measurement_hint_keeps_style_order_without_revealing_the_numbers():
    guide = marker_guidance(
        [
            {
                "[[V1]]": "<style id='7'>",
                "[[V2]]": "0.981 (</style>{v17}<style id='18'>.3%)",
                "[[V3]]": "</style>",
            }
        ]
    )
    assert "measured results" in guide and "formatting pairs" not in guide
    assert "[[V1]] [[V2]] [[V3]]" in guide
    for value in ("0.981", "v17", ".3%", "style"):
        assert value not in guide


def test_expression_labels_move_with_their_referents_but_never_enter_the_system_prompt():
    source = "Predict label {v3} for each input ({v6}<style id='7'>,</style>{v9})."
    masked, markers = label_expressions(*protect(source, start=5))
    assert masked == "Predict label [[label_V5]] for each input ([[input_V6]])."
    assert restore(masked, markers) == source
    assert restore("针对每个输入（[[input_V6]]）预测标签[[label_V5]]。", markers) == (
        "针对每个输入（{v6}<style id='7'>,</style>{v9}）预测标签{v3}。"
    )
    system = marker_guidance([markers])
    assert "label" not in system and "input" not in system and "{v" not in system
    with pytest.raises(ServiceError):
        restore("[[V5]] [[input_V6]]", markers)


def test_one_expression_and_literal_marker_names_are_not_role_annotations():
    source = "Given a vector {v2} and {v4} in [[vector_V1]], find the mean."
    masked, markers = protect(source)
    assert label_expressions(masked, markers) == (masked, markers)
    assert restore(masked, markers) == source


def test_formula_readings_distinguish_a_version_from_a_sentence_boundary():
    row = {"formula_placeholders_hint": "{'{v1}': '9 [4]', '{v2}': '[5]'}"}
    values = formula_values(row)
    text = "<style id='1'>1.</style> Use v0.{v1} to report 8.{v2} Read more."
    source, markers = protect(text, formulas=values)
    assert source == "[[V1]] Use [[V2]] to report [[V3]].[[V4]] Read more."
    assert readings(markers, values) == {"[[V2]]": "v0.9 [4]", "[[V4]]": "[5]"}
    assert "v0.9" not in marker_guidance([markers])
    assert restore(source, markers) == text
    with pytest.raises(ValueError):
        formula_values({"formula_placeholders_hint": "{'version':'9'}"})


def test_open_notation_at_a_layout_boundary_is_distinct_from_a_closed_value():
    guide = marker_guidance([{"[[V1]]": "({v2}", "[[V2]]": "({v3})"}])
    assert "opening brackets" in guide and "[[V1]]" in guide
    assert "[[V2]]" not in guide and "{v2}" not in guide


def test_cross_references_keep_whole_links_when_chinese_reverses_the_order():
    from scisvc.quality.rich_text import _validate_rich_tags

    source = (
        "<style id='1'>See Table </style><style id='2'>7</style>"
        "<style id='3'> in Section </style><style id='4'>B</style><style id='5'>.</style>"
    )
    masked, markers = label_expressions(*protect(source))
    assert masked == "[[V1]]See Table [[Table_V2]] in Section [[Section_V3]].[[V4]]"
    assert restore(masked, markers) == source
    rendered = restore("[[V1]]见[[Section_V3]]节中的表[[Table_V2]]。[[V4]]", markers)
    assert rendered == (
        "<style id='1'>见</style><style id='4'>B</style>"
        "<style id='5'>节中的表</style><style id='2'>7</style><style id='3'>。</style>"
    )
    _validate_rich_tags(source, rendered)
    assert "[[Table_" not in marker_guidance([markers])
    assert "A" in protect("<style id='1'>A</style><style id='2'> new method</style>")[0]


def test_merged_readings_need_identical_evidence_in_every_fragment():
    rows = [
        {
            "input": "See {v1} and {v2} with {f3} {v4}",
            "formula_placeholders_hint": str({"{v1}": "a", "{v2}": "b", "{f3}": "c", "{v4}": "d"}),
        },
        {
            "input": "for {v1} and {v2} in {f3}",
            "formula_placeholders_hint": str({"{v1}": "a", "{v2}": "z", "{v4}": "unused"}),
        },
    ]
    assert shared_readings(iter(rows)) == {"{v1}": "a", "{v4}": "d"}


def test_a_mixed_number_acronym_can_reuse_the_same_literal_but_no_extra_mentions():
    from scisvc.protection import restore
    from scisvc.translation.markers import resolve_acronym_copies

    source = "We use CNNs, tune a smaller CNN and compare both CNNs."
    masked, markers = protect(source)
    assert list(markers.values()) == ["CNN"]
    answer = "我们用 [[V1]]，调整一个较小的 [[V1]]，并比较两个 [[V1]]。"
    rebound = resolve_acronym_copies(answer, masked, markers)
    assert restore(rebound, markers) == answer.replace("[[V1]]", "CNN")
    for invalid in (answer + "[[V1]]", answer + " CNN", "[[V1]] [[V1]] 重复 [[V1]]"):
        assert resolve_acronym_copies(invalid, masked, markers) == invalid
    assert resolve_acronym_copies(answer, masked, {"[[V1]]": "<b>CNN</b>"}) == answer
    assert resolve_acronym_copies(answer, masked, {"[[V1]]": "5"}) == answer


def test_glyph_above_a_variable_cannot_split_a_word_in_the_preceding_line():
    from scisvc.classification.surface import DocumentVocabulary

    text = "A rep-{v1} resentative estimator {v2} is reported."
    raw = "A representative estimator ˆΓ is reported."
    hints = {"{v1}": "ˆ", "{v2}": "Γ"}
    vocabulary = DocumentVocabulary.from_document_text(raw)
    assert (
        vocabulary.bind_overprint(text, hints) == "A representative estimator {v1}{v2} is reported."
    )
    for source in ("The representative estimator has a different role.", raw + " " + raw):
        assert DocumentVocabulary.from_document_text(source).bind_overprint(text, hints) == text
    assert vocabulary.bind_overprint(text, {**hints, "{v2}": "Ω"}) == text


def test_acronym_copies_must_belong_to_an_explicit_plural_in_this_row():
    from scisvc.translation.markers import resolve_acronym_copies as recover

    first, second = "[[V1]]", "[[V3]]"
    batch = {first: "CNN", second: "CNN", "[[V9]]": "4"}
    source = "The shallow CNNs differ from both [[V1]] and [[V3]]."
    text = "浅层 [[V1]] 与 [[V1]] 和 [[V3]] 均有差异。"
    batch_own = {first: "CNN", second: "CNN"}
    assert (
        restore(recover(text, source, batch_own, batch), batch_own)
        == "浅层 CNN 与 CNN 和 CNN 均有差异。"
    )
    assert recover("使用 [[V1]]。", "Use CNNs.", {}, batch) == "使用 CNN。"
    for invalid in (
        "使用 [[V9]]。",
        "使用 [[V2]]。",
        "使用 [[V1]] [[V1]]。",
        "使用 CNN 和 [[V1]]。",
    ):
        assert recover(invalid, "Use CNNs.", {}, batch) == invalid
    assert recover(text, source, batch, batch) == text
    assert recover("使用 [[V1]]。", "Use RNNs.", {}, batch) == "使用 [[V1]]。"


def test_acronym_echo_retains_one_balanced_source_expansion():
    from scisvc.translation.markers import _drop_literal_marker_duplicates as recover

    source = "Graph neural network ([[V1]]) features."
    slots = {"[[V1]]": "GNN"}
    for text in (
        "（GNN）[[V1]]",
        "[[V1]] （GNN）",
        "GNN（[[V1]]）",
        "（[[V1]]）\u00a0GNN",
    ):
        assert recover(text, slots, source) == "（[[V1]]）"
    assert recover("(GNN) [[V1]]", slots, source) == "([[V1]])"
    assert recover("[[V1]] (GNN)", slots, "Use [[V1]] features.") == "[[V1]]"
    for separate in (
        "（GNN）与[[V1]]",
        "（GNN）\n[[V1]]",
        "（GNN)[[V1]]",
        "（GN）[[V1]]",
        "ST-GNN（[[V1]]）",
        "（[[V1]]）GNN-v2",
    ):
        assert recover(separate, slots, source) == separate
    assert recover("（GNN）[[V1]]", slots, "GNN and ([[V1]])") == "（GNN）[[V1]]"
    assert recover("（GNN）[[V1]]", slots, "Use [[V1]] features.") == "（GNN）[[V1]]"


def test_bare_identifier_with_a_stranded_id_after_terminal_punctuation():
    from scisvc.translation.markers import _drop_literal_marker_duplicates as recover

    source = "When can a [[V1]] help?"
    reply = "CNN 何时有帮助？[[V1]]"
    plain = {"[[V1]]": "CNN"}
    assert recover(reply, plain, source) == "[[V1]] 何时有帮助？"
    for malformed in (
        "CNN 与 CNN 何时有帮助？[[V1]]",
        "何时有帮助？[[V1]]",
        "CNN 何时有帮助？[[V1]] 也许。",
        "CNN 何时有帮助？[[V1]]。",
        "CNN 何时有帮助？[[V1]] [[V1]]",
    ):
        assert recover(malformed, plain, source) == malformed
    assert recover(reply, plain, source + " CNN?") == reply
    assert recover(reply, plain, source.rstrip("?")) == reply
    assert recover(reply, {"[[V1]]": "<style>CNN</style>"}, source) == reply


def test_comparisons_keep_event_and_context_roles_inside_the_bound_markers():
    text = (
        "We see {v3} in the context of words in {v5} "
        "more often than in the context of words in {v8}."
    )
    comparative = text.replace("more often ", "")
    for source, expected in [
        (text, ("observed", "context")),
        (comparative, ("observed", "context", "baseline")),
    ]:
        masked, values = label_expressions(*protect(source))
        assert all(f"[[{role}_V" in masked for role in expected)
        assert restore(masked, values) == source
    # Typesetting changes are not variables and must not move.
    phrase = "A [[V1]] given [[V2]]"
    styles = {"[[V1]]": "<style id='1'>", "[[V2]]": "</style>"}
    assert label_expressions(phrase, styles) == (phrase, styles)


@pytest.mark.parametrize(
    "span",
    [
        "3.2–6.8%",
        "7%-10%",
        "6% − 4%",
        "5 — 8 %",
        "13 – 20％",
        "3.4% – 7.7%",
        "+2.1%–4.7%",
        "+2% – +4%",
        "4\u2009–\u200910%",
    ],
)
def test_paired_rates_are_one_value_with_the_same_role_before_and_after_masking(span):
    from scisvc.quality.changes import change_roles, margins_confirmed, misplaced_margin

    source = f"Accuracy increased by {span}."
    protected, slots = protect(source)
    assert protected == "Accuracy increased by [[V1]]."
    assert restore(protected, slots) == source
    guide = marker_guidance([slots])
    assert "paired percentages" in guide and "[[V1]]" in guide
    assert span not in guide
    assert change_roles(protected, slots) == {"increase_by": ["V1"]}
    assert margins_confirmed(source, f"准确率提高了 {span}。")
    assert misplaced_margin(source, f"准确率提高至 {span}。")


def test_year_shaped_pairs_preserve_both_endpoints_without_assigning_an_event():
    spans = ["2003-2017", "1900–2023", "2009 — 2018", "1998<style id='3'>–</style>2005"]
    for period in spans:
        source = f"We sampled data from {period}."
        protected, slots = protect(source)
        assert restore(protected, slots) == source
        assert len(slots) == 1
        hint = marker_guidance([slots])
        assert "both endpoints" in hint and "[[V1]]" in hint
        assert "event year" not in hint and period[:4] not in hint
    for value in [
        "[1984–2021]",
        "1879-12",
        "2019 − 2001",
        "2007-1994",
        "2014-2014",
        "1995–2012%",
        "https://example.test/2001-2022",
        "page 2000–2002",
    ]:
        assert "both endpoints" not in marker_guidance([{"[[V1]]": value}])
