import json
import re

from scisvc.protection import protect, restore
from scisvc.text_shape import paired_series
from scisvc.translation.translator import BoundedOpenAITranslator
from tests.translation.support import _batch_context, _batch_texts, _translator_with_completion


def test_units_do_not_split_optimization_terms():
    source = "Min-max costs and max-min fairness, min-sum VRP and min–max loss."
    exposed, terms = protect(source)
    assert exposed == "Min-max costs and max-min fairness, min-sum [[V1]] and min–max loss."
    assert restore(exposed, terms) == source
    for text in ("20 min", "2.5-min intervals", "4 min/run", "min(x, y)"):
        protected, marked = protect(text)
        assert "min" not in protected
        assert restore(protected, marked) == text


def test_engine_protects_signed_decimals_across_rich_style_runs():
    source = (
        "N(<style id='0'>0</style><style id='1'>.</style><style id='2'>5</style>, "
        "<style id='3'>0</style><style id='4'>.05</style><style id='5'>2</style>) and "
        "N(<style id='6'>−0</style><style id='7'>.5</style>, "
        "<style id='8'>0</style><style id='9'>.052</style>) with {v10}"
    )
    translator = BoundedOpenAITranslator("test", "en", "zh-CN", None)
    protected, markers = translator._protect_engine_input(source)
    visible_values = [re.sub(r"</?style\b[^>]*>", "", value) for value in markers.values()]

    # Each distribution's parameter pair is one notation unit, so the
    # comma between the values never reaches the model as prose.
    assert visible_values == ["0.5, 0.052", "−0.5, 0.052", "{v10}"]
    assert restore(protected, markers) == source


def test_reported_values_keep_their_parenthetical_changes_and_uncertainty():
    for value in (
        "0.827 (+2%)",
        "90.1% (+{v1}%)",
        "71.8% (−0.2%)",
        "81.2 ± 0.1",
        "0.54 (± 0.03)",
        "0.97 (</style>{v11}<style id='12'>.6%)",
        "10.2<style id='3'> (</style>+1.9%)",
    ):
        source = f"Scores were {value} on validation and 1.5 on test."
        protected, markers = protect(source)
        assert list(markers.values()) == [value, "1.5"]
        assert restore(protected, markers) == source


def test_parenthesized_prose_and_style_boundaries_keep_both_brackets_visible():
    source = "<style id='1'>Scores (using CNN)</style><style id='2'> rose to 5 (out of 6).</style>"
    protected, markers = protect(source)
    assert "(using [[V" in protected and "]])" in protected
    assert "(out of " in protected
    assert restore(protected, markers) == source


def test_notation_fragmented_across_placeholders_is_one_marker():
    # ResNet gen-1655: "mAP@[.5, .95]" reaches the callback as
    # "mAP@{v1}.5, .{v2}"; the exposed ", ." read as a clause comma
    # and the model restructured the sentence through the interval.
    source = (
        "ResNet-101 has a 6% increase of mAP@{v1}.5, .{v2}over VGG-16, "
        "which is a 28% relative improvement. The metric (mAP @ IoU "
        "{v3}.5:.05:.95) uses 256x256 images, 60×10{v4} iterations, "
        "10^4 steps, and citations [14], [15]. It improved in 2015. "
        "BERT reached 95% in 2018."
    )
    protected, markers = protect(source)

    assert "{v1}.5, .{v2}" in markers.values()
    assert "{v3}.5:.05:.95" in markers.values()
    assert "256x256" in markers.values()
    assert "60×10{v4}" in markers.values()
    assert "10^4" in markers.values()
    # A comma-space gap is a clause boundary unless notation context
    # proves otherwise, so a citation list stays two markers the
    # model may place prose between.
    assert "[14]" in markers.values()
    assert "[15]" in markers.values()
    # A sentence boundary between values never merges them.
    assert "2015" in markers.values()
    assert "BERT" in markers.values()
    assert ", ." not in protected
    assert restore(protected, markers) == source


