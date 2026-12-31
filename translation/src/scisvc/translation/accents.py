"""Identify mathematical overprints and match their bases across reflowed pages."""

import re
from collections import Counter, defaultdict
from math import dist
from typing import NamedTuple

import pymupdf as pdf
from pymupdf import mupdf

from scisvc.translation.formula_boxes import accent_pairs, glyph_lines, measured_lines
from scisvc.translation.geometry import engine_bounds


class Glyph(NamedTuple):
    key: tuple[str, str]
    at: tuple[float, float]
    size: float


def traced_glyphs(page, left=0.0):
    for span in page.get_texttrace():
        for code, gid, at, _ in span["chars"]:
            if at[0] >= left and 0 <= code <= 0x10FFFF:
                yield Glyph((span["font"], chr(code)), at, span["size"]), gid


def glyphs(page, left=0.0):
    return [glyph for glyph, _ in traced_glyphs(page, left)]


def _wide_pairs(page, left=0.0):
    """A TeX wide accent can occupy a separate extraction line.

    U+FFFD alone says nothing about a glyph. Require the embedded Type 1
    program to name a wide accent, followed by its raised math cluster in
    paint order. An extension delimiter or sum must never pass this check.
    """
    programs = {}
    for ref, _, kind, name, *_ in page.get_fonts():
        face = name.split("+")[-1]
        if ref and kind == "Type1" and face.startswith(("MSBM", "CMEX")):
            programs.setdefault(face, set()).add(ref)
    if not programs:
        return
    named = {}
    previous = None
    for span in page.get_texttrace():
        face = span["font"]
        size = span["size"]
        for u, gid, (x, y), bounds in span["chars"]:
            pending, previous = previous, None
            if x < left or size <= 0:
                continue
            if pending and 0 <= u <= 0x10FFFF and (chr(u).isalpha() or chr(u) == "∇"):
                mx, my = pending.at
                if (
                    abs(pending.size - size) < 0.01
                    and 0.15 * size < y - my < 1.1 * size
                    and -0.3 * size < mx - x < 2.25 * size
                    and face.startswith(("CM", "MS"))
                ):
                    yield pending, Glyph((face, chr(u)), (x, y), size)
            if face not in programs or u != 0xFFFD or bounds[2] - bounds[0] < 1.4 * size:
                continue
            if (face, gid) not in named:
                try:
                    names = set()
                    for ref in programs[face]:
                        data = page.parent.extract_font(ref)[3]
                        if not data:
                            return
                        font = pdf.Font(fontbuffer=data)
                        if not 0 <= gid < font.glyph_count:
                            return
                        names.add(mupdf.fz_get_glyph_name2(font.this, gid))
                    named[face, gid] = len(names) == 1 and bool(
                        re.fullmatch(r"(?:hat|tilde)wide(?:r|st)?", names.pop())
                    )
                except (RuntimeError, ValueError):
                    return
            if named[face, gid]:
                previous = Glyph((face, chr(u)), (x, y), size)


def wide_accents(page, left=0.0):
    return Counter((m.key[1], g.key[1]) for m, g in _wide_pairs(page, left))


def _wide_bases(original, translated, pairs):
    # A translated conditional can state the antecedent first. The same
    # variable also appears inside a larger expression. Require the preceding
    # delimiter and the whole following run before accepting a reordered base.
    wanted = {base for _, base in pairs}
    keys = {b.key for b in wanted}

    def signatures(rows):
        found = {}
        for i, g in enumerate(rows):
            if g.key not in keys or i + 5 > len(rows):
                continue
            j = i - 1
            if j >= 0 and rows[j] in marks:
                j -= 1
            if j < 0:
                continue
            signature = (rows[j].key, *(v.key for v in rows[i : i + 5]))
            found.setdefault(signature, []).append(g)
        return found

    marks = {m for m, _ in pairs}
    candidates = signatures(translated)
    # Repeated identical contexts are safe only when every occurrence carries
    # the same accent in the same relative position.
    anchors = {b: m for m, b in pairs}
    moved = {}
    if any(base.size <= 0 for base in wanted):
        return {}
    for signature, group in signatures(original).items():
        if not any(g in wanted for g in group):
            continue
        targets = candidates.get(signature, [])
        if len(group) != len(targets) or any(g not in wanted for g in group):
            return {}

        def shape(base):
            mark = anchors[base]
            return (
                mark.key,
                *(round((m - b) / base.size, 2) for m, b in zip(mark.at, base.at, strict=True)),
            )

        if len({shape(g) for g in group}) != 1:
            return {}
        moved.update(zip(group, targets, strict=True))
    return moved


