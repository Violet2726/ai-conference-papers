"""Check the rendered glyphs, original file, and reversible extraction mapping together."""

from collections import Counter

import pymupdf as pdf
import pytest

from scisvc.errors import ServiceError
from scisvc.inspection.fidelity import script_delimiters
from scisvc.translation.document import DocumentContext
from scisvc.translation.font_maps import _variant, prepare_font_maps, restore_font_maps


def _sample(file, ordinary=False):
    with pdf.open() as d:
        p = d.new_page(width=240, height=100)
        p.insert_text((20, 50), "x", fontname="tiit", fontsize=12)
        ref = p.insert_font(fontname="helv")
        p.insert_text((26, 52), "j,i", fontname="helv", fontsize=8)
        if ordinary:
            p.insert_text((90, 50), "m,n", fontname="helv", fontsize=9)
        m = d.get_new_xref()
        d.update_object(m, "<<>>")
        d.update_stream(
            m,
            b"1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
            b"3 beginbfchar\n<69> <0069>\n<6A> <006A>\n<2C> <002C>\nendbfchar\n",
        )
        d.xref_set_key(ref, "ToUnicode", f"{m} 0 R")
        d.save(file)
        return m


def test_index_comma_projection_preserves_ink_and_restores_the_original_mapping(tmp_path):
    src = tmp_path / "source.pdf"
    ref = _sample(src)
    original = src.read_bytes()
    with pdf.open(src) as document:
        faces = DocumentContext.read(document).source.comma_faces
        ink = document[0].get_pixmap().samples
        cmap = document.xref_stream(ref)
        assert "xj,i" in document[0].get_text()
    projection = tmp_path / "render.pdf"
    maps = prepare_font_maps(src, projection, faces)
    assert len(maps) == 1 and src.read_bytes() == original
    with pdf.open(projection) as pdf_in:
        assert "xj，i" in pdf_in[0].get_text()
        assert pdf_in[0].get_pixmap().samples == ink
    with pdf.open(projection) as pdf_in:
        assert restore_font_maps(pdf_in, maps) == 1
        assert pdf_in.xref_stream(ref) == cmap
        assert "xj,i" in pdf_in[0].get_text()
        assert pdf_in[0].get_pixmap().samples == ink
    with pdf.open(src) as pdf_in, pytest.raises(ServiceError, match=".+") as exc:
        restore_font_maps(pdf_in, maps)
    assert exc.value.code == "OUTPUT_INVALID"


def test_prose_sharing_the_font_and_ambiguous_maps_stay_literal(tmp_path):
    src = tmp_path / "original.pdf"
    _sample(src, True)
    with pdf.open(src) as doc:
        faces = DocumentContext.read(doc).source.comma_faces
    assert faces == {"Helvetica": False}
    assert not prepare_font_maps(src, tmp_path / "copy.pdf", faces)
    assert not (tmp_path / "copy.pdf").exists()
    record = b"1 beginbfchar\n<02> <002C>\nendbfchar\n"
    for ambiguous in (
        record + record,
        record + b"<FF0C>",
        b"1 beginbfrange\n<02> <002C>\nendbfrange",
        b"<02> <002C>",
    ):
        assert _variant(ambiguous) is None


def test_alarm_requires_the_same_subscripts_with_a_lost_separator():
    source = Counter(["pn,k", "pn,k", "pnk"])
    assert script_delimiters(source, Counter(["pn,k", "pnk", "pnk"]))
    assert script_delimiters(source, Counter(["pn,k", "pnk", "pnk,"]))
    assert not script_delimiters(source, source)
    assert not script_delimiters(source, Counter(["pn,k", "pnk"]))
    assert not script_delimiters(source, Counter(["pn,k", "pnk", "pk,n"]))


def test_index_restoration_covers_every_copy_and_rejects_a_different_font(tmp_path):
    from scisvc.translation.font_maps import restore_font_files

    src, projected, dual = [tmp_path / f"{name}.pdf" for name in ("source", "temporary", "dual")]
    _sample(src)
    maps = prepare_font_maps(src, projected, {"Helvetica": True})
    assert maps
    with pdf.open(projected) as first, pdf.open(projected) as second, pdf.open() as doc:
        doc.insert_pdf(first)
        doc.insert_pdf(second)
        doc.save(dual)
    with pdf.open(projected) as doc:
        other = {("Other", kind, data): original for (_, kind, data), original in maps.items()}
        with pytest.raises(ServiceError):
            restore_font_maps(doc, other)
    restore_font_files([projected, dual], maps)
    for path in (projected, dual):
        with pdf.open(path) as doc:
            assert all(page.get_text().strip() == "xj,i" for page in doc)
            assert not doc.is_repaired


