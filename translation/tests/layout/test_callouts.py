"""Keep examples aligned without treating their surrounding discussion as data."""

from types import SimpleNamespace

import pymupdf as pdf

from scisvc.translation.callouts import (
    framed_labels,
    frames,
    marked_examples,
    reserve_quoted_fields,
)
from scisvc.translation.engine import assemble_editions
from scisvc.translation.formula_boxes import glyph_lines
from scisvc.translation.rules import repair_reflow
from scisvc.translation.structure import _commands

BLUE = (0.1, 0.3, 0.8)
RED = (0.8, 0.3, 0.1)


def tag(page, x, y, ink, text="Query", *, move=0, color=None):
    width = pdf.get_text_length(text, fontsize=8)
    page.insert_text((x + move, y), text, fontsize=8, color=ink)
    page.draw_rect((x - 1.5, y - 7, x + width + 1.5, y + 2.5), color=color or ink, width=0.6)


def test_translated_side_only_drops_stale_outlines_and_keeps_stationary_ink(tmp_path):
    source, target = tmp_path / "original.pdf", tmp_path / "mono.pdf"
    text = ""
    for path in (source, target):
        with pdf.open() as doc:
            page = doc.new_page(width=200, height=200)
            move = 65 if path == target else 0
            tag(page, 34, 40, BLUE, move=move)
            tag(page, 34, 70, BLUE)
            tag(page, 34, 100, RED, color=BLUE, move=move)
            page.draw_rect((32.5, 125, 64, 134), color=BLUE)
            text += page.get_text()
            doc.save(path)
    assert repair_reflow(source, target) == 1
    spread = assemble_editions(source, target, ["bilingual"])["bilingual"]
    with pdf.open(spread) as doc:
        page = doc[0]
        rects = [r for r, _ in frames(page.get_drawings())]
        assert page.get_text() == text
        assert len(rects) == 7
        assert len([r for r in rects if r.x0 < 200]) == 4
        assert not any(r.x0 > 200 and r.y0 < 50 for r in rects)


def test_reused_chart_forms_and_a_white_backdrop_do_not_pin_detached_frames(tmp_path):
    source, target = tmp_path / "source.pdf", tmp_path / "out.pdf"
    for path in (source, target):
        with pdf.open() as doc, pdf.open() as marker:
            p = doc.new_page(width=200, height=190)
            m = marker.new_page(width=40, height=40)
            m.draw_rect((9, 9, 29, 29), color=BLUE, fill=RED)
            p.draw_rect(p.rect, color=None, fill=(1, 1, 1))
            for x in (15, 105):
                p.show_pdf_page(pdf.Rect(x, 90, x + 40, 130), marker, 0)
            tag(p, 25, 40, BLUE, move=62 if path == target else 0)
            tag(p, 25, 64, BLUE)
            doc.save(path)
    with pdf.open(target) as doc:
        clip = pdf.Rect(0, 86, 200, 154)
        plot = doc[0].get_pixmap(clip=clip).digest
    assert repair_reflow(source, target) == 1
    with pdf.open(target) as doc:
        assert doc[0].get_pixmap(clip=clip).digest == plot
        assert len(list(frames(doc[0].get_drawings()))) == 1


def test_ruled_examples_translate_unmarked_fields_and_leave_the_acronym_in_place():
    with pdf.open() as doc:
        p = doc.new_page(width=300, height=290)
        for y in (46, 116):
            p.insert_text((32, y), "Q&A", fontname="hebo", fontsize=9)
            p.insert_text((62, y), "An example in the paper.", fontsize=9)
            p.insert_text((32, y + 24), "Answer", fontname="hebo", fontsize=9)
            tag(p, 84, y + 24, RED)
            tag(p, 125, y + 24, BLUE, "Score")
            tag(p, 170, y + 24, BLUE, "Score")
        lines = list(glyph_lines(p, ink=True))
        tags = framed_labels(p.get_drawings(), lines)
        assert len(tags) == 6

        def detect(caption=True, rules=True, labels=tags):
            r = SimpleNamespace(
                names={0: "plain text"}, boxes=[SimpleNamespace(cls=0, xyxy=[30, 30, 260, 195])]
            )
            reserve_quoted_fields(
                r,
                labels,
                lines,
                [(30, 260, h) for h in (30, 100, 170)] if rules else [],
                p.get_text("words"),
                [(81, 180, 209, 191, "Table 5: Model samples")] if caption else [],
            )
            return [(r.names[b.cls], b.xyxy) for b in r.boxes]

        for boxes in (detect(caption=False), detect(rules=False), detect(labels=tags[:3])):
            assert len(boxes) == 1 and boxes[0][0] == "plain text"
        boxes = detect()
        texts = [b for kind, b in boxes if kind == "plain text"]
        assert len(texts) == 2
        assert all(58 < b[0] < 65 and b[3] - b[1] < 24 for b in texts)
        assert [kind for kind, _ in boxes].count("table_caption") == 1