def _pairs(page, left=0):
    return [
        tuple(Glyph((s["font"], c["c"]), c["origin"], s["size"]) for c, s in pair)
        for line in glyph_lines(page)
        for pair in accent_pairs(line, left)
    ]


def _programs(page, pairs):
    programs = defaultdict(set)
    faces = {g.key[0] for pair in pairs for g in pair}
    for ref, _, kind, name, *_ in page.get_fonts():
        face = name.split("+")[-1]
        if ref and face in faces and kind == "Type1":
            data = page.parent.extract_font(ref)[3]
            if data:
                programs[face].add(data)
    return {face: programs[face] for face in faces}


def _uniform_marks(trace, pairs, programs):
    """Only reserve a mark if every occurrence of its base has that same glyph."""
    counts = Counter(g.key for g in trace)
    seen = Counter()
    shapes = defaultdict(set)
    for a, b in pairs:
        if a not in trace or b not in trace or b.size <= 0 or abs(a.size - b.size) > 0.01:
            continue
        if any(len(programs[g.key[0]]) != 1 for g in (a, b)):
            continue
        seen[b.key] += 1
        shapes[b.key].add(
            (
                a.key,
                trace[a],
                trace[b],
                *(round((x - y) / b.size, 2) for x, y in zip(a.at, b.at, strict=True)),
            )
        )
    return {k for k in seen if counts[k] == seen[k] and len(shapes[k]) == 1}


def floating_marks(page, lines, prose):
    """Prevent distant overprints from occupying the space between them.

    The paragraph builder groups by horizontal bands of ink. Repeated
    marks on their own scan line become one paragraph-wide expression
    before the sentence. Reserve just the floating ink as fixed glyphs.
    The verified post-layout pass binds each to its own variable.
    """
    if not any(sum(m["c"] == "\ufffd" for (m, _), _ in accent_pairs(line)) >= 2 for line in lines):
        return
    pairs = [(m, b) for m, b in _pairs(page) if m.key[1] == "\ufffd"]
    allowed = _uniform_marks(dict(traced_glyphs(page)), pairs, _programs(page, pairs))
    if not allowed:
        return
    ink = measured_lines(page)
    for row in ink:
        marks = [(m, b) for m, b in accent_pairs(row) if m[0]["c"] == "\ufffd"]
        if len(marks) < 2 or not all((f["font"], b["c"]) in allowed for _, (b, f) in marks):
            continue
        marks_only = {id(m) for (m, _), _ in marks}
        top = min(
            (c["bbox"][1] for c, _ in row if not c["c"].isspace() and id(c) not in marks_only),
            default=0,
        )
        if max(m["bbox"][3] for (m, _), _ in marks) >= top - 0.3:
            continue
        boxes = []
        for (m, _), (b, _) in marks:
            bx, by = b["origin"]
            if not any(x0 <= bx <= x1 and y0 <= by <= y1 for x0, y0, x1, y1 in prose):
                break
            x, y, r, t = m["bbox"]
            u, v = (x + r) / 2, int((y + t) / 2)
            cut = [u - 0.25, v - 0.25, u + 0.25, v]
            band = pdf.Rect(engine_bounds(cut))
            if not band.intersects(m["bbox"]) or any(
                c is not m and not c["c"].isspace() and band.intersects(c["bbox"])
                for line in ink
                for c, _ in line
            ):
                break
            boxes.append(cut)
        else:
            yield from boxes


def reattachments(source, page, dx, absent=None):
    """Prove displaced marks by the ordered glyphs in each original font.

    An overlay can be extracted as a line above its formula. Reflow then
    separates the base and mark, sometimes by an entire line. Never match
    to the nearest letter, which can be an unrelated variable.
    """
    pairs = _pairs(source)
    old, new = glyphs(source), glyphs(page, dx)
    # The compositor can move all wide hats to the start of their paragraph,
    # ahead of unrelated single-letter accents in the same source page.
    ordinary = _accent_moves(old, new, pairs, absent, False)
    if absent:
        attached = _pairs(page, dx)
        # A sentence can move another, already marked, variable in front
        # of the missing one. Do not spend its accent on the first match.
        if not ordinary or any(mark in ordinary for mark, _ in attached):
            ordinary = _scripted_accents(old, new, pairs, attached, absent)
            if not ordinary:
                ordinary = _context_accents(old, new, pairs, attached, absent)
        if any(mark == "\ufffd" for mark, _ in absent):
            # The same replacement character can represent a hat, an
            # operator or several different delimiters in an extension font.
            ordinary = _encoded_accents(source, page, dx, pairs, attached, absent)
    return ordinary | _accent_moves(old, new, list(_wide_pairs(source)), absent, True)


