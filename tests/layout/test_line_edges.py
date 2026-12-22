"""Geometry checks independent of the detector output used for development."""

from types import SimpleNamespace

import pytest

from scisvc.translation.layout import align_text_boxes
from scisvc.translation.line_edges import expand_prose, prose_lines


def _words(text="The validation set has many records across varied study settings."):
    return [
        (65 + 36 * i, 91, 98 + 36 * i, 103, word, 0, 0, i) for i, word in enumerate(text.split())
    ]


@pytest.mark.parametrize("start", [90, 103, 138])
def test_continuous_prose_owns_clipped_or_entirely_omitted_first_words(start):
    words = _words()
    assert expand_prose((start, 89, 430, 104), list(prose_lines(words)), []) == (64.5, 430)


def test_trailing_word_with_terminal_punctuation():
    assert expand_prose((60, 89, 389, 104), list(prose_lines(_words())), []) == (60, 422.5)


def test_preserve_formula_label_and_figure_obstacle():
    for lead in ("[5]", "1.", "m=2", "α₁"):
        words = _words(f"{lead} validation set has many records across varied study settings.")
        assert expand_prose((101, 89, 430, 104), list(prose_lines(words)), []) == (101, 430)
    assert expand_prose((101, 89, 430, 104), list(prose_lines(_words())), [(62, 90, 99, 105)]) == (
        101,
        430,
    )


def test_row_break_and_horizontal_gap_end_the_evidence():
    for gap in (True, False):
        words = _words()
        words[0] = (25, 91, 59, 103, "The", 0, 0, 0) if gap else (65, 91, 98, 103, "The", 0, 1, 0)
        assert expand_prose((101, 89, 430, 104), list(prose_lines(words)), []) == (101, 430)
    assert expand_prose((101, 54, 430, 70), list(prose_lines(_words())), []) == (101, 430)
    assert expand_prose((225, 89, 430, 104), list(prose_lines(_words())), []) == (225, 430)


def test_overlapping_detection_discarded_even_if_page_only_contains_two_regions():
    boxes = [
        SimpleNamespace(cls=1, conf=0.7, xyxy=[65, 91, 424, 103]),
        SimpleNamespace(cls=1, conf=0.5, xyxy=[68, 91, 424, 103]),
    ]
    result = SimpleNamespace(boxes=boxes, names={1: "plain text"})
    align_text_boxes(result, _words(), {1}, 612)
    assert result.boxes == [boxes[0]]
