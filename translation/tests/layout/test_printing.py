"""Document-level colours are lost by page-only copying and Form XObjects."""

import pymupdf
import pytest
from PIL import ImageCms

from scisvc.printing import output_profile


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