def _encoded_accents(source, page, dx, pairs, attached, absent):
    """Distinguish unencoded marks by glyph ID in the same embedded program."""
    wanted = [(a, b) for a, b in pairs if (a.key[1], b.key[1]) in absent]
    if not wanted:
        return {}
    old, new = dict(traced_glyphs(source)), dict(traced_glyphs(page, dx))
    if any(g not in old for pair in wanted for g in pair):
        return {}
    programs = _programs(source, wanted)
    if any(len(v) != 1 for v in programs.values()) or programs != _programs(page, wanted):
        return {}
    # A base may also occur without a mark. Require matching neighbours
    # in its own mathematical alphabet, irrespective of translated prose.
    for key in {b.key for _, b in wanted}:

        def context(trace, key=key):
            alphabet = [g.key for g in trace if g.key[0] == key[0] and g.key[1].isalpha()]
            return [alphabet[max(0, i - 2) : i + 3] for i, k in enumerate(alphabet) if k == key]

        before, after = context(old), context(new)
        if len(before) != len(after):
            return {}
        required = {b for _, b in wanted if b.key == key}
        if len(before) != len(required):
            bases = [g for g in old if g.key == key]
            for index, b in enumerate(bases):
                if b in required and (
                    before[index] != after[index]
                    or before.count(before[index]) != after.count(after[index])
                ):
                    return {}

    # A hat and tilde may have the same Unicode fallback. Match each
    # shape independently and require a bijection within that shape.
    by_mark = defaultdict(list)
    for a, b in wanted:
        by_mark[a.key, old[a]].append((a, b))
    moves = {}
    uniform = _uniform_marks(old, wanted, programs)
    for mark, sequence in by_mark.items():
        if mark[0][1] == "\ufffd" and any(abs(a.size - b.size) > 0.01 for a, b in sequence):
            return {}
        identities = {mark, *((b.key, old[b]) for _, b in sequence)}
        before = [g for g, gid in old.items() if (g.key, gid) in identities]
        after = [g for g, gid in new.items() if (g.key, gid) in identities]
        changed = _accent_moves(before, after, sequence, absent, False, uniform)
        if any(g in moves for g in changed):
            return {}
        moves.update(changed)
    targets = {b for b, _ in moves.values()}
    if len(targets) != len(moves):
        return {}
    if any(mark in moves or base in targets for mark, base in attached):
        return {}
    return moves


def _scripted_accents(old, new, pairs, attached, absent):
    """Compare repeated marked variables by the complete base and index.

    A plain prose letter can disappear in translation. It is not an
    occurrence of the same subscripted variable. Require every index
    to retain its font, offset, size and order. Already attached marks
    of other variables cannot participate in this recovery.
    """
    pending = [(m, b) for m, b in pairs if (m.key[1], b.key[1]) in absent]
    if not pending or len({(m.key, b.key) for m, b in pending}) != 1:
        return {}
    mark, base = pending[0]

    def scope(stream, bound):
        fixed = {m for m, b in bound if b.key != base.key}
        marks = [m for m in stream if m.key == mark.key and m not in fixed]
        indexed = {}
        for b, t in zip(stream, stream[1:], strict=False):
            if b.key != base.key or b.size <= 0 or not 0.45 * b.size < t.size < 0.9 * b.size:
                continue
            x = (t.at[0] - b.at[0]) / b.size
            y = (t.at[1] - b.at[1]) / b.size
            if 0 < x < 1.5 and 0.08 < y < 0.7:
                indexed[b] = t.key, round(t.size / b.size, 2), round(x, 2), round(y, 2)
        return marks, indexed

    source_marks, source = scope(old, pairs)
    dest_marks, dest = scope(new, attached)
    if len(source_marks) != len(pending) or list(source.values()) != list(dest.values()):
        return {}
    moves = _accent_moves([*source_marks, *source], [*dest_marks, *dest], pending, absent, False)
    destinations = {b for b, _ in moves.values()}
    if any(a in moves or b in destinations for a, b in attached):
        return {}
    return moves


