from types import SimpleNamespace

from scisvc.classification.figures import is_sentence_shaped_row
from scisvc.translation.diagram import add_panel, prose_panels


def test_only_connected_sentences_become_editable_diagram_panels():
    lines = [
        ((300, 20, 368, 32), "Regression comparison"),
        ((14, 22, 190, 32), "The model receives a list of"),
        ((14, 33, 186, 43), "documents and it ranks the results."),
        ((14, 86, 194, 96), "Loss per batch"),
        ((14, 97, 196, 107), "Accuracy per class"),
    ]
    assert list(prose_panels(lines)) == [("plain text", [13.6, 21.6, 190.4, 43.4])]
    assert not list(prose_panels([lines[1], (lines[2][0], "new labels per batch")]))
    assert not list(prose_panels([(r, "• " + t) for r, t in lines]))


def test_panels_respect_existing_text_regions_and_leave_the_original_figure():
    parent = SimpleNamespace(cls=1, xyxy=[4, 2, 206, 175])
    result = SimpleNamespace(names={1: "figure", 3: "plain text"}, boxes=[parent])
    text_bounds = [[14, 6, 160, 17]]
    add_panel(result, [20, 7, 101, 39], parent, text_bounds, "plain text")
    assert len(result.boxes) == 1
    add_panel(result, [20, 31, 101, 69], parent, text_bounds, "plain text")
    add_panel(result, [21, 34, 103, 70], parent, text_bounds, "plain text")
    assert [b.cls for b in result.boxes] == [1, 3]
    assert parent.xyxy == [4, 2, 206, 175]


def test_wrapped_caption_owns_its_continuation_but_not_the_following_panel():
    lines = [
        ((12, 35, 123, 43), "(a) Estimated average re-"),
        ((12, 45, 55, 53), "ward."),
        ((12, 55, 105, 63), "(b) Cumulative loss."),
    ]
    assert list(prose_panels(lines)) == [
        ("figure_caption", [11.6, 34.6, 123.4, 53.4]),
        ("figure_caption", [11.6, 54.6, 105.4, 63.4]),
    ]
    assert not list(prose_panels([(lines[0][0], "(a) Accuracy")]))


def test_justified_panel_heading_can_span_several_runs_on_one_baseline():
    parts = [
        ((11, 22, 23, 30), "(b)"),
        ((32, 22, 55, 30), "Mean"),
        ((65, 22, 110, 30), "retrieval"),
        ((11, 32, 49, 40), "error."),
    ]
    assert list(prose_panels(parts)) == [
        ("figure_caption", [10.6, 21.6, 110.4, 40.4]),
    ]
    assert not list(prose_panels([parts[0], ((60, 22, 111, 30), "Mean error.")]))


def test_a_short_sentence_is_not_an_axis_title():
    assert is_sentence_shaped_row("Begin with the distribution of labels.")
    for label in (
        "Distribution of train and test labels",
        "Vs. other methods.",
        "Upper and lower estimates",
    ):
        assert not is_sentence_shaped_row(label)


def test_emphasized_rows_split_only_inside_an_explanatory_panel():
    lines = [
        ((11, 12, 94, 21), "Query"),
        ((11, 23, 158, 32), "How many examples are in the dataset?"),
        ((11, 34, 165, 43), "Reasoning and"),
        ((11, 45, 139, 54), "answer"),
        ((11, 56, 132, 65), "We add both groups."),
    ]
    headings = {lines[i][0] for i in (0, 2, 3)}
    assert [(label, box[1], box[3]) for label, box in prose_panels(lines, headings)] == [
        ("title", 11.6, 21.4),
        ("plain text", 22.6, 32.4),
        ("title", 33.6, 54.4),
        ("plain text", 55.6, 65.4),
    ]
    assert not list(prose_panels(lines[2:4], headings))
