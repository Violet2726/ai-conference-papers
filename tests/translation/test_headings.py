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
    from tests.translation.support import (
        _batch_context,
        _batch_prompt,
        _batch_texts,
        _translator_with_completion,
    )

    observed = []

    def completion(messages, **kwargs):
        observed.append(messages)
        return json.dumps({14: "超出平均情况"})

    translator = _translator_with_completion(monkeypatch, completion)
    translator.heading_contexts = context()
    result = translator.do_llm_translate(_batch_prompt(ROWS), {"request_json_mode": True})
    assert json.loads(result) == [dict(id=14, output="超出平均情况")]
    assert len(observed) == 1
    system, user = observed[0]
    assert LEAD not in system["content"] and LEAD in user["content"]
    assert _batch_texts(user["content"]) == {14: TITLE}
    assert _batch_context(user["content"])[14]["layout_label"] == "title"


def test_detached_section_labels_keep_their_source_position():
    import pymupdf

    from scisvc.translation.geometry import heading_number

    bounds = (50, 10, 300, 30)
    first = (50, 11, 60, 23, "A", 0, 0, 0)
    body = (72, 11, 110, 23, "Methods", 0, 1, 0)
    assert heading_number(bounds, [first, body]) == [51, 12, 59, 22]
    assert heading_number(bounds, [(*first[:4], "3.1", 0, 0, 0), body]) == [51, 12, 59, 22]
    assert not heading_number(bounds, [first, (63, 11, 110, 23, "Study", 0, 0, 1)])
    assert not heading_number(bounds, [first, (75, 23, 110, 35, "Study", 0, 1, 0)])

    bold = {"flags": pymupdf.TEXT_FONT_BOLD}
    label = ({"origin": (51, 19), "c": "A"}, bold)
    word = ({"origin": (73, 19), "c": "M"}, bold)
    assert heading_number(bounds, [first, body], prose_lines=[[label], [word]]) == [51, 12, 59, 22]
    assert not heading_number(
        bounds, [first, body], prose_lines=[[label], [(word[0], {"flags": 0})]]
    )
    assert not heading_number(bounds, [first, body], prose_lines=[[word]])
