from types import SimpleNamespace

import pymupdf

from scisvc.translation.layout import TextBoxLayoutModel
from scisvc.translation.line_groups import structured_row_bands


def test_enumerated_rows_split_into_per_item_bands():
    # Pseudocode steps merged into one plain-text box reflow as prose and
    # overprint retained formula glyphs; consecutive enumerated rows with
    # aligned left edges split into bands tiling the original box.
    lines = [
        (111.8, 101.1, 147.5, 110.2, "1: repeat"),
        (111.8, 111.2, 118.8, 120.2, "2:"),
        (127.7, 110.9, 171.1, 120.8, "x0 sample"),
        (111.8, 121.1, 224.8, 130.1, "3: draw t uniformly"),
        (111.8, 131.1, 233.5, 140.1, "4: update the parameters"),
        (127.7, 141.1, 200.0, 150.0, "with the gradient"),
    ]
    bands = structured_row_bands([111.3, 100.6, 234.0, 150.5], lines)
    assert bands is not None and len(bands) == 4
    assert bands[0][1] == 100.6 and bands[-1][3] == 150.5
    assert all(band[0] == 111.3 and band[2] == 234.0 for band in bands)
    assert all(upper[3] == lower[1] for upper, lower in zip(bands, bands[1:], strict=False))
    # The continuation row stays inside the last item's band.
    assert bands[-1][1] < 141.1


def test_line_structured_row_bands_reject_weak_evidence():
    bounds = [100.0, 100.0, 400.0, 160.0]

    def row(y, text, left=100.0):
        return (left, y, left + 180.0, y + 10.0, text)

    # Ordinary prose lines never split, even with numbers inside.
    prose = [
        row(100, "The rate is 1:2 in 3 cases"),
        row(112, "and 4:5 in others"),
        row(124, "as shown earlier."),
        row(136, "More prose follows here."),
    ]
    assert structured_row_bands(bounds, prose) is None
    # Non-consecutive markers are not a row structure.
    skipped = [row(100, "1: first"), row(112, "2: second"), row(124, "4: fourth")]
    assert structured_row_bands(bounds, skipped) is None
    # Fewer than three items stay merged.
    pair = [row(100, "1: first"), row(112, "2: second")]
    assert structured_row_bands(bounds, pair) is None
    # Ragged left edges (nested or accidental numbering) stay merged.
    ragged = [row(100, "1: first"), row(112, "2: second", left=130.0), row(124, "3: third")]
    assert structured_row_bands(bounds, ragged) is None
    # Prose before an aligned list stays separate from its first step.
    led = [
        row(100, "The steps are as follows."),
        row(112, "1: first"),
        row(124, "2: second"),
        row(136, "3: third"),
    ]
    split = structured_row_bands(bounds, led)
    assert split is not None and len(split) == 4
    assert split[0][3] == split[1][1] < 112


def test_enumerated_bands_absorb_leading_formula_fragments():
    # DDPM Algorithm 2 rows 4-6 reach the splitter as one box starting
    # at the tall formula row: fraction numerators and oversized
    # brackets extract as fragment rows above the "4:" baseline, so
    # the first marker is not the first row. The fragments belong to
    # item 4; without absorbing them the three rows stay one glued
    # paragraph, reflow wraps the formula tail onto the "5:" line,
    # and "5:"/"6:" merge into it. Geometry is the real page's.
    lines = [
        (311.8, 138.2, 318.7, 147.2, "4:", 145.0),
        (327.7, 138.0, 355.8, 148.0, "xt\u22121 =", 145.0),
        (364.8, 136.7, 368.4, 142.7, "1", 141.3),
        (359.5, 139.5, 373.1, 150.3, "\u221a\u03b1t", 148.1),
        (376.4, 134.5, 381.9, 143.5, "\x10", 135.1),
        (406.3, 136.5, 423.3, 143.5, "1\u2212\u03b1t", 141.2),
        (467.7, 138.0, 490.3, 147.3, "+ \u03c3tz", 145.0),
        (311.8, 151.1, 350.6, 160.2, "5: end for", 158.0),
        (311.8, 161.0, 359.3, 170.3, "6: return x0", 168.0),
    ]
    bands = structured_row_bands([311.3, 136.0, 490.8, 170.8], lines)
    assert bands is not None and len(bands) == 3
    assert bands[0][1] == 136.0 and bands[-1][3] == 170.8
    assert all(upper[3] == lower[1] for upper, lower in zip(bands, bands[1:], strict=False))
    # Each numbered row's baseline sits inside its own band.
    for band, baseline in zip(bands, (145.0, 158.0, 168.0), strict=True):
        assert band[1] < baseline < band[3]


