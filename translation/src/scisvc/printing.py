"""Preserve page geometry and passive colour profiles across PDF assembly."""

from dataclasses import dataclass

import numpy as np
from pymupdf import Matrix, Rect, mupdf

_INTENTS = {"GTS_PDFA1", "GTS_PDFX", "ISO_PDFE1"}
_CHANNELS = {b"GRAY": 1, b"RGB ": 3, b"CMYK": 4}
_MAX_PROFILE = 8 << 20


def _pixel_origin(value: float) -> float:
    # MuPDF maps page origins to float32 before rasterizing. Rounding
    # below a grid line puts an aligned rule in the preceding pixel.
    point = np.float32(value)
    if float(point) < value:
        point = np.nextafter(point, np.float32(np.inf))
    return float(point)


def display_matrix(page) -> Matrix:
    """Map native PDF coordinates to the displayed crop, including /Rotate and /UserUnit."""
    view = mupdf.FzMatrix()
    mupdf.pdf_page_transform(mupdf.pdf_page_from_fz_page(page.this), mupdf.FzRect(), view)
    return Matrix(view.a, view.b, view.c, view.d, view.e, view.f)


def place_page(spread, page, x: float) -> None:
    """Place a vector page with its original crop and rotation, without fitting it again."""
    view = display_matrix(page)
    width, height = page.rect.width, page.rect.height
    # show_pdf_page copies the unrotated content and its dependencies.
    # Only the new wrapper gets a transform. Fitting by the centre of
    # a fractional rectangle would round the origin and scale separately.
    if page.rotation:
        page.set_rotation(0)
    inner = spread.show_pdf_page(Rect(x, 0, x + width, height), page.parent, page.number)
    ref = next(parent for obj, _, parent, _ in spread.get_xobjects() if obj == inner)
    doc = mupdf.pdf_document_from_fz_document(spread.parent.this)
    wrapper = mupdf.pdf_load_object(doc, ref)
    # Convert the top-left display frame to the sheet's bottom-left PDF frame.
    matrix = mupdf.FzMatrix(
        view.a, -view.b, view.c, -view.d, _pixel_origin(x + view.e), -_pixel_origin(view.f - height)
    )
    mupdf.pdf_dict_put_matrix(wrapper, mupdf.pdf_new_name("Matrix"), matrix)


@dataclass(frozen=True, slots=True)
class OutputProfile:
    purpose: str
    channels: int
    data: bytes

    def install(self, document) -> bool:
        catalog = document.pdf_catalog()
        if document.xref_get_key(catalog, "OutputIntents")[0] != "null":
            return False
        # Never graft the source dictionary. Private printer metadata and
        # references to pages outside the selected range have no place here.
        ref = document.get_new_xref()
        document.update_object(ref, f"<</N {self.channels}>>")
        document.update_stream(ref, self.data)
        document.xref_set_key(
            catalog,
            "OutputIntents",
            f"[<</Type/OutputIntent/S/{self.purpose}/DestOutputProfile {ref} 0 R "
            "/OutputConditionIdentifier(Embedded ICC)>>]",
        )
        return True


def output_profile(source) -> OutputProfile | None:
    """Read a single embedded ICC profile in the isolated parser or worker."""
    try:
        pdf = mupdf.pdf_document_from_fz_document(source.this)
        intents = mupdf.pdf_dict_getp(mupdf.pdf_trailer(pdf), "Root/OutputIntents")
        if mupdf.pdf_array_len(intents) != 1:
            return None
        intent = mupdf.pdf_array_get(intents, 0)
        purpose = mupdf.pdf_to_name(mupdf.pdf_dict_gets(intent, "S"))
        profile = mupdf.pdf_dict_gets(intent, "DestOutputProfile")
        if purpose not in _INTENTS or not mupdf.pdf_is_stream(profile):
            return None
        ref = mupdf.pdf_to_num(profile)
        if "F" in source.xref_get_keys(ref):
            return None

        # Bound the decoded stream before consulting the colour engine. The
        # ICC length includes its four-byte prefix. Probe one byte past it.
        stream = mupdf.pdf_open_stream(profile)
        size = mupdf.fz_read_uint32(stream)
        if not 132 <= size <= _MAX_PROFILE:
            return None
        body = bytearray(size - 4 + 1)
        if mupdf.fz_read(stream, mupdf.python_buffer_data(body), len(body)) != size - 4:
            return None
        data = size.to_bytes(4, "big") + body[:-1]
        channels = _CHANNELS.get(data[16:20])
        if not channels or data[36:40] != b"acsp":
            return None
        if source.xref_get_key(ref, "N") != ("int", str(channels)):
            return None
        space = mupdf.pdf_document_output_intent(pdf)
        if space and mupdf.fz_colorspace_is_icc(space) and mupdf.fz_colorspace_n(space) == channels:
            return OutputProfile(purpose, channels, data)
    except (mupdf.FzErrorBase, ValueError, RuntimeError):
        # A malformed optional colour hint should not block readable pages.
        pass
    return None
