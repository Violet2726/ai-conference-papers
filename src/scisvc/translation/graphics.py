"""Recover original glyph placement and remove specific drawing operations after reflow."""

import re
from collections import Counter
from math import dist, hypot
from typing import NamedTuple

import pymupdf as pdf
from pymupdf import mupdf

from scisvc.translation.formula_boxes import accent_pairs, glyph_lines, variable_accents


def _tokens(data):
    source = mupdf.fz_open_buffer(mupdf.fz_new_buffer_from_copied_data(data))
    lexer = mupdf.PdfLexbuf(mupdf.PDF_LEXBUF_SMALL)
    while True:
        start = mupdf.fz_tell(source)
        kind = mupdf.pdf_lex(source, lexer)
        if kind == mupdf.PDF_TOK_EOF:
            return
        end = mupdf.fz_tell(source)
        if kind == mupdf.PDF_TOK_ERROR:
            raise ValueError("Invalid content stream")
        if kind in (mupdf.PDF_TOK_NAME, mupdf.PDF_TOK_KEYWORD):
            token = data[start:end].strip()
            if token == b"BI":
                raise ValueError("Inline image")
            yield token, end


def _reset_text_origins(page):
    # BT resets both text matrices. Make the identity explicit so removing
    # a whole text object cannot carry its glyph advances into the next one.
    for ref in {*page.get_contents(), *(x[0] for x in page.get_xobjects())}:
        content = page.parent.xref_stream(ref)
        if b"BT" not in content:
            continue
        try:
            ends = [end for token, end in _tokens(content) if token == b"BT"]
        except ValueError:
            return False
        if ends:
            chunks = [content[a:b] for a, b in zip([0, *ends], [*ends, len(content)], strict=True)]
            page.parent.update_stream(ref, b" 1 0 0 1 0 0 Tm ".join(chunks))
    return True


def _oblique(x, y):
    # Ignore axis rounding in PDF text matrices (about one tenth of a degree).
    return min(abs(x), abs(y)) > 0.002 * hypot(x, y)


type Label = tuple[str, int, int]


def labels(blocks, left=0) -> Counter[Label]:
    return Counter(
        (text, round(line["bbox"][0] - left), round(line["bbox"][1]))
        for block in blocks
        for line in block.get("lines", ())
        if _oblique(*line["dir"])
        if (text := "".join(span["text"] for span in line["spans"]).strip())
    )


class _LabelFilter(mupdf.PdfSanitizeFilterOptions2):
    """Filter original operators in their form transforms. Never re-encode a font."""

    def __init__(self):
        super().__init__()
        self.use_virtual_text_filter()
        self.use_virtual_culler()

    def text_filter(self, ctx, ucs, length, trm, ctm, bbox, mode, fill, stroke):
        matrix = mupdf.ll_fz_concat(trm, ctm)
        return int(mode in (3, 7) or not _oblique(matrix.a, matrix.b))

    def culler(self, ctx, bbox, kind):
        return int(kind not in (mupdf.FZ_CULL_GLYPH, mupdf.FZ_CULL_CLIP_PATH_DROP))


def _matches_ink(source, target, dx, layer):
    """Check only painted glyphs. A clipped, hidden or already drawn run is not a blank."""
    scale = min(2.0, 1800 / max(source.rect.width, source.rect.height))

    def raster(page, offset=0, alpha=False):
        return page.get_pixmap(
            matrix=pdf.Matrix(scale, 0, 0, scale, -offset * scale, 0),
            clip=source.rect + (offset, 0, offset, 0),
            colorspace=pdf.csGRAY,
            alpha=alpha,
            annots=False,
        )

    ref, dest, ink = raster(source), raster(target, dx), raster(layer, alpha=True)
    if dest.irect != ref.irect or ink.irect != ref.irect:
        return False
    original, current, paint = ref.samples_mv, dest.samples_mv, ink.samples_mv
    # A complete chart can hide one displaced tick. Require a reduction
    # in pixel error for every run, not just the combined page.
    for kind, bounds in layer.get_bboxlog():
        if kind not in {"fill-text", "stroke-text"}:
            return False
        box = (pdf.Rect(bounds) * pdf.Matrix(scale, scale)).irect & ink.irect
        before = after = 0
        for y in range(box.y0, box.y1):
            row = y * ink.width
            for i in range(row + box.x0, row + box.x1):
                opacity = paint[2 * i + 1]
                if opacity:
                    # MuPDF's gray channel is already premultiplied by alpha.
                    pixel = paint[2 * i] + current[i] * (255 - opacity) // 255
                    before += abs(original[i] - current[i])
                    after += abs(original[i] - pixel)
        if after * 2 >= before:
            return False
    return True