def test_algorithm_body_splits_into_per_line_bands():
    # An unnumbered algorithm body in one plain-text box: Require
    # labels and control lines anchor the pseudocode reading, ragged
    # right edges distinguish it from justified prose, and each
    # visual row becomes its own band so instructions and
    # annotations translate in place instead of the whole body
    # being retained as one glued paragraph.
    texts = [
        "Require: α: Stepsize",
        "Require: β1, β2: Exponential decay rates for the moment estimates",
        "m0 ← 0 (Initialize moment vector)",
        "while θt not converged do",
        "gt ← gradient (Get gradients)",
        "end while",
        "return θt (Resulting parameters)",
    ]
    lines = [
        (110.0, 100.0 + index * 11.0, 110.0 + len(text) * 4.0, 109.0 + index * 11.0, text)
        for index, text in enumerate(texts)
    ]
    bands = structured_row_bands([108.0, 98.0, 420.0, 180.0], lines)
    assert bands is not None and len(bands) == len(texts)
    assert bands[0][1] == 98.0 and bands[-1][3] == 180.0
    assert all(upper[3] == lower[1] for upper, lower in zip(bands, bands[1:], strict=False))
    # Justified prose that merely mentions the same anchors is not
    # line-structured and stays one paragraph.
    prose_texts = [
        "We require: the stepsize decays while training proceeds and we",
        "return the final parameters when the loss has converged fully",
        "while noting that end while markers appear in the listing and",
        "the input: a minibatch. The output: probabilities for scoring.",
    ]
    prose = [
        (110.0, 100.0 + index * 11.0, 418.0, 109.0 + index * 11.0, text)
        for index, text in enumerate(prose_texts)
    ]
    assert structured_row_bands([108.0, 98.0, 420.0, 150.0], prose) is None


def test_row_band_boundary_keeps_hat_glyph_with_its_row():
    # Adam's algorithm rows sit on a 10.7pt pitch; the hat over the
    # next row's leading m reaches 7.5pt above its baseline (top at
    # 304.1 for the 311.6 baseline), while the row above keeps its
    # subscript anchors within 1.5pt below its 300.9 baseline. A
    # midway boundary (306.3) hands the hat to the row above, where
    # it becomes a trailing placeholder, defeats annotation
    # isolation, and the re-typeset row overprints its neighbours.
    # The boundary must sit below the subscript anchors and above
    # the hat top so each glyph stays in its own row's band.
    rows = [
        ("Require: α: Stepsize", 279.6),
        ("while θt not converged do", 290.3),
        ("vt ← β2 · vt−1 + (1 − β2) · g2t (Update biased second raw moment estimate)", 300.9),
        ("bmt ← mt/(1 − βt1) (Compute bias-corrected first moment estimate)", 311.6),
        ("bvt ← vt/(1 − βt2) (Compute bias-corrected second raw moment estimate)", 322.3),
        ("end while", 333.0),
    ]
    lines = [
        (124.3, baseline - 8.9, 124.3 + len(text) * 3.6, baseline + 3.2, text, baseline)
        for text, baseline in rows
    ]
    bands = structured_row_bands([103.2, 268.0, 489.3, 340.0], lines)
    assert bands is not None and len(bands) == len(rows)
    assert all(upper[3] == lower[1] for upper, lower in zip(bands, bands[1:], strict=False))
    boundary = bands[2][3]
    assert 300.9 + 1.5 < boundary < 304.1


def test_math_prose_stays_contiguous_until_the_glyph_pass_proves_a_wrap():
    lines = [
        "Assume parameters α and β are nonnegative and let ε > 0.",
        "Let the input θ ∈ R be arbitrary. Consider the sequence",
        "of observations in X × Y for all N ≥ 1.",
    ]
    rows = [
        (105.0, 100.0 + i * 11, 490.0, 109.0 + i * 11, text, 108.0 + i * 11)
        for i, text in enumerate(lines)
    ]
    assert structured_row_bands([102.0, 98.0, 494.0, 146.0], rows) is None


def test_layout_model_splits_enumerated_text_box_on_real_page():
    document = pymupdf.open()
    source_page = document.new_page(width=612.0, height=792.0)
    for index, text in enumerate(
        ["1: repeat", "2: sample the input", "3: update the model", "4: until done"]
    ):
        source_page.insert_text((111.8, 110.0 + index * 10.0), text, fontsize=9)
    source_page.insert_text((111.8, 200.0), "Ordinary prose stays one paragraph.", fontsize=10)

    class Box:
        def __init__(self, bounds, cls):
            self.xyxy = list(bounds)
            self.cls = cls

    class Result:
        names = {0: "plain text"}

        def __init__(self):
            self.boxes = [
                Box([111.3, 100.6, 300.0, 142.0], 0),
                Box([111.3, 190.0, 400.0, 205.0], 0),
            ]

    class Model:
        stride = 32

        def handle_document(self, pages, doc, config, save_debug):
            yield type("Page", (), {"page_number": 0})(), Result()

    class Document:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return source_page

    try:
        _page, result = next(
            TextBoxLayoutModel(Model()).handle_document([], Document(), None, False)
        )
    finally:
        document.close()

    assert len(result.boxes) == 5
    bands = [box.xyxy for box in result.boxes[:4]]
    assert bands[0][1] == 100.6 and bands[-1][3] == 142.0
    assert all(upper[3] == lower[1] for upper, lower in zip(bands, bands[1:], strict=False))
    assert result.boxes[4].xyxy == [111.3, 190.0, 400.0, 205.0]


def test_a_right_aligned_number_gutter_keeps_step_ten_separate():
    bounds = [100, 80, 400, 119]
    lines = [
        (113, 82, 350, 92, "8: select the next sample", 90, 120),
        (113, 94, 335, 104, "9: estimate the mean", 102, 120),
        (108.5, 106, 180, 116, "10: stop", 114, 120),
    ]
    assert len(structured_row_bands(bounds, lines)) == 3
    lines[-1] = (*lines[-1][:-1], 136)
    assert structured_row_bands(bounds, lines) is None
    lines[-1] = (*lines[-1][:-1], None)
    assert structured_row_bands(bounds, lines) is None


