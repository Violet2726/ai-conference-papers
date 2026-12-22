from types import SimpleNamespace

from scisvc.translation.diagram import add_panel, prose_panels


def test_only_connected_sentences_become_editable_diagram_panels():
    lines = [
        ((300, 20, 368, 32), "Regression comparison"),
        ((14, 22, 190, 32), "The model receives a list of"),
        ((14, 33, 186, 43), "documents and it ranks the results."),
        ((14, 86, 194, 96), "Loss per batch"),
        ((14, 97, 196, 107), "Accuracy per class"),
    ]
    assert list(prose_panels(lines)) == [[13.6, 21.6, 190.4, 43.4]]
    assert not list(prose_panels([lines[1], (lines[2][0], "new labels per batch")]))
    assert not list(prose_panels([(r, "• " + t) for r, t in lines]))


def test_panels_respect_existing_text_regions_and_leave_the_original_figure():
    parent = SimpleNamespace(cls=1, xyxy=[4, 2, 206, 175])
    result = SimpleNamespace(names={1: "figure", 3: "plain text"}, boxes=[parent])
    text_bounds = [[14, 6, 160, 17]]
    add_panel(result, [20, 7, 101, 39], parent, text_bounds)
    assert len(result.boxes) == 1
    add_panel(result, [20, 31, 101, 69], parent, text_bounds)
    add_panel(result, [21, 34, 103, 70], parent, text_bounds)
    assert [b.cls for b in result.boxes] == [1, 3]
    assert parent.xyxy == [4, 2, 206, 175]
