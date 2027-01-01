"""Preserve a passive document colour profile across PDF page assembly."""

from dataclasses import dataclass

from pymupdf import mupdf

_INTENTS = {"GTS_PDFA1", "GTS_PDFX", "ISO_PDFE1"}
_CHANNELS = {b"GRAY": 1, b"RGB ": 3, b"CMYK": 4}
_MAX_PROFILE = 8 << 20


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
