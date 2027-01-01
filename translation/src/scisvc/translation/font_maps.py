"""Project math symbols and index separators through the paragraph renderer."""

from __future__ import annotations

import os
import re
from collections import defaultdict
from pathlib import Path

import pymupdf as pdf

from scisvc.inspection.pages import invalid

type FontMaps = dict[tuple[str, str, bytes], bytes | None]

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
    return owners.items()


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
    return found[0]


def _sparse_map(entries: dict[int, int]) -> bytes:
    # Preserve the font's own encoding for every other character.
    return (
        b"1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
        b"%d beginbfchar\n"
        % len(entries)
        + b"".join(b"<%02X> <%04X>\n" % item for item in sorted(entries.items()))
        + b"endbfchar\n"
    )


def _control_symbols(source: Path, candidates: dict[int, set[str]]) -> dict[int, dict[int, int]]:
    """Resolve simple-font codes which text extraction can mistake for whitespace.

    A Type 1 math font may have its own encoding and no ToUnicode. Ask
    the same PDF reader which glyph each control byte paints, on a page
    in a separate handle that is never saved. Match only single, visible
    symbols also observed on the paper. No font-name or code-point table.
    """
    if not candidates:
        return {}
    codes = (*range(33), 127, 160)
    # Each show operator has its own origin. A zero width, a missing
    # character or a multi-scalar glyph must not shift the other codes.
    positions = {16 * (i + 1): code for i, code in enumerate(codes)}
    stream = "\n".join(f"BT /F 8 Tf {x} 20 Td <{code:02X}> Tj ET" for x, code in positions.items())
    resolved = {}
    with pdf.open(source) as probe:
        page = probe.new_page(width=max(positions) + 32, height=48)
        content = probe.get_new_xref()
        probe.update_object(content, "<<>>")
        probe.update_stream(content, stream.encode("ascii"))
        page.set_contents(content)
        for ref, observed in candidates.items():
            probe.xref_set_key(page.xref, "Resources", f"<< /Font << /F {ref} 0 R >> >>")
            glyphs = defaultdict(list)
            for span in page.get_texttrace():
                for value, gid, (x, _), _box in span["chars"]:
                    if x in positions:
                        glyphs[positions[x]].append((value, gid))
            for code, matches in glyphs.items():
                if len(matches) != 1:
                    continue
                value, gid = matches[0]
                if gid > 0 and 0 < value <= 0xFFFF and chr(value) in observed:
                    resolved.setdefault(ref, {})[code] = value
    return resolved


def prepare_font_maps(
    source: Path, copy: Path, faces: dict[str, bool], symbols: dict[str, set[str]] | None = None
) -> FontMaps:
    """Supplement missing maps or isolate commas with notation evidence."""
    if not any(faces.values()) and not symbols:
        return {}
    originals = {}
    with pdf.open(source) as doc:
        for ref, owners in _maps(doc):
            if len(owners) != 1:
                continue
            face, kind = next(iter(owners))
            if kind not in {"Type1", "TrueType"} or not faces.get(face):
                continue
            data = doc.xref_stream(ref)
            if not data or not (alternate := _variant(data)):
                continue
            originals[face, kind, alternate] = data
            doc.update_stream(ref, alternate)
        simple = {
            ref: name.split("+", 1)[-1]
            for ref, _, kind, name, *_ in {f for p in doc for f in p.get_fonts() if f[0]}
            if kind == "Type1" and doc.xref_get_key(ref, "ToUnicode")[0] == "null"
        }
        controls = _control_symbols(
            source,
            {ref: symbols[face] for ref, face in simple.items() if symbols and face in symbols},
        )
        for ref, face in simple.items():
            entries = controls.get(ref, {})
            if faces.get(face) and (code := _encoded_comma(doc, ref)) is not None:
                entries[code] = 0xFF0C
            if not entries:
                continue
            alternate = _sparse_map(entries)
            added = doc.get_new_xref()
            doc.update_object(added, "<<>>")
            doc.update_stream(added, alternate)
            doc.xref_set_key(ref, "ToUnicode", f"{added} 0 R")
            originals[face, "Type1", alternate] = None
        if originals:
            doc.save(copy, deflate=True)
    return originals


def restore_font_maps(document: pdf.Document, originals: FontMaps) -> int:
    """Undo exact map copies, including duplicated fonts in a facing edition."""
    if not originals:
        return 0
    restored = set()
    temporary = set()
    wanted = {(face, kind) for face, kind, _ in originals}
    for ref, owners in _maps(document):
        if wanted.isdisjoint(owners):
            continue
        # A PDF optimizer may merge identical streams across different
        # fonts. Undo a shared map only if every owner agrees on the inverse.
        data = document.xref_stream(ref)
        keys = {(face, kind, data) for face, kind in owners}
        if keys.isdisjoint(originals):
            continue
        if not keys.issubset(originals) or len({originals[k] for k in keys}) != 1:
            raise invalid("OUTPUT_INVALID")
        original = originals[next(iter(keys))]
        if original is None:
            temporary.add(ref)
        else:
            document.update_stream(ref, original)
        restored.update(keys)
    if temporary:
        for font in {f[0] for p in document for f in p.get_fonts() if f[0]}:
            tp, value = document.xref_get_key(font, "ToUnicode")
            if tp == "xref" and int(value.split()[0]) in temporary:
                document.xref_set_key(font, "ToUnicode", "null")
    if restored != originals.keys():
        raise invalid("OUTPUT_INVALID")
    return len(restored)


def restore_font_files(paths, originals: FontMaps) -> None:
    """Commit text mapping separately. A rejected layout repair must roll back cleanly."""
    if not originals:
        return
    for path in paths:
        temporary = path.with_suffix(".index.pdf")
        with pdf.open(path) as doc:
            restore_font_maps(doc, originals)
            doc.save(temporary, garbage=1, deflate=True)
        os.replace(temporary, path)
