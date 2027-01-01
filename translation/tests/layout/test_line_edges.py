"""Geometry checks independent of the detector output used for development."""

from types import SimpleNamespace

import pymupdf as pdf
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


@pytest.mark.parametrize("inset", [90, 114])
@pytest.mark.parametrize("reverse", [True, False])
def test_wrapped_footnote_prefers_complete_text_over_confidence(inset, reverse):
    from scisvc.translation.geometry import dedupe_text_boxes

    full = ((60, 89, 430, 120), 0.52)
    narrow = ((inset, 90, 424, 119), 0.72)
    entries = [narrow, full] if reverse else [full, narrow]
    words = _words() + [(61, 106, 90, 118, "costs.", 0, 1, 0)]
    assert dedupe_text_boxes(entries, words, paragraphs=False) == [entries.index(full)]

    # A separate column or a prediction of different lines does not
    # demonstrate the same wrapped block.
    if inset == 114:
        extra = (62, 107, 89, 118, "unit", 1, 0, 0)
        assert dedupe_text_boxes(entries, _words() + [extra], paragraphs=False) == [0, 1]
        higher = ((70, 84, 424, 114), 0.72)
        below = (61, 113, 90, 119, "costs.", 0, 1, 0)
        assert dedupe_text_boxes([full, higher], _words() + [below], paragraphs=False) == [0, 1]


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


def _sheet(path, rows, *, obstacle=False):
    with pdf.open() as doc:
        page = doc.new_page(width=540, height=360)
        font = pdf.Font("cjk")
        page.insert_font(fontname="CJK", fontbuffer=font.buffer)
        page.insert_text((45, 75), "anchor")
        commands = ["BT /CJK 10 Tf"]
        for x, y, text in rows:
            body = "".join(f"{font.has_glyph(ord(c)):04x}" for c in text)
            commands.append(f"1 0 0 1 {x} {360 - y} Tm <{body}> Tj")
        doc.update_stream(page.get_contents()[-1], ("\n".join(commands) + "\nET").encode())
        if obstacle:
            page.draw_rect((202, 53, 219, 64), fill=(1, 0, 0))
        doc.save(path)


@pytest.mark.parametrize("case", ["word", "no match", "blocked", "different case"])
def test_grouped_font_codes_join_only_an_attested_acronym_in_clear_space(tmp_path, case):
    from scisvc.translation.rules import repair_reflow

    src, out = tmp_path / "source.pdf", tmp_path / "translated.pdf"
    term = {"no match": "CCS", "different case": "Ccd"}.get(case, "CCD")
    _sheet(src, [(52, 60, f"The {term} sensor records the signal.")])
    rows = [
        (52, 60, "图像质量会随输入特征发生变化，C"),
        (52, 74, "CD 传感器记录了所有亮度和位置的变化。"),
    ]
    _sheet(out, rows, obstacle=case == "blocked")
    original = out.read_bytes()
    assert repair_reflow(src, out) == int(case == "word")
    if case != "word":
        assert original == out.read_bytes()
        return
    assert repair_reflow(src, out) == 0
    with pdf.open(out) as doc:
        a, b = doc[0].get_text().splitlines()
        assert a.rstrip() == rows[0][2] + "CD"
        assert b == rows[1][2][3:]


@pytest.mark.parametrize(
    ("left", "right", "source", "join"),
    [
        ("W", "avelet", "Wavelet", True),
        ("s", "ampling", "sampling", True),
        ("R", "18", "R18", True),
        ("4", "096", "4096", True),
        ("s", "ampling", "Sampling", False),
        ("R", "18", "R 18", False),
        ("R", "18", "R 18 and R18", False),
        ("4", "096", "40960", False),
    ],
)
def test_keep_printed_words_and_counts_searchable_across_prose_lines(
    tmp_path, left, right, source, join
):
    from scisvc.translation.rules import repair_reflow

    src, out = tmp_path / "source.pdf", tmp_path / "translated.pdf"
    _sheet(src, [(52, 60, f"The experiments use {source} for evaluation in this section.")])
    rows = [
        (52, 60, "在相同的数据集上，系统使用 " + left),
        (52, 76, right + " 和另一种方法进行实验。"),
    ]
    _sheet(out, rows)
    original = out.read_bytes()
    assert repair_reflow(src, out) == int(join)
    if not join:
        assert original == out.read_bytes()
        return
    assert repair_reflow(src, out) == 0
    with pdf.open(out) as doc:
        page = doc[0]
        assert len(page.search_for(source)) == 1
        a, b = page.get_text().splitlines()
        assert a.rstrip() == rows[0][2] + right
        assert b == rows[1][2][len(right) + 1 :]


