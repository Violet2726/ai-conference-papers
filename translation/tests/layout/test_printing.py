"""Document-level colours are lost by page-only copying and Form XObjects."""

import pymupdf
import pytest
from PIL import ImageCms
from scripts.edition_checks import compare_editions, editions_match

from scisvc.errors import ServiceError
from scisvc.links import restore_source_links
from scisvc.printing import output_profile
from scisvc.translation.engine import assemble_editions


@pytest.fixture(scope="module")
def rgb():
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def _indirect(doc, content):
    ref = doc.get_new_xref()
    doc.update_object(ref, content)
    return ref


def _source(doc, data, *, purpose="GTS_PDFX", attributes="/N 3", copies=1):
    doc.new_page()
    stream = _indirect(doc, f"<<{attributes}>>")
    doc.update_stream(stream, data)
    intent = _indirect(
        doc,
        f"<</S/{purpose}/DestOutputProfile {stream} 0 R/OutputConditionIdentifier(Private)>>",
    )
    intents = _indirect(doc, "[" + f"{intent} 0 R " * copies + "]")
    doc.xref_set_key(doc.pdf_catalog(), "OutputIntents", f"{intents} 0 R")


def test_colour_survives_reassembly_without_old_object_references(rgb):
    with pymupdf.open() as source, pymupdf.open() as target:
        _source(source, rgb)
        profile = output_profile(source)
        assert profile and profile.data == rgb and profile.channels == 3
        target.insert_pdf(source)
        assert output_profile(target) is None
        assert profile.install(target)
        count = target.xref_length()
        assert not profile.install(target)
        assert target.xref_length() == count
        with pymupdf.open(stream=target.tobytes(garbage=4), filetype="pdf") as edition:
            assert output_profile(edition) == profile
            assert "Private" not in edition.xref_get_key(edition.pdf_catalog(), "OutputIntents")[1]


def test_ambiguous_external_or_inconsistent_profiles_do_not_propagate(rgb):
    for data, options in [
        (rgb, {"copies": 2}),
        (rgb, {"purpose": "Other"}),
        (rgb, {"attributes": "/N 3/F(other-file)"}),
        (rgb, {"attributes": "/N 4"}),
        (rgb[:80], {}),
        (rgb + b"trailer", {}),
        (rgb.replace(b"acsp", b"none"), {}),
        (b"\xff\xff\xff\xff" + rgb[4:], {}),
        (b"bad", {}),
    ]:
        with pymupdf.open() as doc:
            _source(doc, data, **options)
            assert output_profile(doc) is None


def test_spreads_reuse_exact_printed_pages_after_crop_rotation_and_colour_restore(tmp_path, rgb):
    original, translation = tmp_path / "original.pdf", tmp_path / "translated.pdf"
    for path, label in ((original, "Source"), (translation, "Translation")):
        with pymupdf.open() as doc:
            if path == original:
                _source(doc, rgb)
                doc.delete_page(0)
            for angle in (0, 90, 180, 270):
                page = doc.new_page(width=336.29, height=664.62)
                page.insert_text((30, 75.1), label)
                page.insert_text((72, 498.345), "28.5%")
                page.draw_rect((127, 194, 216, 343), fill=(0.42, 0.85, 0.4))
                page.set_cropbox(pymupdf.Rect(21, 36, 291.72, 621.123))
                page.set_rotation(angle)
            doc.save(path)
    source_bytes = original.read_bytes()
    editions = assemble_editions(original, translation, ["monolingual", "bilingual"])
    restore_source_links(original, editions, first_source_page=0)
    checks = compare_editions(original, translation, editions["bilingual"], first=1)
    assert original.read_bytes() == source_bytes
    assert editions_match(checks, range(1, 5))
    for side, path in (("original", original), ("translation", translation)):
        assert all(row[side]["different_pixels"] == 0 for row in checks)
        with pymupdf.open(path) as doc:
            assert [page.rotation for page in doc] == [0, 90, 180, 270]
            assert output_profile(doc).data == rgb
    with pymupdf.open(editions["bilingual"]) as doc:
        assert output_profile(doc).data == rgb
        assert all(
            page.get_text().split() == ["Source", "28.5%", "Translation", "28.5%"] for page in doc
        )


@pytest.mark.parametrize("damage", ["short", "resized"])
def test_spread_assembly_rejects_page_mismatch_before_publishing(tmp_path, damage):
    original, translation = tmp_path / "original.pdf", tmp_path / "translated.pdf"
    for path in (original, translation):
        with pymupdf.open() as doc:
            doc.new_page().insert_text((36, 36), "First")
            if path == original or damage != "short":
                doc.new_page(width=595 if path == original else 620).insert_text((36, 36), "Last")
            doc.save(path)
    with pytest.raises(ServiceError) as error:
        assemble_editions(original, translation, ["bilingual"])
    assert error.value.code == "OUTPUT_COVERAGE_FAILED"
    assert set(tmp_path.iterdir()) == {original, translation}
