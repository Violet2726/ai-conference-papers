"""Recover original glyph placement and remove specific drawing operations after reflow."""

import re
from bisect import bisect_left
from collections import Counter
from itertools import pairwise
from math import dist, hypot

import pymupdf as pdf
from pymupdf import mupdf

from scisvc.text_shape import CAPTION_PREFIX
from scisvc.translation.accents import glyphs, reattachments, traced_glyphs, wide_accents
from scisvc.translation.formula_boxes import variable_accents


def unpainted(span):
    return span.get("alpha") == 0 and not span.get("char_flags", 0) & 24


def printed_caption(blocks):
    # The name, number and punctuation can have independent PDF styles.
    return any(
        CAPTION_PREFIX.match("".join(s["text"] for s in line["spans"] if s.get("alpha")).strip())
        for b in blocks
        for line in b.get("lines", ())
    )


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


def _matches_ink(source, target, layer):
    """Check only painted glyphs. A clipped, hidden or already drawn run is not a blank."""
    scale = min(2.0, 1800 / max(source.rect.width, source.rect.height))

    def raster(page, alpha=False):
        return page.get_pixmap(
            matrix=pdf.Matrix(scale, scale),
            clip=source.rect,
            colorspace=pdf.csGRAY,
            alpha=alpha,
            annots=False,
        )

    ref, dest, ink = raster(source), raster(target), raster(layer, alpha=True)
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


def restore_labels(source, target, expected):
    region = source.rect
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
        if not _matches_ink(source, target, page):
            return 0
        target.show_pdf_page(region, layer, 0, keep_proportion=False)
    return expected.total()


def _paint_sites(page):
    """Resolve paint operators in display order without parsing text as PDF code."""
    forms = {(owner, name.encode()): xr for xr, name, owner, _ in page.get_xobjects()}
    visited = set()
    unchanged = set()
    paints = []

    def read(xr, owner):
        # Plot markers often reuse one fill-and-stroke form. If a complete
        # visit found no editable stroke or fill in it or its descendants,
        # another invocation cannot affect the mapping of single paints.
        if xr in unchanged:
            return True
        if xr in visited:
            return False
        visited.add(xr)
        before = len(paints)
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

        if len(paints) == before:
            unchanged.add(xr)
        return True

    try:
        if all(read(xr, 0) for xr in page.get_contents()):
            return paints
    except ValueError:
        return []
    return []


def _cell_sides(drawings, dx):
    return [
        (i, p)
        for i, p in enumerate(drawings)
        if p["type"] == "s"
        and p["rect"].x0 >= dx
        and p["rect"].width < 0.01
        and p["rect"].height >= 36
        and 0 < p["width"] <= 1
        and len(p["items"]) == 1
        and p["items"][0][0] == "l"
    ]


def overrunning_cells(page, dx, drawings):
    """Find a single Chinese text object escaping a cell between two vertical rules."""
    ops = None
    for (i, p), (j, q) in pairwise(_cell_sides(drawings, dx)):
        a, b = p["rect"], q["rect"]
        if b.x0 - a.x0 < 60 or max(abs(a.y0 - b.y0), abs(a.y1 - b.y1)) > 0.25:
            continue
        if ops is None:
            ops = page.get_bboxlog()
        first, stop = p["seqno"] + 1, q["seqno"]
        if not 0 <= first < stop < len(ops) or ops[first][0] != "fill-text":
            continue
        cell = pdf.Rect(a.x0, a.y0, b.x0, a.y1)
        ink = pdf.Rect(ops[first][1])
        if (
            cell.x1 < ink.x1 <= cell.x1 + 12
            and cell.x0 < ink.x0 < cell.x0 + 14
            and cell.y0 < ink.y0 < ink.y1 < cell.y1
            and all(
                kind == "stroke-path" and ink.contains(pdf.Rect(box))
                for kind, box in ops[first + 1 : stop]
            )
            and re.search(r"[\u3400-\u9fff]", page.get_textbox(cell))
        ):
            yield i, j, first, stop, cell, ink


def _closed_cell(paths, cell):
    for x in (cell.x0, cell.x1):
        edge = pdf.Rect(x, cell.y0, x, cell.y1)
        if not any(
            p["type"] == "s" and max(abs(u - v) for u, v in zip(p["rect"], edge, strict=True)) < 0.6
            for p in paths
        ):
            return False
    return all(
        any(
            r.height < 1 and r.x0 <= cell.x0 + 1 and r.x1 >= cell.x1 - 1 and abs(r.y0 - y) < 1
            for r in (p["rect"] for p in paths)
        )
        for y in (cell.y0, cell.y1)
    )