def restore_labels(source, target, dx, expected):
    region = source.rect + (dx, 0, dx, 0)
    if labels(target.get_text("dict", flags=pdf.TEXTFLAGS_TEXT, clip=region)["blocks"]):
        return 0
    with pdf.open() as layer:
        layer.insert_pdf(
            source.parent,
            from_page=source.number,
            to_page=source.number,
            links=False,
            annots=False,
            widgets=False,
        )
        page = layer[0]
        if not _reset_text_origins(page):
            return 0
        native = mupdf.pdf_page_from_fz_page(page.this)
        # PyMuPDF's own filter factory retains the callbacks for nested forms.
        options = pdf._make_PdfFilterOptions(instance_forms=1, sanitize=1, sopts=_LabelFilter())
        mupdf.pdf_filter_page_contents(native.doc(), native, options)
        if labels(page.get_text("dict", flags=pdf.TEXTFLAGS_TEXT)["blocks"]) != expected:
            return 0
        if not _matches_ink(source, target, dx, page):
            return 0
        target.show_pdf_page(region, layer, 0, keep_proportion=False)
    return expected.total()


def _paint_sites(page):
    """Resolve paint operators in display order without parsing text as PDF code."""
    forms = {(owner, name.encode()): xr for xr, name, owner, _ in page.get_xobjects()}
    visited = set()
    paints = []

    def read(xr, owner):
        if xr in visited:
            return False
        visited.add(xr)
        data = page.parent.xref_stream(xr)
        name = b""
        for token, end in _tokens(data):
            if token.startswith(b"/"):
                name = token[1:]
            elif token == b"Do":
                form = forms.get((owner, name))
                if form and not read(form, form):
                    return False
            elif token in (b"S", b"s", b"f", b"F", b"f*"):
                paints.append(("s" if token in (b"S", b"s") else "f", xr, end - len(token), end))

        return True

    try:
        if all(read(xr, 0) for xr in page.get_contents()):
            return paints
    except ValueError:
        return []
    return []


def unpaint(page, paths, boxes, uses):
    # Redacting even a small graphic can rewrite distant text matrices.
    # End only these paths without painting them, leaving all text intact.
    sites = _paint_sites(page)
    drawings = [d for d in paths if d["type"] in {"s", "f"}]
    if len(drawings) != len(sites):
        return False
    streams = {}
    changes = 0
    for drawing, (kind, xr, start, end) in zip(drawings, sites, strict=True):
        if drawing["type"] != kind:
            return False
        if drawing["rect"] not in boxes:
            continue
        if uses[xr] != 1:
            return False
        if xr not in streams:
            streams[xr] = bytearray(page.parent.xref_stream(xr))
        streams[xr][start:end] = b"n".ljust(end - start)
        changes += 1
    if changes != len(boxes):
        return False
    for xr, data in streams.items():
        page.parent.update_stream(xr, bytes(data))
    return True


class _Glyph(NamedTuple):
    key: tuple[str, str]
    at: tuple[float, float]
    size: float