def test_numerator_above_a_numbered_step_stays_with_its_own_label():
    lines = [
        (113, 175.8, 120, 184.7, "8:", 182.6, 120),
        (140, 174.8, 229, 185.2, "for each row do", 182.6),
        (194, 185.5, 217, 192.5, "len(X)", 190.6),
        (113, 187.8, 120, 196.7, "9:", 194.6, 120),
        (155, 186.6, 190, 197.2, "c[j] ←", 194.6),
        (192, 192.5, 219, 200.1, "len(Cj)", 198),
        (108.5, 201, 120, 210, "10:", 207.8, 120),
    ]
    bands = structured_row_bands([107, 173, 410, 212], lines)
    assert len(bands) == 3
    assert 182.6 < bands[0][3] < 185.5
    assert bands[1][1] < 187.8 and bands[1][3] > 200.1


def test_stacked_assignments_freeze_only_the_math_and_leave_the_comment_for_translation():
    from scisvc.translation.structure import formula_region

    bounds = (50, 105, 340, 130)
    words = [
        (55, 110, 66, 120, "9:"),
        (76, 110, 98, 120, "x[j]"),
        (104, 110, 114, 120, "←"),
        (120, 105, 148, 114, "len(X)"),
        (118, 115, 150, 125, "len(Cj)"),
    ]
    bar = [(117, 151, 114.5)]
    assert formula_region(bounds, words, bar) == bounds[2]
    annotated = [*words, (165, 110, 250, 120, "▷ length of each segment")]
    assert 151 < formula_region(bounds, annotated, bar) < 165
    assert formula_region(bounds, words[:-1], bar) is None
    assert formula_region(bounds, words, [(117, 151, 145)]) is None
    assert formula_region(bounds, words[1:], bar) is None
    assert formula_region(bounds, [*words, (160, 110, 265, 120, "if x equals zero")], bar) is None


def test_wrapped_operator_is_separated_only_when_its_ink_overlaps_the_next_operand():
    bounds = [8, 14, 225, 58]
    lines = [
        (10, 14, 220, 24, "We can prove this as follows.", 23),
        (10, 25, 220, 36, "By the triangle inequality, 𝑝(𝑎, 𝑏) +", 34),
        (10, 35, 220, 46, "𝑝(𝑏, 𝑐) ≥ 𝑝(𝑎, 𝑐). Hence the", 45),
        (10, 47, 181, 57, "result follows.", 56),
    ]
    assert structured_row_bands(bounds, lines) == [(8, 14, 225, 36.75), (8, 36.75, 225, 58)]
    lines[1] = (*lines[1][:3], 34, lines[1][4], 34)
    assert structured_row_bands(bounds, lines) is None
    for ending in (
        "We studied the estimation of 𝑝.",
        "https://example.org/?i=",
        "The query includes <SLOT>",
    ):
        lines[1] = (10, 25, 220, 36, ending, 34)
        assert structured_row_bands(bounds, lines) is None


def test_printed_listing_preserves_code_and_comments_inside_a_paragraph_detection():
    from scisvc.translation.formula_boxes import glyph_lines
    from scisvc.translation.grids import GRID_LAYOUT
    from scisvc.translation.structure import assign_steps

    with pymupdf.open() as doc:
        page = doc.new_page(width=340, height=230)
        page.insert_text((35, 32), "Compute the weights as follows:", fontsize=10)
        page.insert_text(
            (35, 56),
            "weights = normalize(scores)\n# round after accumulation\nreturn_weights(weights)",
            fontname="cour",
            fontsize=10,
        )
        page.insert_text((35, 116), "Use a separate validation set.", fontsize=10)
        page.insert_text(
            (35, 143), "English source text\nTranslation target", fontname="cour", fontsize=10
        )
        result = SimpleNamespace(
            names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[31, 19, 285, 170])]
        )
        assign_steps(result, page.get_text("words"), [], list(glyph_lines(page, ink=True)))

        def owners(x, y):
            return [result.names[b.cls] for b in result.boxes if (x, y) in pymupdf.Rect(b.xyxy)]

        assert owners(52, 29) == owners(52, 112) == owners(52, 139) == ["plain text"]
        for y in [53, 66, 80]:
            assert owners(52, y) == [GRID_LAYOUT]


def test_algorithm_steps_follow_source_rules_across_a_merged_detector_box():
    from scisvc.classification.rows import fixed_label
    from scisvc.translation.formula_boxes import glyph_lines
    from scisvc.translation.geometry import horizontal_rules
    from scisvc.translation.grids import GRID_LAYOUT
    from scisvc.translation.structure import assign_steps

    # Two algorithms in one column. The same detector also contains a
    # prose reference below them. Preserve that text outside the rules.
    result = SimpleNamespace(
        names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[36, 18, 300, 237])]
    )
    with pymupdf.open() as doc:
        p = doc.new_page(width=340, height=260)
        for idx, top in enumerate((20, 117), start=1):
            for dy in (0, 17, 85):
                p.draw_line((36, top + dy), (300, top + dy), width=0.4)
            p.insert_text((36, top + 12), f"Algorithm {idx}: Estimate costs", fontsize=10)
            if idx == 1:
                p.insert_text((36, top + 30), "Input: A set of candidates", fontsize=10)
            else:
                p.insert_text((36, top + 30), "Input", fontsize=10, fontname="hebo")
                p.insert_text((65, top + 30), "A set of candidates", fontsize=10)
            for n, text in enumerate(
                ("for each candidate do", "loss := score(input)", "end for"), start=1
            ):
                y = top + 30 + 15 * n
                p.insert_text((37, y), f"{n}:", fontsize=8)
                p.insert_text((57, y), text, fontsize=10, fontname="cour" if n == 2 else "helv")
        p.insert_text((36, 223), "Algorithm 2 has a smaller memory footprint.", fontsize=10)
        assign_steps(
            result, p.get_text("words"), list(horizontal_rules(p)), list(glyph_lines(p, ink=True))
        )

    def regions(label):
        return [pymupdf.Rect(box.xyxy) for box in result.boxes if result.names[box.cls] == label]

    assert len(regions(GRID_LAYOUT)) == 2
    assert len(regions("list_item")) == 10
    assert all(r.x0 > 45 for r in regions("list_item") if r.y0 > 55 and r.y1 < 105)
    assert all(any((80, y) in rect for rect in regions("formula")) for y in (77, 174))
    assert any((80, 220) in rect for rect in regions("plain text"))
    assert fixed_label("end for", "list_item") == "结束循环"
    assert fixed_label("else", "plain text") is None


