"""Read real Type 1 character codes and compare the two panels independently."""

from collections import Counter

import pymupdf as pdf
import pytest

from scisvc.errors import ServiceError
from scisvc.inspection.pages import OutputPages, SourcePages
from scisvc.translation.document import DocumentContext
from scisvc.translation.font_maps import prepare_font_maps, restore_font_files, restore_font_maps


def _fixture(path, translated="0B2020", *, facing=False):
    with pdf.open() as doc:
        page = doc.new_page(width=360 if facing else 180, height=100)
        font = page.insert_font(fontname="helv")
        # These characters use the embedded code space, including
        # ASCII whitespace. An unused code and a word ligature are controls.
        doc.xref_set_key(font, "Encoding", "<</Differences [11 /alpha /fi /gamma 32 /xi]>>")
        content = doc.get_new_xref()
        doc.update_object(content, "<<>>")
        panels = [(20, "0B2020"), (200, translated)] if facing else [(20, translated)]
        doc.update_stream(
            content,
            " ".join(f"BT /helv 12 Tf {x} 50 Td <{codes}> Tj ET" for x, codes in panels).encode(),
        )
        page.set_contents(content)
        doc.save(path)
        return font


@pytest.fixture
def math_face(monkeypatch):
    from babeldoc.format.pdf.document_il.utils import formular_helper

    # The portable test uses a built-in font with a custom PDF encoding.
    monkeypatch.setattr(formular_helper, "is_formulas_font", lambda name, _: name == "Helvetica")


def test_control_bytes_in_math_font_use_only_symbols_seen_in_print(math_face, tmp_path):
    original, projected = tmp_path / "source.pdf", tmp_path / "projected.pdf"
    font = _fixture(original)
    with pdf.open(original) as doc:
        source = DocumentContext.read(doc).source
        assert source.symbol_faces == {"Helvetica": {"α", "ξ"}}
        assert source.math_symbols[1] == Counter("αξξ")
        ink = doc[0].get_pixmap().samples
        text = doc[0].get_text()
    digest = original.read_bytes()
    maps = prepare_font_maps(original, projected, source.comma_faces, source.symbol_faces)
    assert original.read_bytes() == digest
    with pdf.open(projected) as doc:
        assert len(doc) == 1 and doc[0].get_pixmap().samples == ink
        assert doc[0].get_text() == text
        cmap = doc.xref_stream(int(doc.xref_get_key(font, "ToUnicode")[1].split()[0]))
        assert b"2 beginbfchar\n<0B> <03B1>\n<20> <03BE>\nendbfchar" in cmap
    # The existing ToUnicode has priority even if other glyphs are observed.
    assert not prepare_font_maps(projected, tmp_path / "other.pdf", {}, source.symbol_faces)
    restore_font_files([projected], maps)
    with pdf.open(projected) as doc:
        assert doc.xref_get_key(font, "ToUnicode")[0] == "null"
        assert doc[0].get_text() == text
        assert doc[0].get_pixmap().samples == ink


def test_letters_in_ordinary_prose_are_not_a_formula_witness(tmp_path):
    path = tmp_path / "source.pdf"
    _fixture(path)
    with pdf.open(path) as doc:
        source = DocumentContext.read(doc).source
    assert not source.math_symbols and not source.symbol_faces
    assert not prepare_font_maps(path, tmp_path / "other.pdf", {}, source.symbol_faces)


def test_deduplicated_stream_requires_the_same_inverse_for_every_font(tmp_path):
    original, copy, packed = (tmp_path / name for name in ("a.pdf", "b.pdf", "c.pdf"))
    with pdf.open() as doc:
        page = doc.new_page()
        for name in ("helv", "symb"):
            ref = page.insert_font(fontname=name)
            doc.xref_set_key(ref, "Encoding", "<< /Differences [32 /xi] >>")
        stream = doc.get_new_xref()
        doc.update_object(stream, "<<>>")
        doc.update_stream(stream, b"BT /helv 12 Tf 20 50 Td <20> Tj /symb 12 Tf <20> Tj ET")
        page.set_contents(stream)
        doc.save(original)
    maps = prepare_font_maps(original, copy, {}, {"Helvetica": {"ξ"}, "Symbol": {"ξ"}})
    assert len(maps) == 2
    with pdf.open(copy) as doc:
        doc.save(packed, garbage=4, deflate=True)
    with pdf.open(packed) as doc:
        assert len({doc.xref_get_key(f[0], "ToUnicode") for f in doc[0].get_fonts()}) == 1
        one = next(iter(maps))
        for ambiguous in ({one: None}, {**maps, one: b"original"}):
            with pytest.raises(ServiceError, match="invalid"):
                restore_font_maps(doc, ambiguous)
        assert restore_font_maps(doc, maps) == 2
        assert all(doc.xref_get_key(f[0], "ToUnicode")[0] == "null" for f in doc[0].get_fonts())


@pytest.mark.parametrize("facing", [True, False])
@pytest.mark.parametrize("codes,missing", [("200B20", []), ("0B20", [1]), ("0B200D", [1])])
def test_a_repeated_symbol_needs_every_copy_on_the_translated_side(
    tmp_path, facing, codes, missing
):
    output = tmp_path / "result.pdf"
    _fixture(output, codes, facing=facing)
    source = SourcePages(texts=["αξξ"], widths=[180], math_symbols={1: Counter("αξξ")})
    result = OutputPages.read(output, source, "bilingual" if facing else "monolingual", False)
    assert result.missing_symbols == missing