def test_tight_index_in_a_math_font_can_share_an_affiliation_separator(monkeypatch):
    from babeldoc.format.pdf.document_il.utils import formular_helper

    from scisvc.inspection import pages
    from scisvc.inspection.pages import SourcePages

    def line(text, size=7, y=12, family="math"):
        font = {"font": family, "size": size, "flags": 0}
        return [
            (
                {
                    "c": ch,
                    "bbox": (20 + i * 4, y - 5, 24 + i * 4, y + 1),
                    "origin": (20 + i * 4, y),
                },
                font,
            )
            for i, ch in enumerate(text)
        ]

    monkeypatch.setattr(formular_helper, "is_formulas_font", lambda name, _: name == "math")
    monkeypatch.setattr(pages, "glyph_lines", lambda page: iter(page))
    monkeypatch.setattr(pages, "wide_accents", lambda *args: Counter())
    # Simulate a separate extraction line for the lower script.
    x = line("x", 10, 20, "italic")
    idx = line("j,i", 7, 22)
    for part, _ in idx:
        part["origin"] = (part["origin"][0] + 4, 22)
        a, b, c, d = part["bbox"]
        part["bbox"] = (a + 4, b, c + 4, d)
    page = SourcePages()
    flags = {}
    page.read_marks([line("2,4")], comma_faces=flags)
    assert not flags
    page.read_marks([x, idx], comma_faces=flags)
    assert flags == {"math": True}
    page.read_marks([line("text, text")], comma_faces=flags)
    page.read_marks([x, idx], comma_faces=flags)
    assert flags == {"math": False}


@pytest.mark.parametrize("differences", ["44 /comma", "44 /comma 91 /comma", "44 /comma 44 /comma"])
def test_explicit_type1_comma_projection_is_sparse_and_reversible(tmp_path, differences):
    from scisvc.translation.font_maps import restore_font_files

    src, projected = tmp_path / "source.pdf", tmp_path / "projected.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        font = page.insert_font(fontname="helv")
        page.insert_text((20, 50), "x", fontname="tiit", fontsize=12)
        page.insert_text((26, 52), "j,i", fontname="helv", fontsize=8)
        doc.xref_set_key(
            font,
            "Encoding",
            f"<</Type/Encoding/BaseEncoding/WinAnsiEncoding/Differences[{differences}]>>",
        )
        doc.save(src)
    with pdf.open(src) as doc:
        assert doc.xref_get_key(font, "ToUnicode")[0] == "null"
        faces = DocumentContext.read(doc).source.comma_faces
        assert faces == {"Helvetica": True}
        text = doc[0].get_text()
        ink = doc[0].get_pixmap().samples
    maps = prepare_font_maps(src, projected, faces)
    if differences.count("/comma") > 1:
        assert not maps and not projected.exists()
        return
    assert len(maps) == 1
    with pdf.open(projected) as doc:
        assert "xj，i" in doc[0].get_text()
        assert doc[0].get_pixmap().samples == ink
    restore_font_files([projected], maps)
    with pdf.open(projected) as doc:
        assert doc.xref_get_key(font, "ToUnicode")[0] == "null"
        assert doc[0].get_text() == text
        assert doc[0].get_pixmap().samples == ink


def test_only_an_attached_math_separator_in_a_printed_result_qualifies(monkeypatch):
    from babeldoc.format.pdf.document_il.utils import formular_helper

    from scisvc.inspection.pages import _numeric_comma

    monkeypatch.setattr(formular_helper, "is_formulas_font", lambda name, _: name == "symbol")

    def example(prefix, *, real_space=False, shift=0):
        chars = []
        for i, sym in enumerate(prefix + " 73, 004"):
            x, y = i * 4, 20 + shift * (i >= 5)
            synthetic = sym == " " and not real_space
            chars.append(
                (
                    {
                        "c": sym,
                        "bbox": (x, y - 9, x + 2, y + 1),
                        "origin": (x, y),
                        "synthetic": synthetic,
                    },
                    {"font": "symbol" if sym == "," else "roman", "size": 10},
                )
            )
        return _numeric_comma(chars, 4)

    assert example("=")
    assert not example(":")
    assert not example("=", real_space=True)
    assert not example("=", shift=2)
