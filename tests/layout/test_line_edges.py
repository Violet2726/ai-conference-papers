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


@pytest.mark.parametrize("label", ["title", "figure_caption", "table_caption"])
def test_a_clipped_text_box_uses_the_whole_printed_line(label):
    words = _words("Scaling: Cost–Benefit Analysis of Deep Neural Networks at Large Scale")
    heading = SimpleNamespace(cls=0, xyxy=[122, 89, 430, 104])
    result = SimpleNamespace(names={0: label}, boxes=[heading])
    align_text_boxes(result, words, {0}, 612)
    assert heading.xyxy == [64.5, 89, 430, 104]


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


@pytest.mark.parametrize("label", ["plain text", "abandon"])
def test_nested_single_line_does_not_bisect_first_word(label):
    boxes = [
        SimpleNamespace(cls=1, conf=0.69, xyxy=[65, 91, 424, 103]),
        SimpleNamespace(cls=1, conf=0.72, xyxy=[111, 91, 424, 103]),
    ]
    result = SimpleNamespace(boxes=boxes, names={1: label})
    align_text_boxes(result, _words(), {1} if label == "plain text" else set(), 612)
    assert len(result.boxes) == 1
    assert result.boxes[0].xyxy[0] <= 65


def test_margin_numbers_keep_distinct_prose_detections():
    from scisvc.translation.geometry import dedupe_text_boxes

    entries = [((45, 80, 430, 240), 0.35), ((65, 90, 425, 105), 0.9), ((65, 165, 424, 185), 0.8)]
    words = _words() + [(x, y + 80, r, b + 80, t, 1, i, j) for x, y, r, b, t, _, i, j in _words()]
    counters = [(45, 90 + 20 * i, 54, 99 + 20 * i, str(i + 71), i + 3, 0, 0) for i in range(7)]
    assert dedupe_text_boxes(entries, words + counters) == [1, 2]
    broken = [(*w[:4], str(2 * i + 71), *w[5:]) for i, w in enumerate(counters)]
    assert dedupe_text_boxes(entries, words + broken) == [0]


def test_redundant_full_page_box_cannot_block_recovery_at_line_start():
    words = _words() + [(x, y + 80, r, b + 80, t, 1, i, j) for x, y, r, b, t, _, i, j in _words()]
    boxes = [
        SimpleNamespace(cls=1, conf=0.5, xyxy=[40, 85, 430, 190]),
        SimpleNamespace(cls=1, conf=0.8, xyxy=[91, 90, 426, 106]),
        SimpleNamespace(cls=1, conf=0.8, xyxy=[65, 165, 426, 185]),
    ]
    result = SimpleNamespace(boxes=boxes, names={1: "plain text"})
    align_text_boxes(result, words, {1}, 612)
    assert len(result.boxes) == 2
    assert result.boxes[0].xyxy[0] <= 65


@pytest.mark.parametrize("has_next", [False, True])
def test_boundary_crossing_requires_proven_neighbour_ownership(has_next):
    from scisvc.translation.formula_boxes import separate_formulas

    def box(y1, y2):
        return SimpleNamespace(cls=1, xyxy=[40, y1, 390, y2])

    boxes = [box(101, 168)]
    if has_next:
        boxes.append(box(160, 176))
    result = SimpleNamespace(boxes=boxes, names={0: "isolate_formula", 1: "plain text"})
    blocks = [
        (40, 101, 390, 115, "We repeat the study with more examples.", 0, 0),
        (40, 131, 390, 145, "All participants completed the assessment.", 1, 0),
        (40, 160, 390, 175, "An independent estimate was also available.", 2, 0),
    ]
    words = [(x, t, x + 38, b, text.split()[0], i, 0, 0) for x, t, _, b, text, i, _ in blocks]
    separate_formulas(result, blocks, words, {1})
    if has_next:
        assert len(result.boxes) == 3
        assert all(result.boxes[i].xyxy[3] < result.boxes[i + 1].xyxy[1] for i in (0, 1))
    else:
        assert [b.xyxy for b in result.boxes] == [[40, 101, 390, 168]]


def test_padded_heading_cannot_claim_adjacent_prose():
    from scisvc.translation.geometry import engine_bounds, fit_headings

    prose = [[38, 60, 255, 100], [38, 114, 255, 156]]

    def line(box, c, baseline, size):
        return [({"bbox": box, "c": c, "origin": (box[0], baseline)}, {"size": size})]

    lines = [
        line((164, 91, 166, 100.8), ".", 100, 10),
        line((40, 102, 122, 112), "E", 112, 10),
        # The visible ink leaves a gap, the engine's em box overlaps.
        line((40, 117, 46, 126), "t", 124.4, 10),
    ]
    title = [39, 100.5, 168, 114.1]
    _, top, _, bottom = engine_bounds(fit_headings(title, prose, lines))
    assert 100.8 <= top <= 102
    assert 112 <= bottom <= 114.4
    assert fit_headings(title, [], lines) == title


def test_formula_detection_covering_a_full_sentence_with_tall_math_glyphs():
    from scisvc.translation.formula_boxes import separate_formulas

    sentence = "X is independent of all observations."
    words = [
        (40 + 35 * i, 80, 70 + 35 * i, 98 if not i else 90, t, 0, 0, i)
        for i, t in enumerate(sentence.split())
    ]
    block = (40, 80, 245, 98, sentence, 0, 0)
    text = SimpleNamespace(cls=1, xyxy=[38, 77, 248, 92])
    formula = SimpleNamespace(cls=2, xyxy=[39, 78, 246, 92])
    result = SimpleNamespace(boxes=[text, formula], names={1: "plain text", 2: "isolate_formula"})
    separate_formulas(result, [block], words, {1})
    assert result.boxes == [text]
    assert text.xyxy == [38, 77, 248, 92]


def test_a_numbered_reference_needs_its_noun_and_body_continuation():
    bounds = (138, 89, 430, 104)
    for start, want in (
        ("Section K.2 shows", 64.5),
        ("Case K.2 shows", 138),
        ("Section K.2: Results", 138),
    ):
        words = _words(start + " the effect of data on the model.")
        assert expand_prose(bounds, list(prose_lines(words)), [])[0] == want
        assert expand_prose(bounds, list(prose_lines(words)), [(63, 88, 120, 110)])[0] == 138


def test_numeric_reference_and_last_word_belong_to_the_same_sentence():
    words = _words("Figure 27 shows the results for other tasks.")
    bounds = (150, 89, 332, 104)
    assert expand_prose(bounds, list(prose_lines(words)), []) == (64.5, 350.5)
    for text in ("Module 27 shows", "Figure 27 Results", "Figure 27: Results"):
        words = _words(text + " the results for other tasks.")
        assert expand_prose(bounds, list(prose_lines(words)), [])[0] == bounds[0]