def _cell_stream(data, a, b, scale, x, y):
    # Wrap the complete contents between two independently saved strokes.
    # Lex operators instead of matching arbitrary strings or inline images.
    try:
        commands = list(_tokens(data[a:b]))
    except ValueError:
        return
    if not commands or commands[0][0] != b"Q":
        return
    start = a + commands[0][1]
    depth = 0
    end = None
    for op, at in commands[1:]:
        if op == b"q":
            if depth == 0:
                end = a + at - 1
            depth += 1
        if op == b"Q":
            depth -= 1
        if depth < 0 or op == b"Do":
            return
    if end is None or end <= start or depth != 1:
        return
    prefix = f"\nq {scale:.9f} 0 0 {scale:.9f} {x:.6f} {y:.6f} cm\n".encode()
    return data[:start] + prefix + data[start:end] + b"\nQ\n" + data[end:]


def _to_stream(page):
    """Map unrotated, crop-relative glyph origins back to PDF user space."""
    a, b, c, d, e, f = ~page.transformation_matrix

    def point(x, y):
        return a * x + c * y + e, b * x + d * y + f

    return point


def fit_cells(source, page, paths, cells, uses):
    """Keep a hanging punctuation mark and any formula bars in the same coordinate frame."""
    sites = _paint_sites(page)
    if len(sites) != len(paths):
        return 0
    original = source.get_drawings()
    count = 0
    ops = page.get_bboxlog()
    prior = "".join(page.get_text().split())
    point = _to_stream(page)
    for i, j, first, stop, cell, ink in reversed(cells):
        _, ref, _, a = sites[i]
        _, other, b, _ = sites[j]
        scale = min(1.0, (cell.width - 6) / ink.width)
        if (
            ref != other
            or uses[ref] != 1
            or scale < 0.92
            or not _closed_cell(original, cell)
            or any(link["from"].intersects(ink) for link in page.get_links())
        ):
            continue
        data = page.parent.xref_stream(ref)
        u = cell.x1 - 3 - ink.x1 * scale
        # Scale about the top edge of the ink, then align its right edge.
        # The placement proof below stays in page coordinates.
        x, y = point(ink.x1, ink.y0)
        right, top = point(cell.x1 - 3, ink.y0)
        edited = _cell_stream(data, a, b, scale, right - scale * x, top - scale * y)
        if not edited:
            continue
        page.parent.update_stream(ref, edited)
        after = page.get_bboxlog()
        # The facing original and every image, stroke and glyph outside
        # the cell must retain their exact placement.
        mat = pdf.Matrix(scale, 0, 0, scale, u, ink.y0 * (1 - scale))
        if (
            len(after) == len(ops)
            and "".join(page.get_text().split()) == prior
            and all(
                t == k
                and max(
                    abs(a - b)
                    for a, b in zip(
                        pdf.Rect(box) * mat if first <= idx < stop else box, observed, strict=True
                    )
                )
                < (0.13 if first <= idx < stop else 0.001)
                for idx, ((k, box), (t, observed)) in enumerate(zip(ops, after, strict=True))
            )
        ):
            count += 1
            ops = after
        else:
            page.parent.update_stream(ref, data)
    return count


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


# BabelDOC emits independent, absolute text matrices for single glyphs.
# Only move such a draw. No partial strings, kerning arrays or relative moves.
_SINGLE_GLYPH = re.compile(rb"\s*(1 0 0 1 ([-.0-9]+) ([-.0-9]+) Tm (<[0-9A-Fa-f]{2,4}> Tj))\b")


def _origin_lookup(positions):
    """Match coordinates after the PDF stream ↔ page transform, without rounding buckets.

    The PDF and display coordinate systems have opposite vertical axes.
    Require a unique candidate even across decimal rounding boundaries.
    """
    keys = sorted(positions)
    tolerance = 0.001

    def lookup(x, y):
        found = None
        for i in range(bisect_left(keys, (x - tolerance,)), len(keys)):
            a, b = keys[i]
            if a > x + tolerance:
                break
            if hypot(a - x, b - y) <= tolerance:
                if found is not None:
                    raise ValueError("Ambiguous text origin")
                found = positions[keys[i]]
        return found

    return lookup


def _match_size(mark, base):
    return mark.key[1] == "\ufffd" and abs(base.size - mark.size) > 0.01


def _bind_marks(data, moves, point):
    wanted = {point(*g.at): g for a, (b, _) in moves.items() for g in (a, b)}
    if len(wanted) != 2 * len(moves):
        return None
    locate = _origin_lookup(wanted)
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
            if g := locate(float(m[2]), float(m[3])):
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
        # A verified fixed overlay retained the original font size while
        # the paragraph changed scale. Match the actual base text operator.
        if _match_size(mark, base):
            mf = mf.split()[0] + b" " + bf.split()[1] + b" Tf"
        # Move the mark *before* its base in text order, not only in the
        # rendered image. Copying a formula must keep the two together.
        matrix = b" 1 0 0 1 %.6f %.6f Tm " % point(x, y)
        edits.append((*draw.span(1), b""))
        edits.append((anchor.start(1), anchor.start(1), mf + matrix + draw[4] + b" " + bf + b" "))
    for a, b, chunk in sorted(edits, reverse=True):
        data = data[:a] + chunk + data[b:]
    return data