def test_clause_comma_does_not_weld_prose_values_into_one_marker():
    # Adam gen-1925: "(Wang & Manning, 2013), 50% dropout" merged
    # into one marker, so no marker position existed for the prose
    # belonging between citation and quantity and the 50% ended up
    # modifying the citation. A comma-space gap is a clause
    # boundary; only placeholder fragments and bracket-enclosed
    # intervals keep it as notation glue.
    split_cases = {
        "As suggested in (Wang & Manning, 2013), 50% dropout noise": [
            "(Wang & Manning, 2013)",
            "50%",
        ],
        "In 2013, 50% of users": ["2013", "50%"],
        "on DEV, 0.84 ({v2}.0%) on TEST": ["DEV", "0.84 ({v2}.0%)", "TEST"],
        "apply {v1}({v2}) here": ["{v1}", "{v2}"],
        "using {v1}, 9 subjects": ["{v1}", "9"],
        "accuracy [12], 0.5 points": ["[12]", "0.5"],
        "BERT, 2019, 110M parameters": ["BERT", "2019", "110M"],
        "values 0.5, 0.6 and 0.7 here": ["0.5", "0.6", "0.7"],
    }
    for source, expected in split_cases.items():
        protected, markers = protect(source)
        assert list(markers.values()) == expected, source
        assert restore(protected, markers) == source

    _protected, markers = protect("at 25 °C, 50% humidity")
    assert "°C, 50%" not in markers.values()
    assert "50%" in markers.values()

    merged_cases = {
        "mAP@[.5, .95] improves": ".5, .95",
        "interval (.5, .95) here": ".5, .95",
        "mAP@{v1}.5, .{v2}over VGG-16": "{v1}.5, .{v2}",
        # No space after the comma: still notation glue.
        "values 0.5,0.6 here": "0.5,0.6",
    }
    for source, expected in merged_cases.items():
        protected, markers = protect(source)
        assert expected in markers.values(), source
        assert restore(protected, markers) == source


def test_extraction_spacing_preserves_the_bytes_of_links_code_and_expressions():
    addresses = (
        "https://papers.example/Figure3/part2?split=Table7",
        "https://code.example/group62/contrastive-learning",
        "doi:10.1234/corresponding2D",
        "Table1@example.org",
        "https://papers.example/<style id='5'>Table2</style>",
        "<code>Figure3 = to1</code>",
        "`L2-regularized`",
        r"$\mathrm{Table3} + x$",
        r"$\epsilon\to0$",
        r"\(L2-regularized\)",
    )
    for token in addresses:
        source = f"Figure4 shows {token} and Table3 reports the results."
        projected, markers = protect(source, translate_counts=True)
        assert restore(projected, markers) == source.replace("Figure4 ", "Figure 4 ").replace(
            "and Table3 reports", "and Table 3 reports"
        )
        assert any(token in raw for raw in markers.values())


def test_protection_keeps_url_introducing_prose_outside_styled_url_marker(monkeypatch):
    translator = _translator_with_completion(monkeypatch, lambda *_args, **_kwargs: "")
    source = "Our project homepage is available at<style id='11'>https://example.com</style>."
    protected, markers = translator._protect_engine_input(source)

    url_marker = next(marker for marker, value in markers.items() if "https://" in value)

    assert protected[: protected.index(url_marker)].endswith("available at ")
    assert markers[url_marker].startswith("<style id='11'>https://")


def test_orphaned_short_prose_word_is_repaired_instead_of_retained(monkeypatch):
    calls = []

    def completion(messages, *, json_mode=False):
        calls.append(messages)
        if json_mode:
            return json.dumps({"translation": "在。"}, ensure_ascii=False)
        return "at"

    translator = _translator_with_completion(monkeypatch, completion)
    translated = translator.do_translate("at")

    assert translated == "在。"
    assert len(calls) == 2