def test_translated_spacing_cannot_cover_the_next_fixed_example():
    from scisvc.translation.callouts import callout_repairs

    def draw(doc, step, *, shifted=False, figure=False):
        p = doc.new_page(width=300, height=260)
        for y in (25, 110, 195):
            p.draw_line((30, y), (260, y), width=0.5)
        for y in (40, 125):
            p.insert_text((32, y), "Question", fontname="hebo", fontsize=9)
            p.insert_text((32, y + step), "More information about the task", fontsize=9)
            p.insert_text((32, y + 2 * step), "The last line of the question.", fontsize=9)
            p.insert_text((32, y + 34 + shifted), "Answer", fontname="hebo", fontsize=9)
            tag(p, 84, y + 34, RED)
            tag(p, 125, y + 34, BLUE, "Score")
            tag(p, 170, y + 34, BLUE, "Score")
            if figure:
                p.draw_rect((40, y + 6, 60, y + 16), color=RED)
        p.insert_text((94, 211), "Table 5: Model samples", fontsize=9)
        return p

    with pdf.open() as doc:
        draw(doc, 11)

        def moves(step, **kwargs):
            page = draw(doc, step, **kwargs)
            return callout_repairs(doc[0], page, page.get_drawings())[1]

        assert [delta for _, _, delta in moves(14)] == [-3, -6, -3, -6]
        assert not moves(11.5)
        assert not moves(14, shifted=True)
        assert not moves(14, figure=True)


def test_synthetic_whitespace_is_code_only_with_matching_drawn_underscore():
    with pdf.open() as doc:
        p = doc.new_page()
        p.insert_text((25, 80), "model", fontsize=10, fontname="cour")
        p.insert_text((58, 80), "sample", fontsize=10, fontname="cour")
        lines = list(glyph_lines(p, ink=True))
        fixed = {s["font"] for line in lines for _, s in line}
        assert not list(_commands(lines, fixed, [(55, 58, 81)]))
        assert list(_commands(lines, fixed, [(55, 58, 79.8)])) == [[25, 74, 94, 80]]


def test_edited_examples_need_marks_on_the_text_and_matching_independent_labels():
    with pdf.open() as doc:
        page = doc.new_page()
        for i, tag in enumerate(("A:", "B:", "C:")):
            y = 40 + 26 * i
            page.insert_text((22, y), tag, fontsize=10)
            page.draw_rect((19, y - 11, 35, y + 2), width=0.5)
            page.insert_text((54, y), "A term was changed.", fontsize=10)
            if i:
                page.draw_line((54, y + 1), (82, y + 1), width=0.5)
        page.insert_text((22, 135), "This discussion should still be translated.")
        blocks = page.get_text("blocks")
        assert not list(marked_examples(blocks, page))
        page.draw_line((93, 89), (147, 89), width=0.5)
        ((bounds, content),) = marked_examples(blocks, page)
        assert bounds[3] < 120 and content.count("A term was changed.") == 3
        assert not list(marked_examples(blocks[1:], page))
        page.insert_text((65, 54), "Prose between examples")
        assert not list(marked_examples(page.get_text("blocks"), page))


def test_real_underscore_strokes_are_claimed_only_by_a_complete_verified_name():
    from scisvc.protection import protect, restore
    from scisvc.translation.document import DocumentContext
    from scisvc.translation.rules import _parameter_strokes
    from scisvc.translation.structure import printed_parameters

    with pdf.open() as doc:
        page = doc.new_page()
        x = 32 + pdf.get_text_length("learn", fontsize=10, fontname="tiit")
        page.insert_text((32, 87), "learn", fontsize=10, fontname="tiit")
        page.insert_text((x + 3, 87), "rate", fontsize=10, fontname="tiit")
        assert not list(printed_parameters(page))
        page.draw_line((x, 86.8), (x + 3, 86.8), width=0.4)
        ctx = DocumentContext.read(doc)
        assert not ctx.name
        value = "<style id='1'> learn rate</style>"
        text = ctx.vocabulary.restore_glued_spaces(value)
        assert text == "<style id='1'> learn_rate</style>"
        assert (
            ctx.vocabulary.restore_glued_spaces("We learn rate information")
            == "We learn rate information"
        )
        masked, slots = protect("Set " + text)
        assert restore(masked, slots) == "Set " + text and "learn" not in masked
        names = ctx.source.parameters[1]
        assert not list(_parameter_strokes(page, page.get_drawings(), names))
        page.insert_text((48, 120), "learn_rate")
        assert len(list(_parameter_strokes(page, page.get_drawings(), names))) == 1
        page.insert_text((48, 166), "We learn rate information.")
        ambiguous = DocumentContext.read(doc)
        assert ambiguous.vocabulary.restore_glued_spaces(value) == value
        assert not ambiguous.source.parameters[1]

        # An unrelated command on a later page must never take the
        # place of the name introduced in the paper's title and abstract.
        front = doc.new_page(pno=0)
        front.insert_text((32, 50), "Example Toolkit: a shared implementation")
        front.insert_text((32, 75), "We present Example Toolkit, a library for research.")
        assert DocumentContext.read(doc).name == "Example Toolkit"