def test_consecutive_broken_quantities_keep_the_operators_and_text_layer(tmp_path):
    from scisvc.translation.rules import repair_reflow

    src, out = tmp_path / "source.pdf", tmp_path / "translated.pdf"
    _sheet(
        src,
        [
            (52, 60, "The relative error was 6.5% under these conditions."),
            (52, 74, "It varied with the number of samples (n), with the"),
            (52, 88, "minimum error in the range 2-4%. The data came"),
            (52, 102, "from separate trials."),
        ],
    )
    rows = [
        (52, 60, "该条件下相对误差为 6.5"),
        (52, 74, "%，随样本数（n"),
        (52, 88, "）而变化，最小误差在 2-4"),
        (52, 102, "%。观测数据来自不同独立实验。"),
    ]
    _sheet(out, rows)
    assert repair_reflow(src, out) == 1
    assert repair_reflow(src, out) == 0
    with pdf.open(out) as doc:
        lines = doc[0].get_text().splitlines()
        assert lines == [
            "该条件下相对误差为 6.5%，",
            "随样本数（n）",
            "而变化，最小误差在 2-4%。",
            "观测数据来自不同独立实验。",
        ]
        assert doc[0].search_for("6.5%") and doc[0].search_for("2-4%")


@pytest.mark.parametrize("case", ["other value", "opposite column", "unit absent", "linked", "ink"])
def test_unit_requires_local_source_and_free_unlinked_space(tmp_path, case):
    from scisvc.translation.rules import repair_reflow

    src, out = tmp_path / "source.pdf", tmp_path / "translated.pdf"
    amount = {"other value": "16.5%", "unit absent": "6.5"}.get(case, "6.5%")
    start = 286 if case == "opposite column" else 52
    _sheet(src, [(start, 60, f"The difference was {amount} on a separate trial.")])
    _sheet(out, [(52, 60, "该条件下相对误差为 6.5"), (52, 74, "%，计算方法见正文。")])
    with pdf.open(out) as doc:
        page = doc[0]
        if case == "linked":
            page.insert_link(
                {
                    "kind": pdf.LINK_URI,
                    "uri": "https://example.org",
                    "from": page.search_for("%")[0],
                }
            )
            doc.saveIncr()
        if case == "ink":
            end = page.search_for("6.5")[0].x1
            page.draw_rect((end + 1, 52, end + 5, 59), fill=(0, 0, 0))
            doc.saveIncr()
    original = out.read_bytes()
    assert repair_reflow(src, out) == 0
    assert out.read_bytes() == original


@pytest.mark.parametrize("shift", [0, 6.05])
def test_hanging_pair_cannot_take_a_glyph_from_the_opposite_column(tmp_path, shift):
    from scisvc.translation.rules import repair_reflow

    src, out = tmp_path / "source.pdf", tmp_path / "translated.pdf"
    _sheet(
        src,
        [
            (52, 60, "How the CCD setup works inside."),
            (278 + shift, 160, "An independent experiment in column two."),
        ],
    )
    left = "实验数据经过多轮计算得到这些结果（两次采样），"
    right = "单独进行另外一组实验以验证假设。"
    _sheet(out, [(52, 60, left), (278 + shift, 160, "分开"), (278 + shift, 60, right)])
    with pdf.open(out) as doc:
        before = doc[0].get_text("blocks")
    assert before[0][2] + 5.4 > before[2][0]
    assert repair_reflow(src, out) == 1
    with pdf.open(out) as doc:
        after = doc[0].get_text("blocks")
        assert before[2] == after[2]
        assert after[0][2] < before[0][2] and after[0][2] < after[2][0]
        assert after[0][4].strip() == left


def test_an_edge_inside_a_word_is_resolved_before_ownership_of_its_leading_phrase():
    words = _words("Let the auxiliary variable represent the outcome for each sample")
    end = words[-1][2]
    # The detector starts inside the third word. Its left half completes
    # the same line, allowing the previous words to be claimed as well.
    box = SimpleNamespace(cls=1, xyxy=[157, 89, end, 104])
    result = SimpleNamespace(names={1: "plain text"}, boxes=[box])
    align_text_boxes(result, words, {1}, 612)
    assert box.xyxy[0] == 64.5
    box.xyxy = [157, 89, end, 104]
    result.names[2] = "figure"
    result.boxes.append(SimpleNamespace(cls=2, xyxy=[55, 86, 104, 110]))
    align_text_boxes(result, words, {1}, 612)
    assert box.xyxy[0] > 104


