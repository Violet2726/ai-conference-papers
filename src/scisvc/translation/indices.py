"""Keep commas inside mathematical indices through the paragraph renderer."""

from __future__ import annotations

import os
import re
from collections import defaultdict
from pathlib import Path

import pymupdf as pdf

from scisvc.inspection.pages import invalid

type IndexMaps = dict[tuple[str, str, bytes], bytes]

# An isolated comma gets lifted out as prose even in a formula region when
# the paragraph parser inserted a synthetic space. In an engine-only copy,
# use its Unicode width variant. Neither glyph codes nor font programs change.
# Accept only explicit bfchar mappings and dedicated index punctuation.
_CHAR = re.compile(rb"(?im)^[ \t]*<[a-f\d]{2,8}>[ \t]+<(002c)>[ \t]*\r?$")


def _variant(data: bytes) -> bytes | None:
    match = _CHAR.search(data)
    if not match or data.upper().count(b"<002C>") != 1 or b"<FF0C>" in data.upper():
        return None
    start = data.rfind(b"beginbfchar", 0, match.start())
    if start < 0 or data.rfind(b"endbfchar", 0, match.start()) > start:
        return None
    if data.find(b"endbfchar", match.end()) < 0:
        return None
    return data[: match.start(1)] + b"FF0C" + data[match.end(1) :]


def _maps(document: pdf.Document):
    owners = defaultdict(set)
    for ref, _, kind, face, *_ in {
        item for page in document for item in page.get_fonts() if item[0]
    }:
        tp, value = document.xref_get_key(ref, "ToUnicode")
        if tp == "xref":
            owners[int(value.split()[0])].add((face.split("+", 1)[-1], kind))
    for ref, fonts in owners.items():
        if len(fonts) == 1:
            face, kind = next(iter(fonts))
            if kind in {"Type1", "TrueType"}:
                yield ref, face, kind


def prepare_indices(source: Path, copy: Path, faces: dict[str, bool]) -> IndexMaps:
    """Only project a face when all its commas have notation evidence."""
    if not any(faces.values()):
        return {}
    originals = {}
    with pdf.open(source) as doc:
        for ref, face, kind in _maps(doc):
            if not faces.get(face):
                continue
            data = doc.xref_stream(ref)
            if not data or not (alternate := _variant(data)):
                continue
            originals[face, kind, alternate] = data
            doc.update_stream(ref, alternate)
        if originals:
            doc.save(copy, deflate=True)
    return originals


def restore_indices(document: pdf.Document, originals: IndexMaps) -> int:
    """Undo exact map copies, including duplicated fonts in a facing edition."""
    if not originals:
        return 0
    restored = set()
    wanted = {(face, kind) for face, kind, _ in originals}
    for ref, face, kind in _maps(document):
        if (face, kind) not in wanted:
            continue
        key = face, kind, document.xref_stream(ref)
        if key in originals:
            document.update_stream(ref, originals[key])
            restored.add(key)
    if restored != originals.keys():
        raise invalid("OUTPUT_INVALID")
    return len(restored)


def restore_index_files(paths, originals: IndexMaps) -> None:
    """Commit text mapping separately. A rejected layout repair must roll back cleanly."""
    if not originals:
        return
    for path in paths:
        temporary = path.with_suffix(".index.pdf")
        with pdf.open(path) as doc:
            restore_indices(doc, originals)
            doc.save(temporary, deflate=True)
        os.replace(temporary, path)
