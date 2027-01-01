"""Run the translated title through the same isolated text-matrix checks as real output."""

import pymupdf as pdf
import pytest

from scisvc.translation.engine import assemble_editions
from scisvc.translation.rules import repair_reflow

TITLE = "面向车辆路径问题的划分与导航解耦"


def framed(path, *, rendered=False, obstruction=False):
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=720)
        for y in (30, 100):
            page.draw_line((32, y), (368, y), width=0.6)
        if not rendered:
            for y, phrase in (
                (58, "DPN: Decoupling Partition and Navigation"),
                (79, "for Vehicle Routing Problems"),
            ):
                x = 200 - pdf.get_text_length(phrase, fontsize=14) / 2
                page.insert_text((x, y), phrase, fontsize=14)
        else:
            # BabelDOC's packed CJK runs use separate absolute text matrices.
            page.insert_font(fontname="china-s")
            page.insert_text((75, 58), "x")
            content = (
                "BT /china-s 14 Tf\n"
                + "".join(
                    f"1 0 0 1 75 {720 - y} Tm <{text.encode('utf-16-be').hex()}> Tj\n"
                    for text, y in ((TITLE[:-1], 58), (TITLE[-1:], 79))
                )
                + "ET"
            )
            doc.update_stream(page.get_contents()[-1], content.encode())
            if obstruction:
                page.draw_rect((284, 53, 328, 78), fill=(0, 0, 0))
        doc.save(path)


def test_single_ideograph_fits_an_isolated_title_without_changing_the_original(tmp_path):
    original, target = tmp_path / "src.pdf", tmp_path / "out.pdf"
    framed(original)
    framed(target, rendered=True)
    with pdf.open(target) as doc, pdf.open(original) as source:
        assert TITLE not in doc[0].get_text()
        original_half = source[0].get_pixmap().digest
    assert repair_reflow(original, target) == 1
    assert repair_reflow(original, target) == 0
    editions = assemble_editions(original, target, ["monolingual", "bilingual"])
    for kind, path in editions.items():
        with pdf.open(path) as doc:
            page = doc[0]
            assert TITLE in page.get_text()
            if kind == "bilingual":
                assert page.get_pixmap(clip=pdf.Rect(0, 0, 400, 720)).digest == original_half


@pytest.mark.parametrize(("letters", "expected"), [("ACT", 3), ("ALT", 0)])
def test_detached_initials_require_the_complete_author_acronym(tmp_path, letters, expected):
    source, target = tmp_path / "original.pdf", tmp_path / "out.pdf"
    for path in (source, target):
        with pdf.open() as doc:
            page = doc.new_page()
            title = letters + ": Align Common Terms"
            page.insert_text(
                (40, 80), title if path == source else "Translated heading", fontsize=14
            )
            for word in ("Align", "Common", "Terms"):
                x = 40 + pdf.get_text_length(title[: title.index(word)], fontsize=14)
                page.draw_line(
                    (x, 82), (x + pdf.get_text_length(word[0], fontsize=14), 82), width=0.5
                )
            doc.save(path)
    assert repair_reflow(source, target) == expected
    with pdf.open(target) as doc:
        assert len(doc[0].get_drawings()) == 3 - expected
        assert "Translated heading" in doc[0].get_text()


def test_framed_heading_does_not_move_over_graphics(tmp_path):
    original, target = tmp_path / "src.pdf", tmp_path / "out.pdf"
    framed(original)
    framed(target, rendered=True, obstruction=True)
    before = target.read_bytes()
    assert repair_reflow(original, target) == 0
    assert before == target.read_bytes()


@pytest.mark.parametrize("obstacle", [True, False])
def test_heading_needs_two_matching_rules_and_clear_space(tmp_path, obstacle):
    from scisvc.inspection.rendered import rule_collision_pages

    source, out = tmp_path / "printed.pdf", tmp_path / "translated.pdf"
    for path in (source, out):
        with pdf.open() as doc:
            page = doc.new_page(width=360, height=260)
            for y in (42, 57):
                page.draw_line((24, y), (331, y), width=0.75)
            if path == source:
                page.insert_text((25, 53), "Procedure for a sequence", fontsize=10)
            else:
                font = pdf.Font("cjk")
                page.insert_font(fontname="Head", fontbuffer=font.buffer)
                page.insert_text((25, 48), "x")
                data = "".join(f"{font.has_glyph(ord(c)):04x}" for c in "求解过程")
                doc.update_stream(
                    page.get_contents()[-1],
                    f"BT /Head 10 Tf 1 0 0 1 25 212 Tm <{data}> Tj ET".encode(),
                )
                if obstacle:
                    page.draw_rect((42, 52, 62, 55), fill=(1, 0, 0))
            doc.save(path)
    with pdf.open(out) as doc:
        assert rule_collision_pages(doc) == [1]
        text = doc[0].get_text()
    changes = repair_reflow(source, out)
    assert changes == (0 if obstacle else 1)
    with pdf.open(out) as doc:
        assert doc[0].get_text() == text
        assert rule_collision_pages(doc) == ([1] if obstacle else [])
    assert repair_reflow(source, out) == 0