def _same_glyphs(page, predicted):
    actual = glyphs(page)
    return len(actual) == len(predicted) and all(
        a.key == b.key and a.size == b.size and dist(a.at, b.at) < 0.002
        for a, b in zip(actual, predicted, strict=True)
    )


def move_glyph_runs(page, shifts, uses):
    """Move complete glyphs. Split a text draw only at a verified CID boundary."""
    original = []
    gids = []
    predicted = []
    delta = []
    for glyph, gid in traced_glyphs(page):
        original.append(glyph)
        gids.append(gid)
        x, y = glyph.at
        offset = next(((u, v) for box, u, v in shifts if box.contains(pdf.Point(x, y))), (0, 0))
        delta.append(offset)
        predicted.append(glyph._replace(at=(x + offset[0], y + offset[1])))
    if not any(u or v for u, v in delta):
        return 0
    to_stream = _to_stream(page)

    def point(g):
        return to_stream(*g.at)

    index = {}
    for i, g in enumerate(original):
        key = point(g)
        index[key] = i if key not in index else None
    locate = _origin_lookup(index)
    original_text = "".join(page.get_text().split())
    matrix = re.compile(rb"\s*(1 0 0 1 ([-.\d]+) ([-.\d]+) Tm) <([A-Fa-f0-9]+)> Tj\b")
    for xr in [*page.get_contents(), *(x[0] for x in page.get_xobjects())]:
        if uses[xr] != 1:
            continue
        data = page.parent.xref_stream(xr)
        edits = []
        try:
            start = 0
            for op, end in _tokens(data):
                if op == b"Tm" and (m := matrix.match(data, start)):
                    i = locate(float(m[2]), float(m[3]))
                    code = m[4]
                    # A line may be a single packed Tj. Only divide an
                    # Identity-H run when every two-byte code matches
                    # the actual traced glyph sequence. Preserve the
                    # original bytes and reopen to verify every position.
                    if i is not None:
                        n = min(len(code) // 4, len(delta) - i)
                        boundaries = [
                            j
                            for j in range(1, n)
                            if i + j < len(delta) and delta[i + j] != delta[i + j - 1]
                        ]
                        if (
                            boundaries
                            and n * 4 == len(code)
                            and gids[i : i + n]
                            == [int(code[k : k + 4], 16) for k in range(0, len(code), 4)]
                        ):
                            chunks = [
                                b"1 0 0 1 %.6f %.6f Tm <%s> Tj"
                                % (*point(predicted[i + a]), code[a * 4 : b * 4])
                                for a, b in pairwise([0, *boundaries, n])
                            ]
                            edits.append((m.start(1), m.end(), b"\n".join(chunks)))
                        elif delta[i] != (0, 0):
                            edits.append(
                                (*m.span(1), b"1 0 0 1 %.6f %.6f Tm" % point(predicted[i]))
                            )
                start = end
        except ValueError:
            continue
        if not edits:
            continue
        target = bytearray(data)
        for a, b, block in reversed(edits):
            target[a:b] = block
        page.parent.update_stream(xr, bytes(target))
        if _same_glyphs(page, predicted) and "".join(page.get_text().split()) == original_text:
            return 1
        page.parent.update_stream(xr, data)
    return 0


def restore_accents(source, page, expected, uses):
    def attached():
        return Counter(pair for pair, _ in variable_accents(page)) + wide_accents(page)

    absent = expected - attached()
    if not absent:
        return 0
    moves = reattachments(source, page, absent)
    if not moves or Counter((a.key[1], b.key[1]) for a, (b, _) in moves.items()) != absent:
        return 0
    # Every unrelated glyph must stay at its original position.
    insert = {
        base: mark._replace(at=point, size=base.size if _match_size(mark, base) else mark.size)
        for mark, (base, point) in moves.items()
    }
    predicted = []
    for glyph in glyphs(page):
        if glyph in insert:
            predicted.append(insert[glyph])
        if glyph not in moves:
            predicted.append(glyph)
    for xr in [*page.get_contents(), *(item[0] for item in page.get_xobjects())]:
        if uses[xr] != 1:
            continue
        data = page.parent.xref_stream(xr)
        try:
            edited = _bind_marks(data, moves, _to_stream(page))
        except ValueError:
            continue
        if not edited:
            continue
        page.parent.update_stream(xr, edited)
        if _same_glyphs(page, predicted) and attached() == expected:
            return len(moves)
        page.parent.update_stream(xr, data)
    return 0