def _glyphs(page, left=0.0):
    return [
        _Glyph((span["font"], chr(code)), at, span["size"])
        for span in page.get_texttrace()
        for code, _, at, _ in span["chars"]
        if at[0] >= left and 0 <= code <= 0x10FFFF
    ]


def _reattachments(source, page, dx):
    """Prove displaced marks by the ordered glyphs in each original font.

    An overlay can be extracted as a line above its formula. Reflow then
    separates the base and mark, sometimes by an entire line. Never match
    to the nearest letter, which can be an unrelated variable.
    """
    pairs = [
        tuple(_Glyph((s["font"], c["c"]), c["origin"], s["size"]) for c, s in pair)
        for line in glyph_lines(source)
        for pair in accent_pairs(line)
    ]
    old, new = _glyphs(source), _glyphs(page, dx)
    mapping = {}
    context = None
    for side in (0, 1):
        keys = {pair[side].key for pair in pairs}
        orig = [glyph for glyph in old if glyph.key in keys]
        dest = [glyph for glyph in new if glyph.key in keys]
        if len(set(orig)) != len(orig) or len(set(dest)) != len(dest):
            return {}
        before, after = [v.key for v in orig], [v.key for v in dest]
        if before == after:
            mapping.update(zip(orig, dest, strict=True))
            continue
        # Unaccented variables in another sentence may change order.
        # Only trust an unchanged prefix/suffix, never an occurrence
        # inside the reorder. The accents themselves must stay in order.
        if side == 0 or Counter(before) != Counter(after):
            return {}
        context = (
            {g: i + 1 for i, g in enumerate(old) if g.key in keys},
            {g: i + 1 for i, g in enumerate(new) if g.key in keys},
        )
        for order in (range(len(orig)), reversed(range(len(orig)))):
            for i in order:
                if before[i] != after[i]:
                    break
                mapping[orig[i]] = dest[i]

    moves = {}
    for mark, base in pairs:
        if mark not in mapping or base not in mapping or min(mark.size, base.size) <= 0:
            return {}
        a, b = mapping[mark], mapping[base]
        scale = b.size / base.size
        if abs(a.size - mark.size * scale) > 0.01:
            return {}
        pos = tuple(t + (x - y) * scale for t, x, y in zip(b.at, mark.at, base.at, strict=True))
        if dist(pos, a.at) > 0.2:
            if context:
                # Confirm the same formula follows the base, including
                # its subscript. Parentheses can be re-typeset in CJK.
                i, j = context[0][base], context[1][b]
                tail = [g.key[1] for g in old[i : i + 3]]
                if len(tail) != 3 or tail != [g.key[1] for g in new[j : j + 3]]:
                    return {}
            moves[a] = (b, pos)
    return moves


# BabelDOC emits independent, absolute text matrices for single glyphs.
# Only move such a draw. No partial strings, kerning arrays or relative moves.
_SINGLE_GLYPH = re.compile(rb"\s*(1 0 0 1 ([-.0-9]+) ([-.0-9]+) Tm (<[0-9A-Fa-f]{2,4}> Tj))\b")


def _bind_marks(data, moves, dx, height):
    def key(point):
        return round(point[0] - dx, 2), round(height - point[1], 2)

    wanted = {key(g.at): g for a, (b, _) in moves.items() for g in (a, b)}
    if len(wanted) != 2 * len(moves):
        return None
    sites = {}
    last = 0
    font = None
    for token, end in _tokens(data):
        if token.startswith(b"/"):
            last = end - len(token)
            continue
        if token == b"Tf":
            font = data[last:end]
            if not re.fullmatch(rb"/[\w.+-]+ [0-9.]+ Tf", font):
                font = None
        elif token in (b"BT", b"ET", b"q", b"Q"):
            font = None
        elif token == b"Tm" and font and (m := _SINGLE_GLYPH.match(data, last)):
            at = (round(float(m[2]), 2), round(float(m[3]), 2))
            if g := wanted.get(at):
                if g in sites:
                    return None
                sites[g] = (font, m)
        last = end
    if len(sites) != len(wanted):
        return None

    edits = []
    for mark, (base, (x, y)) in moves.items():
        mf, draw = sites[mark]
        bf, anchor = sites[base]
        # Move the mark *before* its base in text order, not only in the
        # rendered image. Copying a formula must keep the two together.
        matrix = b" 1 0 0 1 %.6f %.6f Tm " % (x - dx, height - y)
        edits.append((*draw.span(1), b""))
        edits.append((anchor.start(1), anchor.start(1), mf + matrix + draw[4] + b" " + bf + b" "))
    for a, b, chunk in sorted(edits, reverse=True):
        data = data[:a] + chunk + data[b:]
    return data