def test_margin_bullets_keep_wrapped_prose_attached():
    bounds = [100, 100, 300, 156]
    lines = [
        (100, 100, 106, 110, "•"),
        (115, 100, 290, 110, "Keep the first conclusion"),
        (115, 113, 268, 123, "and its supporting evidence."),
        (100, 126, 106, 136, "•"),
        (115, 126, 237, 136, "Report limitations."),
    ]
    first, second = structured_row_bands(bounds, lines)
    assert first[1] == 100 and second[3] == 156
    assert 118 < first[3] == second[1] < 131
    lines[3] = (154, 126, 160, 136, "•")
    assert structured_row_bands(bounds, lines) is None


def test_drawn_bullets_anchor_complete_wrapped_items_without_text_markers():
    from scisvc.translation.callouts import compact_fills
    from scisvc.translation.structure import split_structured_rows

    with pymupdf.open() as doc:
        p = doc.new_page()
        for y, text in [
            (110, "Report the confidence interval"),
            (123, "and the sample size."),
            (137, "Describe limitations."),
            (151, "State the assumptions"),
            (164, "for each model."),
        ]:
            p.insert_text((100, y), text, fontsize=10)
        for y in [110, 137, 151]:
            p.draw_rect((89, y - 5, 94, y - 2), color=None, fill=(0.25,))
        blocks, words = p.get_text("blocks"), p.get_text("words")
        fills = compact_fills(p.get_bboxlog())
        assert len(fills) == 3
        result = SimpleNamespace(
            names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[99, 98, 280, 168])]
        )
        split_structured_rows(result, p, blocks, words, [], fills)
        a, b, c = [box.xyxy for box in result.boxes]
        assert a[1] == 98 and c[3] == 168
        assert 123 < a[3] == b[1] < 134
        assert 137 < b[3] == c[1] < 148
        assert all(box.xyxy[0] == 99 and box.xyxy[2] == 280 for box in result.boxes)


def test_margin_artwork_needs_repeated_shape_and_distinct_text_baselines():
    bounds = [100, 100, 300, 144]
    lines = [
        (100, y, 270, y + 10, text)
        for y, text in [(100, "A result"), (114, "with details."), (128, "Its implications.")]
    ]
    first = (88, 103, 92, 107)
    second = (88, 131, 92, 135)
    assert len(structured_row_bands(bounds, lines, [first, second])) == 2
    for mark in [
        first,  # layered ink
        (88, 115, 92, 117),  # wrong height and vertical position
        (86, 131, 90, 135),  # adjacent panel
        (105, 131, 109, 135),  # inline symbol
        (88, 124, 92, 128),  # between rows
    ]:
        assert structured_row_bands(bounds, lines, [first, mark]) is None
    numbers = [(100, y, 200, y + 10, "x = 1") for y in [100, 128]]
    assert structured_row_bands(bounds, numbers, [first, second]) is None


def test_separate_consecutive_raised_notes_only_in_a_footnote_box():
    from scisvc.translation.formula_boxes import glyph_lines
    from scisvc.translation.layout import split_footnotes

    with pymupdf.open() as doc:
        p = doc.new_page()
        for i, y in [(1, 50), (2, 78), (5, 110)]:
            p.insert_text((20, y - 3), str(i), fontsize=6)
            p.insert_text((24, y), "See https://example.org/data", fontsize=9)
        p.insert_text((24, 62), "for the training set.", fontsize=9)
        p.insert_text((20, 89), "https://example.org/read_me.txt", fontsize=9)
        lines = list(glyph_lines(p, ink=True))
    for label, bottom, count in [
        ("abandon", 94, 3),
        ("table_footnote", 94, 3),
        ("abandon", 120, 1),
        ("plain text", 90, 1),
    ]:
        result = SimpleNamespace(
            names={0: label}, boxes=[SimpleNamespace(cls=0, xyxy=[16, 30, 230, bottom])]
        )
        split_footnotes(result, lines)
        assert len(result.boxes) == count
        if count == 3:
            first, second, address = [pymupdf.Rect(b.xyxy) for b in result.boxes]
            assert (30, 62) in first and (20, 75) in second and (30, 87) in address
            assert not second.intersects(address) and not first.intersects(second)
            assert all(b.cls == 0 for b in result.boxes)