def test_formula_placeholder_keeps_definition_prose_translatable(monkeypatch):
    source = "The predictive accuracy is {v1}."
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [{"id": 0, "input": source, "layout_label": "plain text"}]
    )
    observed = {}

    def completion(messages, *, json_mode=False):
        rows = _batch_texts(messages[-1]["content"])
        markers = re.findall(r"\[\[V[1-9][0-9]*\]\]", rows[0])
        observed["markers"] = markers
        return json.dumps({0: f"预测准确率为{markers[0]}。"}, ensure_ascii=False)

    translator = _translator_with_completion(monkeypatch, completion)
    result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))

    assert len(observed["markers"]) == 1
    assert result == [{"id": 0, "output": "预测准确率为{v1}。"}]


def test_sentence_punctuation_leaves_the_last_inline_expression_movable():
    from scisvc.translation.roles import marker_guidance

    for delimiter in (":", ",", ";"):
        source = (
            "<style id='2'>Return the label </style>{v3}<style id='4'>"
            "for each vector </style>{v7}<style id='8'>" + delimiter + "</style>"
        )
        masked, markers = protect(source)
        assert masked.endswith("[[V3]]" + delimiter + "[[V4]]")
        assert "[[V2]] [[V3]]" in marker_guidance([markers])
        chinese = "[[V1]]为每个向量[[V3]]返回标签[[V2]]：[[V4]]"
        assert restore(chinese, markers) == (
            "<style id='2'>为每个向量</style>{v7}<style id='8'>"
            "返回标签</style>{v3}<style id='4'>：</style>"
        )
        assert restore(masked, markers) == source


def test_reordering_a_partial_expression_keeps_its_unpaired_bracket():
    source = "Sample {v1} by feeding {v2} into {v3});"
    masked, tokens = protect(source)
    assert masked == "Sample [[V1]] by feeding [[V2]] into [[V3]];"
    assert (
        restore("将 [[V2]] 输入 [[V3]] 来采样 [[V1]]。", tokens)
        == "将 {v2} 输入 {v3}) 来采样 {v1}。"
    )
    assert protect("over ({v1} and [{v2}")[0] == "over [[V1]] and [[V2]]"
    assert protect("a condition (see {v1}) and {v2}")[0] == "a condition (see [[V1]]) and [[V2]]"


def test_url_with_path_glyphs_remains_literal_on_individual_retry(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("literal URL sent for translation")

    source = "{v1}https://example.org/src/ custom{v2}steps/read{v3}file.py"
    symbols = {"{v1}": "6", "{v2}": "_", "{v3}": "_"}
    row = {
        "id": 0,
        "input": source,
        "layout_label": "abandon",
        "formula_placeholders_hint": str(symbols),
    }
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [row]
    )
    translator = _translator_with_completion(monkeypatch, unexpected)
    answer = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    assert answer == [{"id": 0, "output": source}]
    assert translator.do_translate(source) == source

    prose = "We use " + source + " for training."
    protected, values = protect(prose, formulas=symbols)
    assert protected.startswith("We use ") and protected.endswith(" for training.")
    assert "steps" not in protected
    assert restore(protected, values) == prose


def test_named_fields_use_the_printed_delimiters_and_leave_prose_visible():
    source = "Use {v1} boundary {v2} and <mask> between sentences."
    for closing in (">", "> 2"):
        protected, markers = protect(source, formulas={"{v1}": "<", "{v2}": closing})
        assert list(markers.values()) == ["{v1} boundary {v2}", "<mask>"]
        assert restore(protected, markers) == source
    for readings in (None, {"{v1}": "<", "{v2}": "<="}, {"{v1}": "x", "{v2}": "y"}):
        protected, markers = protect(source, formulas=readings)
        assert "boundary" in protected
        assert restore(protected, markers) == source


def test_a_styled_value_cannot_be_separated_from_its_link_by_a_space():
    for value in (" 2", "B.3 ", " 2023 "):
        linked = f"</style><style id='3'>{value}</style><style id='4'>"
        source = f"<style id='1'>See Section{linked} for details.</style>"
        protected, markers = protect(source)
        assert linked in markers.values()
        assert restore(protected, markers) == source
    source = "<style id='1'>Bar 2 </style><style id='2'>4 times as high</style>"
    protected, markers = protect(source)
    assert not any("2 " in s and ">4" in s for s in markers.values())
    assert restore(protected, markers) == source


