"""Marker identity and count hold across fields, rows and literal source syntax."""

import json

import pytest

from scisvc.errors import ServiceError
from scisvc.protection import protect, restore
from scisvc.provider.summary import translate_summary
from scisvc.translation.pieces import _clause_pieces, _split_dense_piece, sentence_frames
from scisvc.translation.routing import plan_batch
from tests.translation.support import _translator_with_completion


@pytest.mark.parametrize(
    "source",
    [
        "22 + [[V1]] and [[V1]]",
        "The two original tags [[V2]] and [[V1]] refer to different samples.",
        "[[V1]][[V1]][[V9]] 18 ms.",
        "We feed “A photo of a {label} with [[V2]].” to the system.",
        "See https://example.org/[[V4]]/study5 for the generated inputs.",
        "Let $x_{[[V1]]}=2$.",
    ],
)
def test_original_marker_shapes_are_values_and_do_not_expand_recursively(source):
    protected, markers = protect(source)
    assert restore(protected, markers) == source
    assert all(len(value) > 0 for value in markers.values())


@pytest.mark.parametrize(
    ("output", "field"),
    [
        ("温度为[[V1]]", "missing_marker_count"),
        ("[[V1]] [[V2]] [[V1]]", "duplicated_marker_count"),
        ("[[V2]] 和 [[V1]] 以及 [[V999]]", "unexpected_marker_count"),
    ],
)
def test_rejects_missing_extra_and_duplicate_values(output, field):
    _, markers = protect("We use 64 samples across 13 regions.")
    with pytest.raises(ServiceError) as exc:
        restore(output, markers)
    assert exc.value.code == "PROTECTED_CONTENT_MISMATCH"
    assert exc.value.details[field] == 1


async def test_one_summary_reserves_distinct_title_and_abstract_slots():
    calls = []

    class MixedFields:
        async def complete(self, messages, request_kind, json_mode=False):
            calls.append(request_kind)
            text = messages[1]["content"]
            if request_kind == "title_abstract":
                payload = json.loads(text)
                assert payload["title"] == "Results from [[V1]] trials"
                assert payload["abstract"] == "We collected [[V2]] measurements."
                return json.dumps(
                    {
                        "title": "来自 [[V2]] 次试验的结果",
                        "abstract": "我们收集了 [[V1]] 项测量值。",
                    }
                ), None
            assert "Results from [[V1]] trials" in text and "[[V2]]" not in text
            return "来自 [[V2]] 次试验的结果", None

    with pytest.raises(ServiceError) as exc:
        await translate_summary(
            MixedFields(), "Results from 30 trials", "We collected 53 measurements."
        )
    assert exc.value.code == "PROTECTED_CONTENT_MISMATCH"
    assert calls == ["title_abstract", "title_abstract_repair"]


def test_nonsequential_row_ids_and_duplicate_source_do_not_share_slots(monkeypatch):
    session = _translator_with_completion(monkeypatch, None)
    rows = [
        dict(id=7, input="We compare 12 samples across the control groups."),
        dict(id=2, input="The final evaluation includes 42 independent trials."),
        dict(id=9, input="We compare 12 samples across the control groups."),
    ]
    plan = plan_batch(session, rows)
    assert plan.marker_maps == {7: {"[[V1]]": "12"}, 2: {"[[V2]]": "42"}}
    assert plan.duplicate_of == {9: 7}
    with pytest.raises(ServiceError):
        restore(plan.protected_inputs[7], plan.marker_maps[2])


def test_clause_split_is_independent_of_slot_number_length():
    source = (
        "We compare 7 models and 9 methods, then measure the precision, "
        "and repeat once on a separate sample."
    )
    results = []
    for start in (1, 999999):
        protected, markers = protect(source, start=start)
        parts = _clause_pieces(protected, markers)
        assert len(parts) == 2
        results.append([restore(p, {k: v for k, v in markers.items() if k in p}) for p in parts])
    assert results[0] == results[1]


def test_repair_keeps_a_short_heading_with_its_sentence_and_groups_with_their_examples():
    heading = "<style id='1'>Score ABC. </style>"
    example = "(<style id='2'>e.g.</style>, news, fiction, and comments)"
    first = f"{heading} We use {example} to train the scorer."
    second = "We publish the parameters and the full evaluation."
    protected, markers = protect(f"{first} {second}")
    frames = sentence_frames(protected, markers)
    assert [restore(p, {k: v for k, v in markers.items() if k in p}) for _, p, _ in frames] == [
        first,
        second,
    ]


@pytest.mark.parametrize(
    "group",
    ["(science, [news, reviews], fiction)", "“train, test, report”", '"small, medium, large"'],
)
def test_clause_repair_never_selects_a_delimiter_inside_a_group(group):
    source = f"We compare items in {group} using random samples from several disjoint regions."
    assert _clause_pieces(source, {}) == []
    dense = source + " We use the same training procedure" * 12 + ", then release the model."
    parts = _split_dense_piece(dense)
    assert len(parts) == 2
    assert group in parts[0]
    assert " ".join(parts) == dense


def test_dense_prose_without_slots_is_balanced_by_words():
    source = ", ".join(["another observation"] * 36)
    parts = _split_dense_piece(source)
    assert " ".join(parts) == source
    assert 2 <= len(parts) <= 4
    assert max(map(len, parts)) <= 320