def test_link_on_a_shared_baseline_belongs_to_the_note_in_either_drawing_order():
    from scisvc.translation.formula_boxes import glyph_lines
    from scisvc.translation.layout import split_footnotes

    def bands(x):
        with pymupdf.open() as doc:
            p = doc.new_page()
            p.insert_text((20, 50), "1", fontsize=6)
            p.insert_text((24, 53), "The code may be downloaded", fontsize=9)
            p.insert_text((90, 65), "https://example.org/files/", fontname="cour", fontsize=9)
            p.insert_text((x, 65.1), "from", fontsize=9)
            p.insert_text((20, 76), "archive.txt", fontname="cour", fontsize=9)
            lines = list(glyph_lines(p, ink=True))
        assert any(row[0][0]["c"] == "h" for row in lines)
        result = SimpleNamespace(
            names={0: "abandon"}, boxes=[SimpleNamespace(cls=0, xyxy=[16, 39, 230, 80])]
        )
        split_footnotes(result, lines)
        return [b.xyxy for b in result.boxes]

    assert bands(24) == [[16, 39, 230, 80]]
    assert len(bands(300)) == 2


def test_unnumbered_algorithm_wraps_an_instruction_but_not_the_next_step():
    from scisvc.translation.formula_boxes import glyph_lines
    from scisvc.translation.geometry import horizontal_rules
    from scisvc.translation.structure import assign_steps

    result = SimpleNamespace(
        names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[18, 18, 254, 132])]
    )
    with pymupdf.open() as doc:
        p = doc.new_page()
        first = "Perform the update using the original objective"
        right = 20 + pymupdf.get_text_length(first, fontsize=10)
        for y in (20, 37, 120):
            p.draw_line((20, y), (right, y), width=0.4)
        for y, source in [
            (32, "Algorithm 1: Estimate weights"),
            (50, "Input: Training set"),
            (65, first),
            (78, "given by Equation (4) to obtain new weights."),
            (91, "return the final weights"),
        ]:
            p.insert_text((20, y), source, fontsize=10)
        assign_steps(
            result, p.get_text("words"), list(horizontal_rules(p)), list(glyph_lines(p, ink=True))
        )
    items = [pymupdf.Rect(b.xyxy) for b in result.boxes if result.names[b.cls] == "list_item"]
    assert any((31, 63) in b and (31, 76) in b and (31, 88) not in b for b in items)
    assert any((31, 88) in b and (31, 76) not in b for b in items)


def test_numbered_table_below_algorithm_heading_and_embedded_identifiers():
    from scisvc.translation.formula_boxes import glyph_lines
    from scisvc.translation.structure import assign_steps

    result = SimpleNamespace(
        names={0: "title", 1: "table"},
        boxes=[
            SimpleNamespace(cls=0, xyxy=[20, 14, 240, 27]),
            SimpleNamespace(cls=1, xyxy=[20, 30, 240, 94]),
        ],
    )
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((20, 24), "Algorithm 2: Run simulation", fontsize=10)
        for n, line in enumerate(
            ("Set the starting point", "for step in max_steps do", "end for"), 8
        ):
            y = 42 + (n - 8) * 19
            page.insert_text((20, y), str(n), fontsize=9)
            page.insert_text((41, y), line, fontsize=10)
        assign_steps(result, page.get_text("words"), [], list(glyph_lines(page, ink=True)))
        (name,) = page.search_for("max_steps")
    labels = [result.names[b.cls] for b in result.boxes]
    assert labels.count("list_item") == 4
    (token,) = [pymupdf.Rect(b.xyxy) for b in result.boxes if result.names[b.cls] == "formula"]
    assert abs(token.x0 - name.x0) < 1 and abs(token.x1 - name.x1) < 1


def test_command_run_keeps_arguments_together_but_not_its_prose():
    from scisvc.translation.formula_boxes import glyph_lines
    from scisvc.translation.structure import assign_steps

    result = SimpleNamespace(
        names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[18, 12, 293, 102])]
    )
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((20, 25), "Run", fontsize=10)
        page.insert_text((44, 25), "python train.py --epochs 8", fontname="cour", fontsize=10)
        page.insert_text((20, 49), "A sample sentence", fontname="cour", fontsize=10)
        assign_steps(result, page.get_text("words"), [], list(glyph_lines(page, ink=True)))
    (command,) = [pymupdf.Rect(b.xyxy) for b in result.boxes if result.names[b.cls] == "formula"]
    assert (46, 23) in command and (190, 23) in command
    assert (24, 23) not in command and (44, 46) not in command


def test_wrapped_decimal_cannot_join_math_across_a_whole_column():
    from scisvc.translation.formula_boxes import _split_math_wraps, coherent_slices, glyph_lines

    parts = [(10, 20, 230, 32), (10, 32, 230, 45)]
    assert coherent_slices(
        parts,
        "plain text",
        [
            (10, 20, 224, 32, "We investigate these fea-"),
            (10, 32, 224, 45, "tures for the final ranking."),
        ],
    ) == [(10, 20, 230, 45)]
    result = SimpleNamespace(
        names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[10, 18, 230, 51])]
    )
    with pymupdf.open() as doc:
        p = doc.new_page()
        p.insert_text((219, 30), "± ", fontsize=10)
        p.insert_text((12, 44), "0.2 in all cases.", fontsize=10)
        _split_math_wraps(result, list(glyph_lines(p, ink=True)))
    assert len(result.boxes) == 2
    assert 30 < result.boxes[0].xyxy[3] == result.boxes[1].xyxy[1] < 44


