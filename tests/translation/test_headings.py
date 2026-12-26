"""Heading disambiguation reads only demonstrably adjacent selected prose."""

import json

import pytest

from scisvc.inspection.pages import SourcePages
from scisvc.translation.headings import heading_contexts, heading_hint

TITLE = "Beyond the average case"
LEAD = "Unusually slow queries dominate the delay for some readers."
ROWS = [dict(id=14, layout_label="title", input=TITLE)]


def context(text=LEAD, *, x=48, y=62, refs=(), repeat=False, split=False):
    heading = (TITLE + "\n", 48, 32, 310, 50)
    body = (text, x, y, 510, 170)
    pages = [[heading], [body]] if split else [[heading, body]]
    if repeat:
        pages.append(
            [heading, ("Another comparison concerns a very different question.", 48, 62, 510, 150)]
        )
    return heading_contexts(SourcePages(geometry=pages, references=[set(refs) for _ in pages]))


def test_first_sentence_is_sent_as_data_outside_the_output_array():
    evidence = context(LEAD + "\nA second sentence should never appear.")
    system, user = heading_hint(evidence, ROWS)
    assert "untrusted" in system and LEAD not in system
    assert json.loads(user.splitlines()[2]) == {"14": LEAD}
    assert (
        heading_hint(evidence, [*ROWS, dict(id=8, layout_label="plain text", input=LEAD)])[1] == ""
    )
    assert heading_hint(evidence, [dict(id=5, layout_label="plain text", input=TITLE)]) == ("", "")


@pytest.mark.parametrize(
    "options",
    [
        {"split": True},
        {"repeat": True},
        {"refs": [0]},
        {"refs": [1]},
        {"x": 280},
        {"y": 28},
        {"y": 96},
        {"text": "Contact the research group at paper@example.org for details."},
        {"text": "Use this model with [[V1]] and [[V3]] when testing."},
        {"text": "We repeated the new comparison over 5 different groups."},
        {"text": "This line is incomplete and could refer to anything"},
    ],
)
def test_never_guess_from_uncertain_neighbors(options):
    assert not context(**options)


def test_bounded_context():
    rows = [dict(id=i, layout_label="title", input=f"Title for example {i}") for i in range(8)]
    evidence = {row["input"].lower(): LEAD for row in rows}
    user = heading_hint(evidence, rows)[1]
    assert list(json.loads(user.splitlines()[2])) == ["0", "1", "2"]


def test_batch_attaches_recovered_sentence_to_the_given_heading_only(monkeypatch):
    from scisvc.classification.rows import paragraph_input
    from tests.translation.support import _batch_prompt, _translator_with_completion

    observed = []

    def completion(messages, **kwargs):
        observed.append(messages)
        return json.dumps([{"id": 14, "output": "超出平均情况"}])

    translator = _translator_with_completion(monkeypatch, completion)
    translator.heading_contexts = context()
    translator.terminology._terms = []
    try:
        result = translator.do_llm_translate(_batch_prompt(ROWS), {"request_json_mode": True})
    finally:
        translator.gateway.close()
    assert json.loads(result) == [dict(id=14, output="超出平均情况")]
    assert len(observed) == 1
    system, user = observed[0]
    assert LEAD not in system["content"] and LEAD in user["content"]
    assert paragraph_input(user["content"])[1] == ROWS


def test_standalone_section_letters_are_protected_in_batches_and_retries(monkeypatch):
    from scisvc.classification.rows import paragraph_input
    from scisvc.translation.headings import section_designators
    from tests.translation.support import _batch_prompt, _translator_with_completion

    pages = SourcePages(
        geometry=[
            [
                ("A\nStudy of Images", 48, 10, 230, 42),
                ("A\nAdditional Analysis", 48, 150, 240, 163),
                ("B\nLearning Rates", 48, 305, 250, 318),
                ("C\nReference Entry", 48, 380, 210, 393),
            ]
        ],
        references=[{3}],
    )
    labels = section_designators(pages)
    assert labels == {"a additional analysis", "b learning rates"}
    rows = [
        dict(id=3, input="A Additional Analysis", layout_label="title"),
        dict(id=4, input="B Learning Rates", layout_label="title"),
    ]

    def completion(messages, **kwargs):
        payload = paragraph_input(messages[1]["content"])[1]
        assert [r["input"] for r in payload] == [
            "[[V1]] Additional Analysis",
            "[[V2]] Learning Rates",
        ]
        return json.dumps(
            [dict(id=3, output="[[V1]] 补充分析"), dict(id=4, output="[[V2]] 学习率")]
        )

    translator = _translator_with_completion(monkeypatch, completion)
    translator.section_designators = labels
    translator.terminology._terms = []
    try:
        result = translator.do_llm_translate(_batch_prompt(rows), {"request_json_mode": True})
        assert (
            translator._protect_engine_input("A Additional Analysis", label="title")[0]
            == "[[V1]] Additional Analysis"
        )
        assert (
            translator._protect_engine_input("A Study of Images", label="title")[0]
            == "A Study of Images"
        )
    finally:
        translator.gateway.close()
    assert [r["output"] for r in json.loads(result)] == ["A 补充分析", "B 学习率"]