def test_margin_fidelity_is_bound_to_one_physical_block():
    from scisvc.inspection.coverage import _kept_labels
    from scisvc.translation.document import DocumentContext
    from scisvc.translation.grids import GRID_LAYOUT
    from scisvc.translation.layout import TextBoxLayoutModel

    header = "On the Relation between Two Families of Models"
    with pdf.open() as doc:
        for _ in range(3):
            pg = doc.new_page()
            pg.insert_text((42, 32), header, fontsize=10)
            pg.insert_text((42, 88), "Another short introduction.")
        context = DocumentContext.read(doc)
        source = context.source
        _, x, y, r, b = source.geometry[0][0]

        class Model:
            def handle_document(self, *_):
                # A split header and a region that also touches the body.
                # Only the complete printed header can become a fixed block.
                for i, bounds in enumerate(
                    [[[x, y, r, b]], [[x, y, r - 65, b], [r - 65, y, r, b]], [[x, y, r, 105]]]
                ):
                    boxes = [SimpleNamespace(cls=0, xyxy=rect) for rect in bounds]
                    if i < 2:
                        boxes.append(SimpleNamespace(cls=1, xyxy=[x, 71, r, 105]))
                    yield (
                        SimpleNamespace(page_number=i),
                        SimpleNamespace(boxes=boxes, names={0: "abandon", 1: "plain text"}),
                    )

        model = TextBoxLayoutModel(Model(), fixed_layout=context.vocabulary.fixed_layout)
        for _, result in model.handle_document([], doc, None, False):
            fixed = [box.xyxy for box in result.boxes if result.names[box.cls] == GRID_LAYOUT]
            assert fixed == [[x, y, r, b]]
            assert any(
                box.xyxy[1] > b and box.xyxy[1] < 84 < box.xyxy[3]
                for box in result.boxes
                if result.names[box.cls] in {"plain text", "abandon"}
            )
    text, x, y, r, b = source.geometry[0][0]
    assert _kept_labels(source, 1, [(text, x + 550, y, r + 550, b)], -550) == {0}
    assert not _kept_labels(source, 1, [(text, x, 120, r, 132)], 0)
    assert not _kept_labels(source, 1, [(text + " an omitted clause", x, y, r, b)], 0)


def test_repeated_multiline_footers_are_preserved_only_outside_the_body():
    from scisvc.translation.document import DocumentContext

    footer = (
        "Li and Jones (2024). Learning probabilistic graphical models from sensor data.\n"
        "Journal of Applied Research and Development, volume 7, number 12, pages 400–421.\n"
        "https://doi.org/10.1234/example"
    )
    with pdf.open() as doc:
        for _ in range(2):
            doc.new_page().insert_text((32, 796), footer, fontsize=8)
        printed = doc[0].get_text("blocks")[0][:5]
        assert len(printed[4]) > 160
        ctx = DocumentContext.read(doc)
        assert ctx.source.fixed_blocks == {1: {0}, 2: {0}}
        assert ctx.vocabulary.fixed_layout == {printed}
        doc[0].insert_text((32, 195), footer, fontsize=8)
        assert not DocumentContext.read(doc).vocabulary.fixed_layout


def test_numbered_statement_with_attributed_name_must_not_bisect_a_surname():
    line = _words(
        "Lemma C.3 (Martinez et al., 2026). Every admissible trajectory has finite length."
    )
    bounds = (150, 89, 500, 104)
    assert expand_prose(bounds, [line], [])[0] == 64.5
    assert expand_prose(bounds, [line], [(60, 89, 130, 104)])[0] == 150
    bare = _words(
        "Lemma C.3 (Martinez et al., followup). Every admissible trajectory has finite length."
    )
    assert expand_prose(bounds, [bare], [])[0] == 150


def test_institution_and_email_require_a_whole_fixed_block_on_the_title_page():
    from scisvc.inspection.coverage import _kept_labels
    from scisvc.translation.document import DocumentContext

    header = "1Example University, City\n2Data Tools Ltd., City\neditor@example.org"
    with pdf.open() as doc:
        for _ in range(2):
            page = doc.new_page()
            page.insert_text((42, 106), header, fontsize=11)
            page.insert_text((42, 256), header + "\nWe describe the annotations.", fontsize=11)
        source = DocumentContext.read(doc).source
    assert _kept_labels(source, 1, source.geometry[0], 0) == {0}
    assert not _kept_labels(source, 2, source.geometry[1], 0)
    text, x, y, r, b = source.geometry[0][0]
    assert not _kept_labels(source, 1, [(text, x, y + 1, r, b + 1)], 0)
    assert not _kept_labels(source, 1, [(text.replace("editor", "writer"), x, y, r, b)], 0)