def test_repeated_fields_identify_printed_listings_without_absorbing_their_description():
    from scisvc.translation.structure import listing_rows

    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=250)
        lines = ("Read [input] carefully.", "Answer using the facts in [input].")
        page.insert_text((30, 30), "This is the [input] for our example.", fontsize=10)
        page.insert_text((30, 60), "\n".join(lines), fontname="cour", fontsize=10)
        page.insert_text((30, 110), "The result is reported below.", fontsize=10)
        page.insert_text(
            (30, 150), "Single [field] and [field]\nOrdinary prose", fontname="cour", fontsize=10
        )
        assert listing_rows(page, page.get_text()) == [lines]


def test_only_a_word_sized_inline_image_gets_its_own_region():
    from scisvc.translation.structure import reserve_inline_images

    words = [(5, 20, 29, 30, "See"), (79, 20, 115, 30, "above")]
    image = (31, 20, 72, 30)

    def regions(words, image):
        result = SimpleNamespace(
            names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[1, 1, 119, 59])]
        )
        reserve_inline_images(result, words, [image])
        return [result.names[b.cls] for b in result.boxes if (54, 25) in pymupdf.Rect(b.xyxy)]

    assert regions(words, image) == ["figure"]
    assert regions(words + [(34, 20, 68, 30, "under")], image) == ["plain text"]
    assert regions(words, (31, 2, 72, 49)) == ["plain text"]


def test_unnumbered_loop_with_no_input_label_separates_comments_from_assignments():
    from scisvc.translation.formula_boxes import glyph_lines
    from scisvc.translation.geometry import horizontal_rules
    from scisvc.translation.grids import GRID_LAYOUT
    from scisvc.translation.structure import assign_steps

    with pymupdf.open() as doc:
        p = doc.new_page(width=320, height=200)
        for y in (20, 38, 110):
            p.draw_line((21, y), (291, y), width=0.4)
        p.insert_text((21, 32), "Algorithm 1 Count samples", fontsize=10)
        p.insert_text((24, 53), "while n > 1 do", fontsize=10)
        p.insert_text((32, 70), "s = s + n", fontsize=10)
        p.insert_text((150, 70), "// Update the total", fontsize=10, fontname="cour")
        p.insert_text((24, 92), "end while", fontsize=10)
        result = SimpleNamespace(
            names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[20, 20, 292, 111])]
        )
        assign_steps(
            result, p.get_text("words"), list(horizontal_rules(p)), list(glyph_lines(p, ink=True))
        )
        editable = [
            pymupdf.Rect(b.xyxy) for b in result.boxes if result.names[b.cls] == "list_item"
        ]
        assert any(result.names[b.cls] == GRID_LAYOUT for b in result.boxes)
        assert all(any((x, y) in r for r in editable) for x, y in [(27, 51), (187, 68), (27, 90)])
        assert not any((35, 68) in r for r in editable)


def test_a_footnote_cut_midword_keeps_both_ends_of_the_marked_line():
    from scisvc.translation.formula_boxes import glyph_lines
    from scisvc.translation.layout import split_footnotes

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 92), "2", fontsize=6)
        page.insert_text((34, 95), "The samples cover all four seasons.", fontsize=9)
        page.insert_text((300, 95), "A separate column.", fontsize=9)
        lines = list(glyph_lines(page, ink=True))
    box = SimpleNamespace(cls=0, xyxy=[62, 85, 139, 98])
    result = SimpleNamespace(names={0: "table_footnote"}, boxes=[box])
    split_footnotes(result, lines)
    assert box.xyxy[0] <= 30 and 160 < box.xyxy[2] < 300


def test_unmarked_table_note_recovers_the_missing_subject_without_crossing_a_gutter():
    with pymupdf.open() as doc:
        page = doc.new_page(width=610, height=210)
        page.insert_text(
            (30, 105),
            "We exclude runs with missing measurements before averaging scores in each group.",
            fontsize=9,
        )
        page.insert_text((420, 105), "Group sizes differ.", fontsize=9)
        words = page.get_text("words")
        end = next(w[2] for w in words if w[4] == "group.")
        # Three complete words are outside the box, so snapping the edge
        # to the nearest partial word cannot restore the exclusion.
        left = words[3][0] - 0.5
        first = SimpleNamespace(cls=0, xyxy=[left, 95, end - 3, 108])
        other = SimpleNamespace(cls=0, xyxy=[419, 95, 525, 108])
        result = SimpleNamespace(names={0: "table_footnote"}, boxes=[first, other])
        model = SimpleNamespace(
            handle_document=lambda *_: iter([(SimpleNamespace(page_number=0), result)])
        )
        _, actual = next(TextBoxLayoutModel(model).handle_document([], doc, None, False))
        assert actual.boxes == [first, other]
        assert first.xyxy[0] <= 30 and end <= first.xyxy[2] < 419
        assert other.xyxy[0] == 419

        # If a separate region owns the prefix, leave it there.
        first.xyxy[0] = left
        actual.boxes.append(SimpleNamespace(cls=0, xyxy=[29, 95, words[2][2], 108]))
        next(TextBoxLayoutModel(model).handle_document([], doc, None, False))
        assert first.xyxy[0] >= words[2][2]


def test_wrapped_operator_recognizes_a_roman_letter_with_a_subscript():
    from scisvc.translation.formula_boxes import glyph_lines, protect_variable_groups

    # The second operand uses a text font. Treating it as ordinary prose
    # gives the entire relation a single formula slot across the column.
    for scripted in (True, False):
        result = SimpleNamespace(
            names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[10, 15, 230, 55])]
        )
        with pymupdf.open() as doc:
            p = doc.new_page()
            p.insert_text((213, 30), "x =", fontsize=10)
            p.insert_text((12, 45), "e", fontname="tibo", fontsize=10)
            if scripted:
                p.insert_text((16.6, 47.5), "k", fontname="tiit", fontsize=7)
            else:
                p.insert_text((16.6, 45), "vidence", fontname="tibo", fontsize=10)
            protect_variable_groups(result, list(glyph_lines(p, ink=True)), [])
        prose = [b.xyxy for b in result.boxes if b.cls == 0]
        if scripted:
            assert len(prose) == 2
            assert 30 < prose[0][3] == prose[1][1] < 45
        else:
            assert len(prose) == 1