def test_an_accented_word_is_not_split_into_a_unit_and_a_suffix():
    source = "Altitude 1 400 mètres, 450 m, 5 médias and 2 générations."
    protected, markers = protect(source)
    assert "mètres" in protected and "médias" in protected and "générations" in protected
    assert list(markers.values()).count("m") == 1
    assert restore(protected, markers) == source


def test_unmapped_glyphs_never_become_notation_or_title_numbers(monkeypatch):
    source = "We compare {v1} with {v2}, then apply {v3}."
    glyphs = {"{v1}": "D(cid:82)t", "{v2}": "D′", "{v3}": "N\ufffd(x)"}
    row = {
        "id": 0,
        "input": source,
        "layout_label": "plain text",
        "formula_placeholders_hint": str(glyphs),
    }

    def completion(messages, **kwargs):
        content = messages[-1]["content"]
        assert "cid:" not in content and "\ufffd" not in content
        assert "Measuring" in content and "stability" in content
        assert list(_batch_context(content)[0]["notation"].values()) == ["D′"]
        first, second, third = re.findall(r"\[\[\w+\]\]", _batch_texts(content)[0])
        return json.dumps({"0": f"我们将{first}与{second}进行比较，然后应用{third}。"})

    translator = _translator_with_completion(monkeypatch, completion)
    prompt = (
        "Role block.\n\n## Structure Rules\nKeep IDs.\n"
        "## Contextual Hints for Better Translation\n"
        "The most recent title is: Measuring ( cid: 44 ) stability \ufffd\n"
        "## Here is the input:\n\n" + json.dumps([row])
    )
    response = translator.do_llm_translate(prompt, {"request_json_mode": True})
    assert json.loads(response) == [{"id": 0, "output": "我们将{v1}与{v2}进行比较，然后应用{v3}。"}]


def test_assignment_target_stays_fixed_while_operands_move_with_the_prose(monkeypatch):
    from scisvc.translation.routing import plan_batch

    source = "{v1}a randomized solution involving {v2} and {v3}"
    row = {
        "id": 0,
        "input": source,
        "layout_label": "list_item",
        "formula_placeholders_hint": str({"{v1}": "x ←", "{v2}": "P", "{v3}": "f"}),
    }
    prompt = "Role block.\n\n## Structure Rules\nKeep IDs.\n## Here is the input:\n\n" + json.dumps(
        [row]
    )
    target = "{v1}涉及{v2}和{v3}的随机解"

    def completion(messages, *, json_mode=False):
        content = messages[-1]["content"]
        translation = "涉及[[V1]]和[[V2]]的随机解"
        if "## Here is the input:" in content:
            item = _batch_context(content)[0]
            assert item["notation"] == {"V1": "P", "V2": "f"}
            return json.dumps({0: translation})
        assert "[[V3]]" not in content
        return translation

    translator = _translator_with_completion(monkeypatch, completion)
    result = json.loads(translator.do_llm_translate(prompt, {"request_json_mode": True}))
    assert result == [{"id": 0, "output": target}]

    # A batch may end before any row is delivered. The layout engine
    # then requests the same text individually, without glyph readings.
    translator = _translator_with_completion(monkeypatch, completion)
    plan_batch(translator, [row, dict(row, id=1)])
    assert translator.do_translate(source) == target


def test_marker_roles_include_payloads_at_format_boundaries():
    from scisvc.translation.roles import marker_guidance

    prompt = marker_guidance(
        [
            {
                "[[V1]]": "<style id='1'>",
                "[[V2]]": "</style>FFN",
                "[[V3]]": "<style id='2'>42%",
                "[[V4]]": "</style>",
            }
        ]
    )
    assert "abbreviations or names, not counts: [[V2]]" in prompt
    assert "percentage or rate, including its unit: [[V3]]" in prompt
    assert "[[V1]] [[V2]] [[V3]] [[V4]]" in prompt
    assert "FFN" not in prompt


