"""Document-level colours are lost by page-only copying and Form XObjects."""

import pymupdf
import pytest
from PIL import ImageCms
from scripts.edition_checks import compare_editions, editions_match

from scisvc.errors import ServiceError
from scisvc.links import _restore_source_toc, restore_source_links
from scisvc.preflight import _copy_selection_links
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


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_rotated_annotations_survive_selection_and_both_final_frames(tmp_path, angle):
    # Set up the reference in ordinary PDF coordinates first. Rotate, crop
    # and scale the two pages independently, then read the publisher PDF
    # back as a viewer would. Neither destination has the anchor page's size.
    original = tmp_path / "original.pdf"
    selected = tmp_path / "selected.pdf"
    mono = tmp_path / "translated.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page(width=400, height=620)
        doc.new_page(width=500, height=790).insert_text((70, 102), "References")
        page = doc[1]
        page.insert_text((83, 174), "See [28]")
        page.insert_link(
            {
                "kind": pymupdf.LINK_GOTO,
                "page": 2,
                "to": pymupdf.Point(70, 100),
                "from": page.search_for("[28]")[0],
            }
        )
        doc.set_toc([[1, "References", 3, 100]])
        doc[1].set_cropbox(pymupdf.Rect(20, 25, 390, 610))
        doc[2].set_cropbox(pymupdf.Rect(35, 40, 480, 765))
        doc[1].set_rotation(angle)
        doc[2].set_rotation((angle + 90) % 360)
        doc.xref_set_key(doc.page_xref(1), "UserUnit", "1.25")
        doc.xref_set_key(doc.page_xref(2), "UserUnit", "1.5")
        doc.save(original)

    with pymupdf.open(original) as doc, pymupdf.open() as subset:
        (reference,) = doc[1].get_links()
        bookmark = doc.get_toc(False)[0][3]["to"]
        left, right = doc[1].rect.width, doc[2].rect.width
        subset.insert_pdf(doc, from_page=1, to_page=2, links=False)
        subset.save(mono)
        assert _copy_selection_links(doc, subset, 1) == []
        assert _restore_source_toc(doc, subset, first_source_page=1) == 1
        subset.save(selected)

    editions = assemble_editions(selected, mono, ["monolingual", "bilingual"])
    restore_source_links(selected, editions, first_source_page=0)
    checks = compare_editions(original, mono, editions["bilingual"], first=2)
    assert editions_match(checks, range(2, 4)), checks
    for path in (selected, mono, editions["bilingual"]):
        with pymupdf.open(path) as doc:
            links = sorted(doc[0].get_links(), key=lambda link: link["from"].x0)
            assert len(links) == (2 if path == editions["bilingual"] else 1)
            for side, link in enumerate(links):
                assert link["page"] == 1
                assert tuple(link["to"]) == pytest.approx(
                    (reference["to"].x + side * right, reference["to"].y), abs=0.01
                )
                box = pymupdf.Rect(reference["from"]) + (side * left, 0, side * left, 0)
                assert tuple(link["from"]) == pytest.approx(tuple(box), abs=0.02)
            (entry,) = doc.get_toc(False)
            assert entry[:3] == [1, "References", 2]
            assert tuple(entry[3]["to"]) == pytest.approx(tuple(bookmark), abs=0.01)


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