def test_hanging_footnote_labels_and_url_keep_distinct_bands():
    from scisvc.translation.formula_boxes import glyph_lines
    from scisvc.translation.layout import split_footnotes

    with pymupdf.open() as doc:
        page = doc.new_page()
        for row, label in enumerate(("*", "1", "2")):
            page.insert_text((20, 72 + 12 * row), label, fontsize=6)
            page.insert_text((33, 75 + 12 * row), "A separate description.", fontsize=9)
        page.insert_text((24, 111), "https://example.org/notes", fontsize=9)
        lines = list(glyph_lines(page, ink=True))
    result = SimpleNamespace(
        names={0: "abandon"}, boxes=[SimpleNamespace(cls=0, xyxy=[18, 65, 175, 115])]
    )
    split_footnotes(result, lines)
    assert len(result.boxes) == 4
    for i, box in enumerate(result.boxes):
        assert (34, 72 + i * 12) in pymupdf.Rect(box.xyxy)


def test_typewritten_statements_survive_typed_lvalues_and_qualified_calls():
    from scisvc.translation.structure import listing_rows

    rows = (
        "const int id[2] = {0, 3};",
        "auto delta = array_ops::diff(p, q);",
        "data[i] = convert<float>(delta);",
        "view::render(data);",
    )
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((60, 70), "Before the example.", fontsize=10)
        for i, line in enumerate(rows):
            page.insert_text((60, 90 + i * 12), line, fontname="cour", fontsize=10)
        page.insert_text((60, 150), "After the example.", fontsize=10)
        page.insert_text((60, 176), "First paragraph; more details.", fontname="cour", fontsize=10)
        page.insert_text(
            (60, 188), "Second paragraph with a variable.", fontname="cour", fontsize=10
        )
        assert listing_rows(page, page.get_text()) == [rows]


def test_inline_program_names_are_bound_by_their_printed_edges():
    from scisvc.translation.formula_boxes import glyph_lines
    from scisvc.translation.structure import _commands

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((25, 80), "Call __gather_rows on the feature_map.", fontsize=10)
        page.insert_text((25, 99), "https://example.org/a_path", fontname="cour", fontsize=10)
        lines = list(glyph_lines(page, ink=True))
        boxes = list(_commands(lines, set()))
        assert len(boxes) == 2
        for token, box in zip(["__gather_rows", "feature_map"], boxes, strict=True):
            original = page.search_for(token)[0]
            assert abs(box[0] - original.x0) < 0.5 and abs(box[2] - original.x1) < 0.5


def test_a_standalone_qualified_call_preserves_only_its_own_cell():
    from scisvc.translation.structure import listing_rows

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((32, 66), "ops.extract_span(i, k)", fontname="cour", fontsize=9)
        page.insert_text((190, 66), "Find the span at that location.", fontsize=9)
        page.insert_text((32, 86), "A label (no call)", fontname="cour", fontsize=9)
        page.insert_text((32, 107), "ops.another_field(x)", fontsize=10)
        assert listing_rows(page, page.get_text()) == [("ops.extract_span(i, k)",)]


def test_a_wrapped_identifier_owns_its_quotes_but_never_adjacent_prose():
    from scisvc.translation.structure import listing_rows

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 60), "A model instance has type", fontsize=10)
        page.insert_text((30, 73), "'", fontsize=10)
        page.insert_text((32, 73), "unit_test", fontname="cour", fontsize=10)
        page.insert_text((86, 73), "'.", fontsize=10)
        page.insert_text((30, 95), "field_names", fontname="cour", fontsize=10)
        page.insert_text((30, 115), "ordinary_prose", fontsize=10)
        page.insert_text((30, 135), "inline_param", fontname="cour", fontsize=10)
        page.insert_text((116, 135), "is part of the sentence.", fontsize=10)
        page.insert_text((30, 155), "See also this", fontsize=10)
        page.insert_text((100, 155), "more_text", fontname="cour", fontsize=10)
        assert listing_rows(page, page.get_text()) == [("'unit_test'.",), ("field_names",)]


def test_hanging_caption_preserves_the_predicate_across_printed_blocks():
    from scisvc.translation.formula_boxes import coherent_slices

    first, second = (40, 86, 382, 98), (82, 100, 175, 112)
    for label in ("table_caption", "figure_caption", "table_footnote"):
        for ending, parts in [
            ("are", [(40, 86, 382, 112)]),
            ("vary.", [first, second]),
        ]:
            blocks = [
                (*first, "Estimated effects for the control group. The intervals " + ending),
                (*second, "averaged over runs."),
            ]
            assert coherent_slices([first, second], label, blocks) == parts