def test_values_can_trade_places_inside_styled_prose():
    source = "Report <style id='1'>32% gain over CNN</style>."
    masked, markers = protect(source)
    assert masked == "Report [[V1]][[V2]] gain over [[V3]][[V4]]."
    assert restore(masked, markers) == source
    candidate = "报告[[V1]]相较[[V3]]提升[[V2]][[V4]]。"
    assert restore(candidate, markers) == "报告<style id='1'>相较CNN提升32%</style>。"


def test_reordering_a_series_cannot_hide_a_formula_inside_a_style_run():
    import pytest

    from scisvc.errors import ServiceError
    from scisvc.quality.rich_text import _validate_rich_tags

    series = "{v3}<style id='4'>,</style>{v6}<style id='7'>, </style>1"
    source = "Apply {v1} for " + series
    masked, tokens = protect(source)
    assert masked == "Apply [[V1]] for [[V2]]"
    reordered = restore("对 [[V2]] 应用 [[V1]]", tokens)
    assert reordered == "对 " + series + " 应用 {v1}"
    _validate_rich_tags(source, reordered)
    # Balanced tags and identical placeholder counts are insufficient. The
    # renderer consumes a style as one text run and drops any nested slot.
    with pytest.raises(ServiceError, match="rich-text"):
        _validate_rich_tags(source, series.replace(", </style>", "，应用 {v1}</style>"))


def test_dotted_values_across_clusters_keep_the_point_but_not_the_next_sentence():
    glyphs = {"{v1}": "[1403", "{v2}": "2351], [1508", "{v3}": "22030]", "{v4}": "42"}
    source = "See {v1}.{v2}.{v3}. {v4} examples follow."
    marked, values = protect(source, formulas=glyphs)
    assert list(values.values()) == ["{v1}.{v2}.{v3}", "{v4}"]
    assert restore(marked, values) == source
    for text, rules in [
        ("{v1}.{v2}%", {"{v1}": "−2", "{v2}": "80"}),
        ("{v1}<style id='1'>.</style>{v2}", {"{v1}": "6", "{v2}": "13"}),
    ]:
        marked, values = protect(text, formulas=rules)
        assert len(values) == 1 and "." not in marked
        assert restore(marked, values) == text

    # No geometry reading, an initial, or an explicit sentence boundary.
    for glyphs in ({}, {"{v1}": "D", "{v2}": "24"}, {"{v1}": "45", "{v2}": "[9]"}):
        marked, _ = protect("Use {v1}.{v2} here.", formulas=glyphs)
        assert "." in marked


def test_two_printed_sequences_keep_independent_group_boundaries():
    for left, join, right in [
        ("5, 6, 7", ", and ", "13, 17, 23, 31"),
        ("1.2, −0.4", " versus ", "0.2, −1.4"),
        ("12, <style id='8'>16</style>, 24", " or ", "24, 20"),
    ]:
        source = f"Use {left}{join}{right}, respectively."
        masked, markers = protect(source)
        assert list(markers.values()) == [left, right]
        assert masked == "Use [[V1]]" + join + "[[V2]], respectively."
        assert restore(masked, markers) == source
    for source in (
        "The values are 11, 12 and 13.",
        "In 2019, 20 experiments ran and in 2020, 45 more followed.",
        "We use 2,000, 3,000 and 4,000 examples.",
        "See [2, 5] and [6, 9] for the details.",
    ):
        assert not list(paired_series(source))


def test_fenced_identifiers_and_finite_assignments_keep_their_delimiters():
    from scisvc.protection import protect

    for group in ("(x2, y7, z3)", "[A1, B2, C1]", "(X = af, de, nl)"):
        text = "We compare " + group + " across runs."
        masked, slots = protect(text)
        assert masked == "We compare [[V1]] across runs."
        assert list(slots.values()) == [group]
    label = "(K</style>{v2}<style id='2'>aa, ff, hh)"
    original = f"<style id='1'>Compare {label} below.</style>"
    _, slots = protect(original, formulas={"{v2}": "="})
    assert label in slots.values()
    assert label not in protect(original, formulas={"{v2}": "+"})[1].values()
    for prose in ("(we, they)", "(a first, then b)", "(X = red, blue)"):
        assert prose not in protect(prose)[1].values()


