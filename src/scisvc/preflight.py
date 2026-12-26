"""Run only inside the per-input sandbox. stdout contains one bounded result, never PDF text."""

from __future__ import annotations

import json
import sys

import pymupdf

from scisvc.links import _restore_source_toc, web_link


def _opening_view(doc, xref: int) -> bool:
    """Allow passive page destinations such as a LaTeX first-page fit, never chained actions."""
    if xref != doc.pdf_catalog():
        return False
    kind, _ = doc.xref_get_key(xref, "OpenAction")
    if kind == "array":
        return True
    return (
        doc.xref_get_key(xref, "OpenAction/S") == ("name", "/GoTo")
        and doc.xref_get_key(xref, "OpenAction/D")[0] == "array"
        and doc.xref_get_key(xref, "OpenAction/Next")[0] == "null"
    )


def _copy_selection_links(doc, selected, offset: int) -> list[int]:
    """Rebuild safe links only. Destinations outside the preview stay outside it."""
    missing: set[int] = set()
    for index in range(selected.page_count):
        target = selected[index]
        for link in doc[index + offset].get_links():
            kind = link.get("kind")
            if kind == pymupdf.LINK_URI and web_link(link.get("uri")):
                item = dict(kind=kind, uri=link["uri"])
            elif (
                kind in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED)
                and type(link.get("page")) is int
                and 0 <= link["page"] < doc.page_count
            ):
                # A preview has no pages beyond its requested range. These links
                # are intentionally excluded, unlike a lost in-range jump.
                if not offset <= link["page"] < offset + selected.page_count:
                    continue
                item = dict(
                    kind=pymupdf.LINK_GOTO,
                    page=link["page"] - offset,
                    to=link.get("to") or pymupdf.Point(0, 0),
                )
            else:
                missing.add(index + 1)
                continue
            item["from"] = link["from"]
            try:
                target.insert_link(item)
            except (TypeError, ValueError, RuntimeError):
                missing.add(index + 1)
    return sorted(missing)


def inspect(payload: dict) -> dict:
    with pymupdf.open("/input.pdf", filetype="pdf") as doc:
        if (
            not doc.is_pdf
            or doc.is_encrypted
            or doc.needs_pass
            or not doc.page_count
            or doc.is_repaired
        ):
            return {"error": "INVALID_PDF"}
        if doc.page_count > payload["max_pages"]:
            return {"error": "PDF_PAGE_LIMIT_EXCEEDED"}
        if doc.embfile_count() or doc.is_form_pdf or doc.xref_length() > 250000:
            return {"error": "INVALID_PDF"}
        # Restrict interactive content and check page geometry before rendering or extraction.
        for xref in range(1, doc.xref_length()):
            keys = set(doc.xref_get_keys(xref))
            if keys & {
                "JS",
                "JavaScript",
                "Launch",
                "RichMediaContent",
                "AA",
                "XFA",
                "EmbeddedFiles",
            }:
                return {"error": "INVALID_PDF"}
            if "OpenAction" in keys and not _opening_view(doc, xref):
                return {"error": "INVALID_PDF"}
            if "S" in keys and doc.xref_get_key(xref, "S")[1] in {
                "/JavaScript",
                "/Launch",
                "/SubmitForm",
                "/ImportData",
            }:
                return {"error": "INVALID_PDF"}
        start = payload.get("first", 1)
        last = payload.get("last", doc.page_count)
        if start < 1 or start > last or last > doc.page_count:
            return {"error": "PAGE_RANGE_OUT_OF_BOUNDS"}
        visible = 0
        for i in range(start - 1, last):
            page = doc[i]
            if not (32 <= page.rect.width <= 3000 and 32 <= page.rect.height <= 3000):
                return {"error": "INVALID_PDF"}
            text = page.get_text("text", flags=pymupdf.TEXTFLAGS_TEXT)
            if len(text) > 500000:
                return {"error": "WORKER_RESOURCE_LIMIT"}
            if any(ch.isalpha() for ch in text):
                visible += 1
        if not visible:
            return {"error": "UNSUPPORTED_SCANNED_PDF"}
        result = {"pages": doc.page_count, "text_pages": visible}
        if payload.get("mode") == "extract":
            if start > 1:
                # Carry structural context across a selection as booleans only.
                # Page text and metadata outside the range never reach the renderer.
                from scisvc.classification.bibliography import bibliography_selection_state
                from scisvc.translation.document import _bibliography_spans

                inside, only = bibliography_selection_state(_bibliography_spans(doc), start, last)
                result.update(starts_in_references=inside, references_only=only)
            with pymupdf.open() as selected:
                selected.insert_pdf(
                    doc,
                    from_page=start - 1,
                    to_page=last - 1,
                    links=False,
                    annots=False,
                    widgets=False,
                )
                if selected.page_count != last - start + 1:
                    return {"error": "OUTPUT_COVERAGE_FAILED"}
                result["incomplete_link_pages"] = _copy_selection_links(doc, selected, start - 1)
                _restore_source_toc(doc, selected, first_source_page=start - 1)
                selected.save("/job/selected.pdf", garbage=4, deflate=True)
        if payload.get("mode") == "output":
            if doc.page_count != payload["expected"]:
                return {"error": "OUTPUT_COVERAGE_FAILED"}
            for page in doc:
                pix = page.get_pixmap(
                    matrix=pymupdf.Matrix(0.4, 0.4), colorspace=pymupdf.csGRAY, alpha=False
                )
                if pix.width < 12 or pix.height < 12:
                    return {"error": "OUTPUT_INVALID"}
        return result


if __name__ == "__main__":
    try:
        result = inspect(json.loads(sys.stdin.readline(4096)))
    except Exception:
        result = {"error": "INVALID_PDF"}
    print(json.dumps(result), flush=True)
