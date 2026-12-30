"""Small original and reflowed documents, including the engine's absolute text matrices."""

import pymupdf as pdf
import pytest

from scisvc.translation.rules import repair_reflow


def _document(path, rows, *, mark_on_letter=False, obstruct=False):
    with pdf.open() as doc:
        page = doc.new_page(width=410, height=420)
        page.insert_font(fontname="helv")
        page.insert_text((45, 75), "anchor")
        stream = ["BT /helv 10 Tf"]
        for i, text in enumerate(rows):
            x, y = 45, 345 - 15 * i
            for c in text:
                stream.append(f"1 0 0 1 {x:.4f} {y} Tm <{ord(c):02X}> Tj")
                if not (mark_on_letter and c == "¨"):
                    x += pdf.get_text_length(c, fontname="helv", fontsize=10)
        doc.update_stream(page.get_contents()[-1], ("\n".join(stream) + "\nET").encode())
        if obstruct:
            page.draw_rect((187, 67, 193, 76), fill=(1, 0, 0))
        doc.save(path)


@pytest.mark.parametrize("barrier", ["none", "wrong author", "diagram", "short column"])
def test_move_only_a_confirmed_suffix_into_unoccupied_space(tmp_path, barrier):
    src, dst = tmp_path / "src.pdf", tmp_path / "out.pdf"
    _document(
        src,
        [
            "The paper by Miller et al., 2024"
            if barrier == "wrong author"
            else "The paper by Hoffmann et al., 2024"
        ],
    )
    first = "Experimental evidence (Hoffma"
    second = "nn et al., 2024) has been independently reproduced."
    if barrier == "short column":
        second = "nn et al., 2024) varies."
    _document(dst, [first, second], obstruct=barrier == "diagram")
    before = dst.read_bytes()
    copies = {"monolingual": dst}
    if barrier != "none":
        assert repair_reflow(src, copies) == 0
        assert before == dst.read_bytes()
        return
    assert repair_reflow(src, copies) == 1
    assert repair_reflow(src, copies) == 0
    with pdf.open(dst) as doc:
        text = doc[0].get_text().splitlines()
        assert text[0].rstrip().endswith("Hoffmann")
        assert text[1].startswith("et al.,")
        assert abs(doc[0].search_for("et al.")[0].x0 - 45) < 0.1


@pytest.mark.parametrize("overlaid", [True, False])
def test_an_accent_needs_the_original_overprint_and_letter_context(tmp_path, overlaid):
    src, dst = tmp_path / "src.pdf", tmp_path / "out.pdf"
    _document(src, ["Prior result (M¨uller et al., 2019)"], mark_on_letter=overlaid)
    _document(dst, ["Prior result (M ¨ uller et al., 2019)"])
    paths = {"monolingual": dst}
    assert repair_reflow(src, paths) == int(overlaid)
    with pdf.open(dst) as doc:
        glyphs = [(chr(i), x) for s in doc[0].get_texttrace() for i, _, (x, _), _ in s["chars"]]
        accent = next(x for char, x in glyphs if char == "¨")
        letter = next(x for char, x in glyphs if char == "u" and x > 104)
        assert (abs(accent - letter) < 0.05) == overlaid


def test_the_first_initial_of_a_verified_surname_can_end_the_line(tmp_path):
    src, dst = tmp_path / "src.pdf", tmp_path / "out.pdf"
    _document(src, ["Work by Morgan et al., 2026"])
    _document(dst, ["Experimental results from (M", "organ et al., 2026) were recently confirmed."])
    assert repair_reflow(src, {"monolingual": dst}) == 1
    with pdf.open(dst) as doc:
        assert doc[0].get_text().splitlines()[0].rstrip().endswith("Morgan")