def test_coordinated_labels_keep_their_count_scope_and_conjunction():
    for enumeration, rendered in (
        ("L1, L2 and L3", "L1、L2 和 L3"),
        ("Run2, Run4, Run6, or Run8", "Run2、Run4、Run6 或 Run8"),
    ):
        source = "A total of 12 errors in " + enumeration + "."
        assert restore(*protect(source)) == source
        masked, slots = protect(source, translate_counts=True)
        assert masked == "A total of [[V1]] errors in [[V2]]."
        assert slots["[[V2]]"] == rendered
    for ordinary in ("L1, K4 and L2", "A1, A2 and A3.2", "T1, T2 or T3-test", "CNN, RNN and LSTM"):
        masked, _ = protect(ordinary, translate_counts=True)
        assert " and " in masked or " or " in masked


def test_metric_series_keep_cutoffs_and_adjacent_abbreviations_in_one_slot():
    from scisvc.translation.roles import marker_guidance, readings

    for printed in (
        "Hits@10/5",
        "Precision@k",
        "nDCG@10, R@K, MRR",
        "P@5, P@10, mAP, FPR",
        "IoU@0.5:0.95",
    ):
        source = f"We report {printed} in the appendix."
        masked, markers = protect(source)
        assert masked == "We report [[V1]] in the appendix."
        assert markers == {"[[V1]]": printed}
        assert restore(masked, markers) == source
        assert readings(markers, {})["[[V1]]"] == printed
        guidance = marker_guidance([markers])
        assert "metric" in guidance and printed not in guidance


def test_metric_protection_does_not_consume_conditions_scores_or_email():
    source = "With a small batch, R@1, R@5 improve by 18–25% over BT, unlike R@10."
    marked, markers = protect(source)
    assert "improve by" in marked and "over" in marked and "unlike" in marked
    assert list(markers.values()) == ["R@1, R@5", "18–25%", "BT", "R@10"]
    assert restore(marked, markers) == source
    from scisvc.text_shape import METRIC_AT

    for address in ("abc@k.ac.uk", "abc@1.org", "https://host.org/path/R@10", "a@34b"):
        assert not METRIC_AT.search(address)
    styled = "Test Pr<style id='4'>ecision</style>@10, R@10 here."
    masked, markers = protect(styled)
    assert masked == "Test [[V1]] here."
    assert restore(masked, markers) == styled


def test_narrative_citation_keeps_its_author_and_year_across_a_tight_style_boundary():
    for value in (
        "Rivers et al.(2024b)",
        "Rivers et al. (2024b)",
        "<style id='1'>Rivers et al.</style><style id='3'>(2024b)</style>",
    ):
        source = f"We follow {value} and train jointly."
        masked, markers = protect(source)
        assert masked == "We follow [[V1]] and train jointly."
        assert restore(masked, markers) == source
    masked, markers = protect("The function evaluates At(2019) as an input.")
    assert "At(" in masked and "2019" in markers.values()


def test_mathematical_group_needs_both_operator_edges_and_a_printed_operand():
    source = "For {v1}({v2}){v3} we compute the slope."
    values = {"{v1}": "f(x) ≈", "{v2}": "b − a", "{v3}": "/h"}
    text, markers = protect(source, formulas=values)
    assert list(markers.values()) == ["{v1}({v2}){v3}"]
    assert restore(text, markers) == source

    for changed in (
        {},
        {**values, "{v2}": ""},
        {**values, "{v1}": "Smith"},
        {**values, "{v3}": "(2022)"},
        {"{v1}": "a", "{v2}": "1", "{v3}": "b"},
    ):
        text, markers = protect(source, formulas=changed)
        assert "(" in text and ")" in text
        assert restore(text, markers) == source
