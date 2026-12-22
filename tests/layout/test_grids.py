"""Protect rows of measurements and keep their descriptive captions editable."""

from types import SimpleNamespace

from scisvc.translation.grids import align_tables, caption_bounds, numeric_grid

BOUNDS = [0, 0, 210, 60]


def cells():
    return [
        (x, y, x + 26, y + 8, text)
        for y in (5, 24)
        for x, text in zip(
            (0, 40, 80, 120, 160), ("Head", "0.52", "88.2%", "5†", "−1.2"), strict=True
        )
    ]


def test_grid_requires_numeric_density_and_aligned_rows_inside_the_detector_box():
    assert numeric_grid(BOUNDS, cells())
    assert not numeric_grid([0, 0, 210, 22], cells())
    assert not numeric_grid(BOUNDS, cells() + [(4, 5, 35, 11, "word")] * 16)
    column = [(10, y, 30, y + 2, "17") for y in range(0, 60, 5)]
    assert not numeric_grid(BOUNDS, column)


def test_caption_expands_only_with_unambiguous_source_evidence():
    caption = [52, 68, 125, 85]
    first = (9, 71, 206, 84, "Table 3: Test set scores")
    assert caption_bounds(caption, [first]) == [9, 68, 206, 85]
    assert caption_bounds(caption, [first, (30, 70, 111, 83, "Fig. 3: Runs")]) == caption
    assert caption_bounds(caption, [(36, 70, 182, 83, "Table rows are aligned.")]) == caption
    assert caption_bounds(caption, [(30, 78, 207, 98, "Table 7: Far below")]) == caption


def test_grid_is_graphic_and_the_caption_remains_separate():
    table = SimpleNamespace(xyxy=BOUNDS.copy(), cls=1)
    text = SimpleNamespace(xyxy=BOUNDS.copy(), cls=2)
    caption = SimpleNamespace(xyxy=[44, 70, 180, 90], cls=3)
    layout = SimpleNamespace(
        names={0: "figure", 1: "table", 2: "plain text", 3: "table_caption"},
        boxes=[table, text, caption],
    )
    align_tables(layout, cells(), [(10, 70, 202, 90, "Table II. Comparison")])
    assert table.cls == 0 and table.xyxy == BOUNDS
    assert text.cls == 2 and text.xyxy == BOUNDS
    assert caption.cls == 3 and caption.xyxy == [10, 70, 202, 90]