def test_link_at_a_pdf_block_boundary_does_not_end_a_sentence():
    from scisvc.translation.formula_boxes import coherent_slices

    first, second = (50, 30, 240, 70), (50, 71, 240, 102)

    def joined(left, right):
        return coherent_slices([second, first], "plain text", [(*first, left), (*second, right)])

    lead = "We compare the system to the one proposed by"
    assert joined(lead, "(Davis et al., 2020), where a graph was used.") == [(50, 30, 240, 102)]
    assert joined(lead, "[7] and evaluate all variants on the same data.") == [(50, 30, 240, 102)]
    assert joined(lead + " others.", "(Davis et al., 2020), with further results.") == [
        first,
        second,
    ]
    assert joined(lead, "(Davis et al., 2020). A separate paragraph.") == [first, second]
    assert joined(lead, "(Algorithm A) Comparison of training cost") == [first, second]


def test_hyphenated_name_keeps_the_following_citation_in_its_paragraph():
    from scisvc.translation.formula_boxes import coherent_slices

    lines = [
        "We compare the methods on the held-out test split of Multi-",
        "Genre and with the approach proposed by other authors (Davis",
        "et al., 2020), using the same measurement protocol.",
    ]
    parts = [(50, y, 330, y + 12) for y in (30, 44, 58)]

    def regions(lines):
        blocks = [(*part, line) for part, line in zip(parts, lines, strict=True)]
        return coherent_slices(parts, "plain text", blocks)

    assert regions(lines) == [(50, 30, 330, 70)]
    assert regions([lines[0][:-1] + ".", *lines[1:]])[0] == parts[0]
    assert regions([lines[0], "• Another data set", lines[2]])[0] == parts[0]


def test_upright_named_operator_has_a_sign_and_attached_operand():
    from scisvc.translation.formula_boxes import _operator_runs

    def run(text, subscript=False):
        font = {"size": 10}
        chars = [
            ({"c": c, "origin": (i * 5, 20), "bbox": (i * 5, 13, i * 5 + 5, 20)}, font)
            for i, c in enumerate(text)
        ]
        if subscript:
            c = chars[-1][0]
            c["origin"] = (c["origin"][0], 22)
            chars[-1] = (c, {"size": 7})
        return [text[int(rect.x0 / 5) : int(rect.x1 / 5)] for rect in _operator_runs(chars)]

    assert run("x = supi", True) == ["sup"]
    assert run("x + custom{x}") == ["custom"]
    assert not run("the minimum(x)")
    assert not run("x = ordinary text")
    assert not run("x = f(y)")


def test_split_panel_caption_needs_following_prose_spanning_both_segments():
    from scisvc.translation.diagram import prose_panels

    lines = [
        ((90, 120, 130, 129), "Sample A."),
        ((147, 120, 302, 129), "The distribution of absolute model"),
        ((90, 130, 304, 139), "error over many runs is similar in the two experiments."),
        ((90, 140, 286, 149), "The bars represent standard deviation."),
    ]
    ((kind, box),) = prose_panels(lines)
    assert kind == "plain text" and box[1] < 120 and box[0] < 90
    # A legend and independent labels cannot establish paragraph ownership.
    assert not list(prose_panels(lines[:2] + [((90, 130, 132, 139), "error bars")]))


def test_a_fixed_math_step_translates_the_instruction_without_reflowing_operators():
    from scisvc.translation.structure import _fixed_step_text

    main = {"size": 10, "font": "CMR10"}
    math = {"size": 10, "font": "CMMI10"}
    small = {"size": 7, "font": "CMR7"}

    def run(text, x, y, span):
        return [
            (
                {
                    "c": c,
                    "origin": (x + i * 5, y),
                    "bbox": (x + i * 5, y - 8, x + i * 5 + 5, y + 1),
                },
                span,
            )
            for i, c in enumerate(text)
        ]

    line = run("Find ", 20, 50, main) + run("y", 45, 50, math) + run(" = max", 50, 50, main)
    index = run("j", 80, 52, small)
    other = run("Update the distribution", 163, 51, main)
    spans = list(_fixed_step_text([line, index, other], 10, 42, 55))
    assert len(spans) == 2 and all(label == "list_item" for label, _ in spans)
    assert spans[0][1][2] < 45 and spans[1][1][0] > 150
    assert not list(_fixed_step_text([line, index, other], 10, 56, 67))


def test_right_aligned_roman_items_own_both_sides_of_a_formula():
    from scisvc.translation.structure import _enumerations, split_structured_rows

    words = []
    blocks = []
    for i, marker in enumerate(("(ii)", "(iii)", "(iv)")):
        x = 32 - 3 * len(marker)
        y = 50 + 16 * i
        words.append((x, y, 32, y + 10, marker, i, 0, 0))
        words.append((37, y, 114, y + 10, "condition", i, 0, 1))
        blocks.append((x, y, 114, y + 10, marker + " condition", i, 0))
    bands = list(_enumerations(blocks, words))
    assert len(bands) == 3
    assert not list(_enumerations(blocks[:2], words))
    assert not list(_enumerations([*blocks[:2], (*blocks[2][:4], "(vi) test", 2, 0)], words))
    assert not list(
        _enumerations(blocks, [(*w[:2], 64, *w[3:]) if w[5] == 1 else w for w in words])
    )
    with pymupdf.open() as doc:
        page = doc.new_page()
        result = SimpleNamespace(
            names={0: "plain text"},
            boxes=[
                SimpleNamespace(cls=0, xyxy=b)
                for b in [[16, 49, 116, 61], [18, 65, 118, 78], [16, 81, 77, 93], [65, 81, 119, 93]]
            ],
        )
        split_structured_rows(result, page, blocks, words, [])
        assert [(result.names[r.cls], r.xyxy) for r in result.boxes] == [
            ("list_item", b) for b in bands
        ]
