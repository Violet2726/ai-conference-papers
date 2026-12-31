"""Keep commas inside mathematical indices through the paragraph renderer."""

from __future__ import annotations

import os
import re
from collections import defaultdict
from pathlib import Path

import pymupdf as pdf

from scisvc.inspection.pages import invalid

type IndexMaps = dict[tuple[str, str, bytes], bytes | None]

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


def _encoded_comma(document, ref):
    """A simple font can declare /comma without a ToUnicode stream."""
    kind, array = document.xref_get_key(ref, "Encoding/Differences")
    if kind != "array" or not re.fullmatch(r"\[(?:\s*(?:\d{1,3}|/[A-Za-z0-9_.]+))*\s*\]", array):
        return None
    codes = {}
    index = None
    for token in re.findall(r"\d+|/[A-Za-z0-9_.]+", array):
        if token.isdecimal():
            index = int(token)
        else:
            if index is None or index > 255 or index in codes:
                return None
            codes[index] = token
            index += 1
    found = [i for i, name in codes.items() if name == "/comma"]
    if len(found) != 1:
        return None
    # Only supplement the one explicit mapping. The font's encoding
    # continues to supply every other character.
    return (
        b"1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
        b"1 beginbfchar\n<%02X> <FF0C>\nendbfchar\n" % found[0]
    )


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
        for ref, _, kind, name, *_ in {f for p in doc for f in p.get_fonts() if f[0]}:
            face = name.split("+", 1)[-1]
            if (
                kind == "Type1"
                and faces.get(face)
                and doc.xref_get_key(ref, "ToUnicode")[0] == "null"
                and (alternate := _encoded_comma(doc, ref))
            ):
                added = doc.get_new_xref()
                doc.update_object(added, "<<>>")
                doc.update_stream(added, alternate)
                doc.xref_set_key(ref, "ToUnicode", f"{added} 0 R")
                originals[face, kind, alternate] = None
        if originals:
            doc.save(copy, deflate=True)
    return originals


def restore_indices(document: pdf.Document, originals: IndexMaps) -> int:
    """Undo exact map copies, including duplicated fonts in a facing edition."""
    if not originals:
        return 0
    restored = set()
    temporary = set()
    wanted = {(face, kind) for face, kind, _ in originals}
    for ref, face, kind in _maps(document):
        if (face, kind) not in wanted:
            continue
        key = face, kind, document.xref_stream(ref)
        if key in originals:
            original = originals[key]
            if original is None:
                temporary.add(ref)
            else:
                document.update_stream(ref, original)
            restored.add(key)
    if temporary:
        for font in {f[0] for p in document for f in p.get_fonts() if f[0]}:
            tp, value = document.xref_get_key(font, "ToUnicode")
            if tp == "xref" and int(value.split()[0]) in temporary:
                document.xref_set_key(font, "ToUnicode", "null")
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
            doc.save(temporary, garbage=1, deflate=True)
        os.replace(temporary, path)