def _same_glyphs(page, predicted):
    actual = _glyphs(page)
    return len(actual) == len(predicted) and all(
        a.key == b.key and a.size == b.size and dist(a.at, b.at) < 0.002
        for a, b in zip(actual, predicted, strict=True)
    )


def move_glyph_runs(page, dx, shifts, uses):
    """Move intact glyph runs, retaining the font, character codes and order."""
    positions = {}
    predicted = []
    for glyph in _glyphs(page):
        x, y = glyph.at
        for box, left, down in shifts:
            if box.contains(pdf.Point(x, y)):
                positions[round(x - dx, 2), round(page.rect.height - y, 2)] = (
                    x - dx + left,
                    page.rect.height - y - down,
                )
                glyph = glyph._replace(at=(x + left, y + down))
                break
        predicted.append(glyph)
    if not positions:
        return 0
    original_text = "".join(page.get_text().split())
    matrix = re.compile(rb"\s*(1 0 0 1 ([-.\d]+) ([-.\d]+) Tm) <[A-Fa-f0-9]+> Tj\b")
    for xr in [*page.get_contents(), *(item[0] for item in page.get_xobjects())]:
        if uses[xr] != 1:
            continue
        data = page.parent.xref_stream(xr)
        edits = []
        try:
            offset = 0
            for token, end in _tokens(data):
                if token == b"Tm" and (m := matrix.match(data, offset)):
                    key = round(float(m[2]), 2), round(float(m[3]), 2)
                    if key in positions:
                        edits.append((*m.span(1), b"1 0 0 1 %.6f %.6f Tm" % positions[key]))
                offset = end
        except ValueError:
            continue
        if not edits:
            continue
        updated = bytearray(data)
        for a, b, edit in reversed(edits):
            updated[a:b] = edit
        page.parent.update_stream(xr, bytes(updated))
        if _same_glyphs(page, predicted) and "".join(page.get_text().split()) == original_text:
            return 1
        page.parent.update_stream(xr, data)
    return 0


def restore_accents(source, page, dx, expected, uses):
    def attached():
        return Counter(pair for pair, _ in variable_accents(page, left=dx))

    absent = expected - attached()
    if not absent:
        return 0
    moves = _reattachments(source, page, dx)
    if not moves or Counter((a.key[1], b.key[1]) for a, (b, _) in moves.items()) != absent:
        return 0
    # Neither the original half nor any unrelated glyph may change.
    insert = {base: mark._replace(at=point) for mark, (base, point) in moves.items()}
    predicted = []
    for glyph in _glyphs(page):
        if glyph in insert:
            predicted.append(insert[glyph])
        if glyph not in moves:
            predicted.append(glyph)
    for xr in [*page.get_contents(), *(item[0] for item in page.get_xobjects())]:
        if uses[xr] != 1:
            continue
        data = page.parent.xref_stream(xr)
        try:
            edited = _bind_marks(data, moves, dx, page.rect.height)
        except ValueError:
            continue
        if not edited:
            continue
        page.parent.update_stream(xr, edited)
        if _same_glyphs(page, predicted) and attached() == expected:
            return len(moves)
        page.parent.update_stream(xr, data)
    return 0
