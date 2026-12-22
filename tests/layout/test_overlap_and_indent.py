from scisvc.translation.geometry import (
    dedupe_plain_text_boxes,
    snap_edges,
)
from scisvc.translation.line_groups import structured_row_bands


def test_snap_edges_recovers_hanging_indent_entry_and_identifier():
    # Adam bibliography geometry: entry box left edge at the
    # continuation margin (107.8) cuts "Kingma," (105.0-135.3); the
    # right edge cuts "arXiv:1206.1106," (428.8-490.3). Both edges
    # snap to the word boundary; untouched edges stay put.
    words = [
        (105.0, 569.8, 135.3, 580.3, "Kingma,", 19, 0, 0),
        (114.7, 580.0, 200.0, 590.0, "continuation", 19, 1, 0),
        (428.8, 171.2, 490.3, 181.7, "arXiv:1206.1106,", 5, 0, 0),
    ]
    left, right = snap_edges((107.8, 565.0, 492.5, 595.0), words, [], 595.0)
    assert left == 104.5
    assert right == 492.5
    left, right = snap_edges((102.4, 165.0, 470.0, 190.0), words, [], 595.0)
    assert left == 102.4
    assert right == 490.8


def test_snap_edges_ignores_neighbour_tip_far_word_and_other_row():
    box = (317.0, 279.0, 446.0, 292.0)
    words = [
        # Neighbouring column word tipping 3pt across the edge: less
        # than a third inside, never captured.
        (260.0, 282.0, 320.0, 291.0, "prediction", 0, 0, 0),
        # A word on another row does not move this box's edge.
        (300.0, 320.0, 340.0, 330.0, "elsewhere", 1, 0, 0),
        # Expansion beyond the cap is not an edge correction.
        (280.0, 282.0, 340.0, 291.0, "wideword", 2, 0, 0),
    ]
    assert snap_edges(box, words, [], 612.0) == (317.0, 446.0)
    # No words, no correction.
    assert snap_edges(box, [], [], 612.0) == (317.0, 446.0)


def test_snap_edges_stops_at_column_gutter_midpoint():
    # Even a qualifying cut word cannot pull the edge past the
    # midpoint toward a disjoint neighbouring text box.
    words = [(295.0, 102.0, 335.0, 112.0, "crossing", 0, 0, 0)]
    left, right = snap_edges(
        (317.0, 100.0, 446.0, 114.0), words, [(52.0, 100.0, 296.0, 114.0)], 612.0
    )
    assert left == (296.0 + 317.0) / 2
    assert right == 446.0


def _dedupe_entries(*specs):
    return [(bounds, conf) for bounds, conf in specs]


def test_dedupe_deletes_container_when_entries_cover_its_words():
    # Bibliography page shape: whole-region box plus one box per
    # entry covering the region's words between them.
    entries = _dedupe_entries(
        ((102.0, 332.0, 494.0, 751.0), 0.48),
        ((104.0, 336.0, 491.0, 450.0), 0.65),
        ((104.0, 457.0, 491.0, 620.0), 0.62),
        ((104.0, 624.0, 491.0, 748.0), 0.58),
    )
    words = [
        (110.0, 340.0, 160.0, 350.0, "Amari,", 0, 0, 0),
        (110.0, 500.0, 160.0, 510.0, "Hinton,", 1, 0, 0),
        (110.0, 700.0, 160.0, 710.0, "Pascanu,", 2, 0, 0),
    ]
    assert dedupe_plain_text_boxes(entries, words) == [1, 2, 3]


def test_dedupe_deletes_contained_boxes_when_coverage_is_partial():
    # Region box plus a few entry boxes: the entries cover only part
    # of the words, so they would only steal glyphs (the identifier
    # dot) from the region paragraph.
    entries = _dedupe_entries(
        ((102.0, 114.0, 492.0, 356.0), 0.74),
        ((102.0, 144.0, 490.0, 165.0), 0.38),
        ((102.0, 170.0, 490.0, 191.0), 0.31),
    )
    words = [
        (110.0, 150.0, 160.0, 160.0, "Roux,", 0, 0, 0),
        (428.0, 171.0, 490.0, 181.0, "arXiv:1206.1106,", 1, 0, 0),
        (110.0, 240.0, 160.0, 250.0, "Schaul,", 2, 0, 0),
        (110.0, 320.0, 160.0, 330.0, "Zeiler,", 3, 0, 0),
    ]
    assert dedupe_plain_text_boxes(entries, words) == [0]


def test_dedupe_keeps_single_inset_and_disjoint_boxes():
    entries = _dedupe_entries(
        ((100.0, 100.0, 490.0, 300.0), 0.95),
        ((120.0, 120.0, 200.0, 140.0), 0.40),
        ((100.0, 320.0, 490.0, 500.0), 0.96),
    )
    assert dedupe_plain_text_boxes(entries, []) == [0, 1, 2]


def test_dedupe_near_duplicate_keeps_higher_confidence():
    entries = _dedupe_entries(
        ((104.5, 728.2, 491.3, 748.3), 0.408),
        ((103.2, 728.2, 490.8, 748.3), 0.333),
        ((104.5, 624.9, 490.8, 665.5), 0.585),
    )
    assert dedupe_plain_text_boxes(entries, []) == [0, 2]


def _hanging_entry_lines():
    lines = []
    baseline = 130.0
    for entry in range(5):
        lines.append(
            (
                105.0,
                baseline - 9.0,
                490.0,
                baseline + 2.0,
                f"Author{entry}, A. A reference entry title here.",
                baseline,
                0.0,
            )
        )
        lines.append(
            (114.7, baseline + 0.7, 300.0, baseline + 11.7, "Venue, 2012.", baseline + 9.7, 0.0)
        )
        baseline += 27.0
    return lines


def test_hanging_indent_entries_split_into_entry_bands():
    bands = structured_row_bands((102.0, 114.0, 492.0, 356.0), _hanging_entry_lines())
    assert bands is not None
    assert len(bands) == 5
    # Bands tile the original box.
    assert bands[0][1] == 114.0
    assert bands[-1][3] == 356.0
    for upper, lower in zip(bands, bands[1:], strict=False):
        assert upper[3] == lower[1]


def test_body_prose_paragraph_is_not_hanging_indent_bands():
    # First-line indent is the opposite pattern; uniform margin with
    # no entry gaps is ordinary prose. Neither splits.
    lines = [
        (114.7, 110.0, 490.0, 121.0, "First line of a body paragraph here.", 119.0, 0.0),
    ] + [
        (
            105.0,
            120.0 + 10.6 * index,
            490.0,
            131.0 + 10.6 * index,
            "Continuation of the same body paragraph text.",
            129.6 + 10.6 * index,
            0.0,
        )
        for index in range(8)
    ]
    assert structured_row_bands((102.0, 104.0, 492.0, 220.0), lines) is None