def _context_accents(old, new, pairs, attached, absent):
    """Match function calls and free indexed operands by their printed context.

    Identical function calls can trade places in translation. All occurrences
    of the same base and first operand must have the same printed mark and
    offset, and every proposed mark must be a loose glyph at the right scale.
    """
    styles = {b: m for m, b in pairs}
    bases = {b.key for m, b in pairs if (m.key[1], b.key[1]) in absent}
    if not bases:
        return {}

    def patterns(stream):
        groups = defaultdict(list)
        for base, following, arg in zip(stream, stream[1:], stream[2:], strict=False):
            if base.key not in bases or base.size <= 0:
                continue
            x = (following.at[0] - base.at[0]) / base.size
            y = (following.at[1] - base.at[1]) / base.size
            if not 0 < x < 1.3:
                continue
            if following.key[1] == "(" and abs(y) < 0.1 and arg.key[1].isalpha():
                # A line can wrap immediately after the opening fence.
                gap = (arg.at[0] - following.at[0]) / base.size
                rise = (arg.at[1] - base.at[1]) / base.size
                if (0 < gap < 1 and abs(rise) < 0.15) or (gap < 0 and 0.75 < rise < 2):
                    groups["call", base.key, arg.key].append(base)
            elif (
                0.45 < following.size / base.size < 0.9
                and 0.08 < y < 0.7
                and following.key[1].isalnum()
                and arg.size > base.size * 0.9
                and (arg.key[1] in " .,;。，；" or arg.key[1].islower())
            ):
                groups["index", base.key, following.key, round(x, 2), round(y, 2)].append(base)
        return groups

    source, dest = patterns(old), patterns(new)
    fixed = dict(attached)
    targets = set(fixed.values())
    keys = {m.key for m, b in pairs if (m.key[1], b.key[1]) in absent}
    loose = [m for m in new if m.key in keys and m not in fixed]
    moves = {}
    for key, group in source.items():
        if len(group) != len(dest[key]) or any(b not in styles for b in group):
            continue
        signatures = {
            (
                styles[b].key,
                round(styles[b].size / b.size, 3),
                *(round((x - y) / b.size, 3) for x, y in zip(styles[b].at, b.at, strict=True)),
            )
            for b in group
        }
        if len(signatures) != 1:
            continue
        ((face, scale, _, _),) = signatures
        sample = group[0]
        for b in dest[key]:
            if b in targets:
                continue
            mark = next(
                (m for m in loose if m.key == face and abs(m.size - b.size * scale) < 0.01), None
            )
            if mark is None:
                return {}
            loose.remove(mark)
            pos = tuple(
                t + (x - y) * b.size / sample.size
                for t, x, y in zip(b.at, styles[sample].at, sample.at, strict=True)
            )
            moves[mark] = (b, pos)
    # Other sizes can belong to a stacked accent. Two viable origins
    # for a single displacement are ambiguous even if their ink agrees.
    if any(g.key == m.key and abs(g.size - m.size) < 0.01 for g in loose for m in moves):
        return {}
    return moves


def _accent_moves(old, new, pairs, absent, wide, uniform=()):
    if absent is not None:
        pairs = [(a, b) for a, b in pairs if (a.key[1], b.key[1]) in absent]
    if not pairs:
        return {}
    mapping = {}
    context = None
    for side in (0, 1):
        keys = {pair[side].key for pair in pairs}
        orig = [glyph for glyph in old if glyph.key in keys]
        dest = [glyph for glyph in new if glyph.key in keys]
        if wide and side == 0 and len(orig) != len(pairs):
            return {}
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
        if wide:
            mapping.update(_wide_bases(old, new, pairs))
            continue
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
        if abs(a.size - mark.size * scale) > 0.01 and not (
            mark.key[1] == "\ufffd" and base.key in uniform and abs(a.size - mark.size) < 0.01
        ):
            return {}
        pos = tuple(t + (x - y) * scale for t, x, y in zip(b.at, mark.at, base.at, strict=True))
        if dist(pos, a.at) > 0.2:
            if wide and not _same_cluster(old, new, base, b, scale):
                return {}
            if context:
                # Confirm the same formula follows the base, including
                # its subscript. Parentheses can be re-typeset in CJK.
                i, j = context[0][base], context[1][b]
                tail = [g.key[1] for g in old[i : i + 3]]
                if len(tail) != 3 or tail != [g.key[1] for g in new[j : j + 3]]:
                    return {}
            moves[a] = (b, pos)
    return moves


def _same_cluster(old, new, base, translated, scale):
    """Prove that the mathematical group retained its internal geometry."""
    i, j = old.index(base), new.index(translated)
    before, after = old[i : i + 5], new[j : j + 5]
    if len(before) != 5 or len(after) != 5:
        return False
    for a, b in zip(before, after, strict=True):
        if a.key != b.key or abs(a.size * scale - b.size) > 0.01:
            return False
        for x, y, u, v in zip(a.at, base.at, b.at, translated.at, strict=True):
            if abs((x - y) * scale - (u - v)) > 0.02:
                return False
    return True