@pytest.mark.parametrize(
    "case",
    [
        "line",
        "band",
        "split word elsewhere",
        "missing",
        "clear",
        "graphic",
        "lower text",
        "vertical",
        "link",
        "crowded source",
        "ambiguous",
    ],
)
def test_preserve_the_printed_gap_for_one_line_below_a_rule(tmp_path, case):
    from scisvc.translation.formula_boxes import measured_lines

    source, out = tmp_path / "printed.pdf", tmp_path / "translated.pdf"
    font = pdf.Font("cjk")
    phrase = "我们分析了极端天气的区域差异"
    for path in (source, out):
        with pdf.open() as doc:
            page = doc.new_page(width=400, height=260)
            if case == "line":
                page.draw_line((23, 55.5), (368, 55.5), width=0.9)
            elif path == out or case != "missing":
                page.draw_rect((23, 54.7, 368, 55.95), color=None, fill=(0, 0, 0))
            if path == source:
                y = 63.1 if case == "crowded source" else 65
                page.insert_text((34, y), "Regional differences in extreme weather", fontsize=10)
                if case == "split word elsewhere":
                    page.insert_text(
                        (34, 140), "The Sensor7 reading is repeated for comparison.", fontsize=10
                    )
                if case == "ambiguous":
                    page.insert_text((34, 67), "Conflicting row", fontsize=10)
            else:
                page.insert_font(fontname="Body", fontbuffer=font.buffer)
                page.insert_text((34, 64), "x")
                y = 194 if case == "clear" else 196
                lines = [(y, phrase)]
                if case == "split word elsewhere":
                    lines.extend(
                        [(120, "在不同的温度下测量 S"), (104, "ensor7 的读数，并进行比较。")]
                    )
                draws = []
                for pos, line in lines:
                    data = "".join(f"{font.has_glyph(ord(c)):04x}" for c in line)
                    draws.append(f"1 0 0 1 34 {pos} Tm <{data}> Tj")
                doc.update_stream(
                    page.get_contents()[-1],
                    f"BT /Body 10 Tf {' '.join(draws)} ET".encode(),
                )
                if case == "graphic":
                    page.draw_rect((60, 66, 90, 70), fill=(1, 0, 0))
                if case == "lower text":
                    page.insert_text((34, 73), "Next line", fontsize=10)
                if case == "vertical":
                    page.insert_text((60, 78), "AB", fontsize=10, rotate=90)
                if case == "link":
                    page.insert_link(
                        {
                            "kind": pdf.LINK_URI,
                            "uri": "https://example.org/",
                            "from": pdf.Rect(48, 56, 76, 66),
                        }
                    )
            doc.save(path)

    before = out.read_bytes()
    change = case in {"line", "band", "split word elsewhere"}
    assert repair_reflow(source, out) == int(change)
    if not change:
        assert out.read_bytes() == before
        return
    with pdf.open(out) as doc:
        page = doc[0]
        if case == "split word elsewhere":
            assert len(page.search_for("Sensor7")) == 1
            assert page.get_text().splitlines()[0] == phrase
        else:
            assert page.get_text().strip() == phrase
        assert len(page.search_for(phrase)) == 1
        assert min(c["bbox"][1] for c, _ in measured_lines(page)[0]) == pytest.approx(
            57.68, abs=0.05
        )
    assert repair_reflow(source, out) == 0


@pytest.mark.parametrize("case", ["complete", "cropped", "missing bottom", "link", "excess"])
def test_overhanging_cell_keeps_its_formula_and_proves_the_source_frame(tmp_path, case):
    from scisvc.inspection.rendered import rule_collision_pages

    orig, out = tmp_path / "orig.pdf", tmp_path / "out.pdf"
    for path in (orig, out):
        with pdf.open() as doc:
            page = doc.new_page(width=360, height=260)
            if case == "cropped":
                page.set_cropbox(pdf.Rect(11, 9, 354, 249))
            right = 171 if case == "excess" else 179
            page.draw_line((30, 40), (right, 40), width=0.5)
            page.draw_line((30, 40), (30, 155), width=0.5)
            if path == orig:
                page.insert_text((35, 65), "A short title")
            else:
                page.insert_text(
                    (40, 65), "查询条件和标点都要留在表格内", fontname="china-s", fontsize=10
                )
                page.draw_line((69, 54), (82, 54), width=0.35)
            page.draw_line((right, 40), (right, 155), width=0.5)
            if not (case == "missing bottom" and path == orig):
                page.draw_line((30, 155), (right, 155), width=0.5)
            page.insert_text((200, 65), "Other cell")
            if case == "link" and path == out:
                page.insert_link(
                    {
                        "kind": pdf.LINK_URI,
                        "uri": "https://example.org/",
                        "from": pdf.Rect(64, 52, 90, 68),
                    }
                )
            page.clean_contents()
            doc.save(path)
    with pdf.open(out) as doc:
        text = doc[0].get_text()
        assert rule_collision_pages(doc) == [1]
        other = doc[0].get_pixmap(clip=pdf.Rect(188, 0, 360, 260)).digest
    before = out.read_bytes()
    edits = repair_reflow(orig, out)
    if case not in {"complete", "cropped"}:
        assert edits == 0 and out.read_bytes() == before
        return
    assert edits == 1 and not repair_reflow(orig, out)
    with pdf.open(out) as doc:
        assert doc[0].get_text() == text
        assert doc[0].get_pixmap(clip=pdf.Rect(188, 0, 360, 260)).digest == other
        assert not rule_collision_pages(doc)
