"""Restore glyph orientation and resolve decorations that collide with reflowed text."""

from __future__ import annotations

import os
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

import pymupdf as pdf

from scisvc.inspection.pages import SourcePages
from scisvc.translation.callouts import callout_repairs
from scisvc.translation.citation_layout import joined_citations
from scisvc.translation.formula_boxes import measured_lines, painted_span, precise_ink
from scisvc.translation.geometry import background_rects
from scisvc.translation.graphics import (
    fit_cells,
    move_glyph_runs,
    overrunning_cells,
    restore_accents,
    restore_labels,
    unpaint,
)
from scisvc.translation.line_edges import prose_spacing


def _text_lines(page, *, ink):
    flags = pdf.TEXTFLAGS_TEXT | (pdf.TEXT_ACCURATE_BBOXES if ink else 0)
    for block in page.get_text("dict", flags=flags)["blocks"]:
        yield from block.get("lines", ())


def _spans(page, *, ink=False):
    for line in _text_lines(page, ink=ink):
        for span in line["spans"]:
            if span["text"].strip():
                yield span


def _crossings(rule, spans):
    """Measure actual horizontal overlap, independent of PDF font-run boundaries."""
    width = 0.0
    crossed = []
    for span in spans:
        x0, y0, x1, _ = span["bbox"]
        baseline, size = span["origin"][1], span["size"]
        if not max(y0 + 0.23 * size, baseline - 0.72 * size) < rule.y0 < baseline - 0.22 * size:
            continue
        overlap = min(x1, rule.x1) - max(x0, rule.x0)
        if overlap > 0:
            width += overlap
            crossed.append(span)
    return crossed if width >= min(60, rule.width * 0.48) else []


def _visible_crossings(page, path, spans, paths):
    """Confirm occlusion in the rendered strip, not just in bounding boxes.

    A figure's horizontal connector can run behind opaque label backgrounds.
    A path bounding box can also contain holes. Discount an overlap only when
    a later opaque fill covers its bounds and the rule's ink is absent there.
    Strokes, transparent paint and indeterminate colours keep their warnings.
    """
    r = path["rect"]
    color = path.get("fill")
    if (
        path["type"] != "f"
        or path.get("fill_opacity") != 1
        or not color
        or len(color) != 3
        or not 0.55 <= r.height <= 1.5
        or r.width > 2000
        or page.rotation
    ):
        return spans
    covers = [
        p["rect"]
        for p in paths
        if p["type"] == "f"
        and p["seqno"] > path["seqno"]
        and p.get("fill_opacity") == 1
        and p["rect"].height > r.height
        and p["rect"].intersects(r)
    ]
    if not covers:
        return spans
    visible = []
    rgb = tuple(round(c * 255) for c in color)
    for span in spans:
        band = r & pdf.Rect(span["bbox"])
        if band.is_empty or not any(c.contains(band) for c in covers):
            visible.append(span)
            continue
        pixels = page.get_pixmap(matrix=pdf.Matrix(3, 3), clip=band, annots=False)
        if not pixels.width or not pixels.height:
            visible.append(span)
            continue
        data = pixels.samples
        if any(
            all(abs(data[i + j] - k) < 16 for j, k in enumerate(rgb))
            for i in range(0, len(data), 3)
        ):
            visible.append(span)
    return _crossings(r, visible)


def crossed_rules(page, paths=None):
    if paths is None:
        paths = page.get_drawings()
    spans = None
    for path in paths:
        rule = path["rect"]
        if rule.width < 40 or rule.height > 1.5:
            continue
        if spans is None:
            spans = list(_spans(page))
        if crossed := _crossings(rule, spans):
            if shown := _visible_crossings(page, path, crossed, paths):
                yield path, shown, spans, paths


def _plain_stroke(drawing, offset):
    rule = drawing["rect"]
    return (
        drawing["type"] == "s"
        and len(drawing["items"]) == 1
        and drawing["items"][0][0] == "l"
        and rule.height <= 0.01
        and 0 < drawing["width"] <= 1
        and drawing.get("color") == (0.0, 0.0, 0.0)
        and drawing.get("stroke_opacity") == 1
        and drawing.get("dashes") == "[] 0"
        and drawing.get("lineCap") == (0, 0, 0)
        and rule.x0 >= offset
    )


def _table_edges(paths, offset):
    """A short header and a body bounded by the same three plain strokes."""
    bars = defaultdict(list)
    for path in paths:
        r = path["rect"]
        if r.width > 100 and _plain_stroke(path, offset):
            bars[round(r.x0), round(r.x1)].append(path)
    for group in bars.values():
        if len(group) != 3:
            continue
        top, header, bottom = sorted(group, key=lambda p: p["rect"].y0)
        height = header["rect"].y0 - top["rect"].y0
        if 6 < height < 32 and bottom["rect"].y0 - header["rect"].y0 > height:
            yield bottom


def table_contacts(page, offset, paths):
    """Even one ideograph can cross the bottom rule in a narrow cell."""
    ink = None
    for line in _table_edges(paths, offset):
        if ink is None:
            ink = [c for row in measured_lines(page) for c, _ in row if c["c"].strip()]
        r = line["rect"]
        hits = [
            ch
            for ch in ink
            if "\u3400" <= ch["c"] <= "\u9fff"
            and r.x0 < ch["origin"][0] < r.x1
            and ch["bbox"][1] + 0.15 < r.y0 < ch["bbox"][3] - 0.15
        ]
        if hits:
            yield line, hits


def _table_clearance(source, page, line, hits, paths):
    """Move the original open table edge down only through proven whitespace."""
    rule = line["rect"]
    if not any(
        max(abs(x - y) for x, y in zip(p["rect"], rule, strict=True)) < 0.25
        for p in _table_edges(source.get_drawings(), 0)
    ):
        return
    before = max(
        (
            c["bbox"][3]
            for row in measured_lines(source)
            for c, _ in row
            if rule.x0 < c["origin"][0] < rule.x1 and c["bbox"][1] < rule.y0
        ),
        default=rule.y0,
    )
    gap = rule.y0 - before
    bottom = max(c["bbox"][3] for c in hits)
    height = max(c["bbox"][3] - c["bbox"][1] for c in hits)
    if not 1 <= gap <= 2 * height or bottom - rule.y0 > height / 3:
        return
    y = bottom + min(gap, height / 2)
    if y + 2 > page.rect.y1 or any(
        s["bbox"][0] < rule.x1
        and s["bbox"][2] > rule.x0
        and s["bbox"][1] < y + 2
        and s["bbox"][3] > bottom + 0.1
        for s in _spans(page, ink=True)
    ):
        return
    return _free_stroke(page, line, y, paths)


def ruled_headings(page, offset, paths=None):
    """A short heading can hit the top rule with only one or two glyphs.

    A parallel rule below it establishes the bounds of the whole row.
    Require one common baseline and actual ink across the upper stroke.
    """
    if paths is None:
        paths = page.get_drawings()
    bars = sorted(
        (p["rect"] for p in paths if _plain_stroke(p, offset) and p["rect"].width > 100),
        key=lambda r: (round(r.x0), round(r.x1), r.y0),
    )
    ink = None
    for upper, lower in pairwise(bars):
        if (
            abs(upper.x0 - lower.x0) > 0.5
            or abs(upper.x1 - lower.x1) > 0.5
            or not 6 < lower.y0 - upper.y0 < 32
        ):
            continue
        if ink is None:
            ink = [(g, s) for line in measured_lines(page) for g, s in line if not g["c"].isspace()]
        area = pdf.Rect(upper.x0 - 1, upper.y0, upper.x1 + 1, lower.y0)
        row = [g for g, _ in ink if area.contains(pdf.Point(g["origin"]))]
        if not row or not any("\u3400" <= g["c"] <= "\u9fff" for g in row):
            continue
        y = row[0]["origin"][1]
        if any(abs(g["origin"][1] - y) > 0.05 for g in row):
            continue
        top = min(g["bbox"][1] for g in row)
        bottom = max(g["bbox"][3] for g in row)
        if top + 0.15 < area.y0 < bottom and bottom < area.y1:
            yield area, (area.height - (bottom - top)) / 2, area.y0 - top


def _center_headings(source, page, paths):
    for area, clearance, overlap in ruled_headings(page, 0, paths):
        if clearance < 1 or overlap > area.height / 3:
            continue

        def same_row(rect, area=area):
            return abs(rect.x0 - area.x0 - 1) < 0.6 and abs(rect.x1 - area.x1 + 1) < 0.6

        bars = [
            p["rect"] for p in source.get_drawings() if _plain_stroke(p, 0) and same_row(p["rect"])
        ]
        if not all(any(abs(b.y0 - y) < 0.2 for b in bars) for y in [area.y0, area.y1]):
            continue
        if any(
            op != "fill-text" and pdf.Rect(box).intersects(area + (0, 1, 0, -1))
            for op, box in page.get_bboxlog()
        ):
            continue
        if any(link["from"].intersects(area) for link in page.get_links()):
            continue
        yield area, 0.0, clearance + overlap


def _rule_bands(paths):
    for p in paths:
        r = p["rect"]
        if r.width <= 100:
            continue
        if _plain_stroke(p, 0):
            yield r + (0, -p["width"] / 2, 0, p["width"] / 2)
        elif (
            p["type"] == "f"
            and len(p["items"]) == 1
            and p["items"][0][0] == "re"
            and p["fill"] == (0.0, 0.0, 0.0)
            and p["fill_opacity"] == 1
            and 0 < r.height <= 1.5
        ):
            yield r


def _line_ink(page):
    with precise_ink():
        lines = list(_text_lines(page, ink=True))
    for line in lines:
        spans = line["spans"]
        bases = {round(s["origin"][1], 1) for s in spans}
        # Mixed baselines, scripts and rotated lines still occupy space.
        single = line["dir"] == (1.0, 0.0) and len(bases) == 1 and all(map(painted_span, spans))
        yield pdf.Rect(line["bbox"]), bases.pop() if single else None, spans


def _crowded_lines(source, page, paths):
    """Restore the printed gap below a rule without displacing the table itself.

    Use the painted edge, not the path centre. At 144 dpi a clearance
    below half a point may leave no white pixel. Require an unambiguous
    source baseline and keep at least one point on either side of the row.
    """
    bars = list(_rule_bands(paths))
    if not bars:
        return
    ink = sorted(_line_ink(page), key=lambda item: item[0].y0)
    tops = [box.y0 for box, _, _ in ink]
    reference = None
    for r in bars:
        start, stop = bisect_right(tops, r.y1 - 0.5), bisect_left(tops, r.y1 + 0.5)
        for box, y, spans in ink[start:stop]:
            gap = box.y0 - r.y1
            if y is None or not r.x0 < box.x0 < box.x1 < r.x1:
                continue
            if not any(re.search(r"[\u3400-\u9fff]", s["text"]) for s in spans):
                continue
            if reference is None:
                reference = list(_line_ink(source))
                original = list(_rule_bands(source.get_drawings()))
                obstacles = [pdf.Rect(b) for op, b in page.get_bboxlog() if op != "fill-text"]
                obstacles.extend(link["from"] for link in page.get_links())
            if not any(
                max(abs(a - b) for a, b in zip(r, bar, strict=True)) < 0.1 for bar in original
            ):
                continue
            em = max(s["size"] for s in spans)
            before = [
                old.y0 - r.y1
                for old, base, _ in reference
                if base is not None
                and abs(base - y) < em / 3
                and abs(box.x0 - old.x0) < em / 4
                and r.x0 < old.x0 < old.x1 < r.x1
            ]
            if len(before) != 1 or before[0] < 1:
                continue
            height = max(box.y1, y) - box.y0
            bottom = min(
                (
                    b.y0
                    for b, _, _ in ink
                    if b is not box and b.x1 > r.x0 and b.x0 < r.x1 and b.y1 > r.y1
                ),
                default=page.rect.y1,
            )
            margin = min(before[0], 0.2 * em, (bottom - r.y1 - height) / 2)
            if margin < 1:
                continue
            area = pdf.Rect(r.x0, r.y1 + 0.01, r.x1, r.y1 + height + margin + 1)
            if not page.rect.contains(area) or any(area.intersects(b) for b in obstacles):
                continue
            yield pdf.Rect(r.x0, y - 0.14, r.x1, y + 0.14), 0, margin - gap


def _paired_baselines(source, page, paths):
    """Align single-line descriptions with their label in a ruled table.

    A short fallback line sits on the bottom of its cell whereas a
    translated paragraph keeps the source baseline. Account for the
    actual ascenders and descenders of both. Leave links, scripts and
    cells with more than one line undisturbed.
    """
    bars = [(p["seqno"], p["rect"]) for p in paths if _plain_stroke(p, 0) and p["rect"].width > 100]
    if len(bars) < 3:
        return
    ink = original = None
    for path in paths:
        divider = path["rect"]
        if not (
            path["type"] == "s"
            and divider.x0 > 0
            and divider.width < 0.05
            and divider.height > 32
            and len(path["items"]) == 1
            and path["items"][0][0] == "l"
        ):
            continue
        rows = {
            k: r
            for k, r in bars
            if r.x0 < divider.x0 < r.x1 and divider.y0 - 0.5 <= r.y0 <= divider.y1 + 0.5
        }
        if len(rows) < 3:
            continue
        bar = next(iter(rows.values()))
        left, right = bar.x0, bar.x1
        if any(abs(r.x0 - left) > 0.5 or abs(r.x1 - right) > 0.5 for r in rows.values()):
            continue
        frame = pdf.Rect(left, divider.y0, right, divider.y1)
        # The PDF paint order identifies the exact strokes. An image,
        # a second divider or a filled cell disqualifies the table.
        if any(
            k not in rows
            and k != path["seqno"]
            and op != "fill-text"
            and pdf.Rect(box).intersects(frame)
            for k, (op, box) in enumerate(page.get_bboxlog())
        ):
            continue
        if original is None:
            original = {
                tuple(round(x, 1) for x in p["rect"])
                for p in source.get_drawings()
                if p["type"] == "s"
            }
        if any(tuple(round(x, 1) for x in r) not in original for r in (divider, *rows.values())):
            continue
        if ink is None:
            ink = [
                (g, f["size"]) for line in measured_lines(page) for g, f in line if g["c"].strip()
            ]
        links = [item["from"] for item in page.get_links()]
        links.extend(item["from"] for item in source.get_links())
        edges = sorted(r.y0 for r in rows.values())
        if edges[0] - divider.y0 >= 6:
            edges.insert(0, divider.y0)
        for top, bottom in pairwise(edges):
            area = pdf.Rect(left, top, right, bottom)
            if any(link.intersects(area) for link in links):
                continue
            row = [(g, size) for g, size in ink if area.contains(pdf.Point(g["origin"]))]
            if not row:
                continue
            em = row[0][1]
            columns = [
                [g for g, _ in row if (g["origin"][0] < divider.x0) == side]
                for side in (True, False)
            ]
            if not all(
                any("\u3400" <= g["c"] <= "\u9fff" for g in col)
                and all(abs(g["origin"][1] - col[0]["origin"][1]) < 0.1 for g in col)
                for col in columns
            ) or any(abs(size - em) > 0.2 for _, size in row):
                continue
            ascent = max(g["origin"][1] - g["bbox"][1] for g, _ in row)
            descent = max(g["bbox"][3] - g["origin"][1] for g, _ in row)
            # In a tall row, align near its first line. Font extents can
            # exceed a normal line height even when the cell has room.
            line_height = max(1.3 * em, ascent + descent + 0.2 * em)
            margin = (min(area.height, line_height) - ascent - descent) / 2
            target = top + ascent + margin
            first, second = (col[0]["origin"][1] for col in columns)
            if margin < 0.8 or max(abs(target - first), abs(target - second)) > 0.35 * em:
                continue
            if (
                min(first, second) - ascent > top + 0.75
                and max(first, second) + descent < bottom - 0.75
                and abs(first - second) < 0.2 * em
            ):
                continue
            yield pdf.Rect(left, top, divider.x0, bottom), 0.0, target - first
            yield pdf.Rect(divider.x0, top, right, bottom), 0.0, target - second


def _position(source, page, drawing, crossed, spans, paths):
    """Only an isolated source stroke in a prose gap may move to an adjacent gap."""
    # When a row overflows, raising its bottom edge would put it outside
    # the table. Only _table_clearance can reposition these strokes.
    if not _plain_stroke(drawing, 0) or any(edge is drawing for edge in _table_edges(paths, 0)):
        return
    rule = drawing["rect"]
    if not any(
        max(abs(a - b) for a, b in zip(path["rect"], rule, strict=True)) < 0.25
        for path in source.get_drawings()
    ):
        return
    source_text = list(_spans(source))
    if any(
        span["bbox"][0] < rule.x1
        and span["bbox"][2] > rule.x0
        and span["bbox"][1] <= rule.y0 <= span["bbox"][3]
        for span in source_text
    ):
        return
    # The source line above the rule must contain prose. This excludes
    # fraction bars, grid cells with bare values, and most diagram strokes.
    if not any(
        s["bbox"][0] < rule.x1
        and s["bbox"][2] > rule.x0
        and 0 < rule.y0 - s["bbox"][3] < s["size"]
        and sum(any(c.isalpha() for c in word) for word in s["text"].split()) >= 3
        for s in source_text
    ):
        return
    top = min(s["bbox"][1] for s in crossed)
    size = max(s["size"] for s in crossed)
    edges = [
        s["bbox"][3]
        for s in spans
        if s["bbox"][0] < rule.x1 and s["bbox"][2] > rule.x0 and s["bbox"][1] < top
    ]
    if not edges or top - max(edges) <= drawing["width"]:
        return
    # Preserve the original clearance above the note. Moving to the
    # midpoint of a newly large gap can put the separator in the body
    # of the article, far from the text it belongs to.
    clearance = min(
        (
            s["bbox"][1] - rule.y0
            for s in source_text
            if s["bbox"][0] < rule.x1 and s["bbox"][2] > rule.x0 and s["bbox"][1] > rule.y0
        ),
        default=None,
    )
    if clearance is None:
        return
    y = max((top + max(edges)) / 2, top - max(clearance, drawing["width"]))
    if not 0 < rule.y0 - y <= size:
        return
    return _free_stroke(page, drawing, y, paths)


def _free_stroke(page, drawing, y, paths):
    rule = drawing["rect"]
    strip = pdf.Rect(rule.x0 - 3, min(y, rule.y0) - 3, rule.x1 + 3, max(y, rule.y0) + 3)
    if any(
        path is not drawing and strip.intersects(path["rect"] + (-0.2, -0.2, 0.2, 0.2))
        for path in paths
    ):
        return
    if any(strip.intersects(link["from"]) for link in page.get_links()):
        return
    if any(strip.intersects(image["bbox"]) for image in page.get_image_info()):
        return
    return y


def _inline_words(page):
    """Require both neighbouring words on one continuous line of prose."""
    for block in page.get_text("dict", flags=pdf.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", ()):
            runs = [s for s in line["spans"] if s["text"].strip()]
            if len(runs) < 3 or line["dir"] != (1.0, 0.0):
                continue
            if sum(w.isalpha() for s in runs for w in s["text"].split()) < 5:
                continue
            for left, run, right in zip(runs, runs[1:], runs[2:], strict=False):
                b = pdf.Rect(run["bbox"])
                if max(b.x0 - left["bbox"][2], right["bbox"][0] - b.x1) < run["size"]:
                    yield b, run["text"].strip()


def _detached(source, page, paths):
    """A source word's background can obscure different text after reflow.

    Require the same fill in both files, tightly enclosing a complete
    inline run in the source only. Keep charts and table cells intact.
    Never infer which translated word should inherit a lost highlight.
    """
    targets = list(background_rects(paths))
    if not targets:
        return []
    originals = dict(background_rects(source.get_drawings()))
    if not originals:
        return []
    runs = list(_inline_words(source))
    masks = []
    for key, path in targets:
        if key not in originals:
            continue
        original = originals[key]["rect"]
        target = path["rect"]
        for box, word in runs:
            if not original.contains(box) or original.height > 1.65 * box.height:
                continue
            if original.width - box.width > box.height or word in page.get_text(clip=target):
                continue
            if any(p is not path and target.intersects(p["rect"]) for p in paths):
                continue
            masks.append(target)
            break
    return masks


def _underlines(source, page, paths):
    """Omit a prose underline only if its exact words no longer sit above it."""

    def key(rect):
        return tuple(round(v, 1) for v in rect)

    rules = {key(p["rect"]): p["rect"] for p in paths if _plain_stroke(p, 0)}
    if not rules:
        return []
    rows = sorted(
        (
            p["rect"]
            for p in source.get_drawings()
            if _plain_stroke(p, 0) and key(p["rect"]) in rules
        ),
        key=lambda r: r.y0,
    )
    if not rows:
        return []
    heights = [r.y0 for r in rows]
    masks = []
    for block in source.get_text("rawdict", flags=pdf.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", ()):
            if line["dir"] != (1.0, 0.0):
                continue
            x, y, right, bottom = line["bbox"]
            first = bisect_left(heights, y)
            last = bisect_right(heights, bottom + 0.5 * (bottom - y))
            nearby = [r for r in rows[first:last] if x - 1 <= r.x0 < r.x1 <= right + 1]
            if not nearby:
                continue
            glyphs = [(g, span["size"]) for span in line["spans"] for g in span["chars"]]
            text = "".join(g["c"] for g, _ in glyphs)
            if len(re.findall(r"\b[A-Za-z]{3,}", text)) < 3:
                continue
            initials = {}
            for r in nearby:
                hit = [
                    (g, size)
                    for g, size in glyphs
                    if not g["c"].isspace() and r.x0 < (g["bbox"][0] + g["bbox"][2]) / 2 < r.x1
                ]
                if (
                    not hit
                    or max(abs(hit[0][0]["bbox"][0] - r.x0), abs(hit[-1][0]["bbox"][2] - r.x1))
                    > 0.5
                ):
                    continue
                if not all(0 < r.y0 - g["origin"][1] < 0.5 * size for g, size in hit):
                    continue
                phrase = "".join(g["c"] for g, _ in hit)
                if len(phrase) == 1 and phrase.isascii() and phrase.isupper():
                    initials[r.x0] = (phrase, r)
                    continue
                if phrase == "".join(text.split()) or not re.fullmatch(
                    "[A-Za-z][A-Za-z-]{2,}", phrase
                ):
                    continue
                rect = rules[key(r)]
                size = hit[0][1]
                zone = rect + (-1, -1.5 * size, 1, 0.4 * size)
                if phrase not in "".join(page.get_text(clip=zone).split()):
                    masks.append(rect)
            # Authors sometimes underline just the initials expanded in a
            # title. Only a complete sequence spelling the declared name counts.
            if initials and (name := re.match(r"([A-Z]{2,}):", text.strip())):
                letters = [initials[x] for x in sorted(initials)]
                if "".join(c for c, _ in letters) == name[1]:
                    for c, r in letters:
                        rect = rules[key(r)]
                        if c not in page.get_text(clip=rect + (-0.5, -(bottom - y) * 1.3, 0.5, 1)):
                            masks.append(rect)
    return masks


def _framed_title(source, page, paths, detached):
    """A centered title may end in one or two Han glyphs after translation.

    Require the same two rules enclosing just the title on both pages. The rules
    provide independently verified free width, unlike a bounding box predicted
    by the detector. Never expand into an affiliation, chart, link or formula.
    """
    if page.number:
        return
    bars = [
        p["rect"]
        for p in paths
        if _plain_stroke(p, 0)
        and p["rect"].width > source.rect.width * 0.65
        and p["rect"].y0 < source.rect.height / 4
    ]
    if len(bars) != 2:
        return
    upper, lower = sorted(bars, key=lambda r: r.y0)
    if abs(upper.x0 - lower.x0) > 1 or abs(upper.x1 - lower.x1) > 1:
        return
    band = pdf.Rect(upper.x0, upper.y0 + 1, upper.x1, lower.y0 - 1)
    originals = [p["rect"] for p in source.get_drawings() if _plain_stroke(p, 0)]
    if not all(
        any(all(abs(x - y) < 0.1 for x, y in zip(r, bar, strict=True)) for r in originals)
        for bar in bars
    ):
        return
    if any(band.intersects(link["from"]) for link in source.get_links()):
        return
    center = (band.x0 + band.x1) / 2
    heading = [s for s in _spans(source) if band.intersects(s["bbox"])]
    if len(heading) != 2 or any(
        abs((s["bbox"][0] + s["bbox"][2]) / 2 - center) > s["size"] for s in heading
    ):
        return
    if any(
        op not in {"fill-text", "stroke-text"}
        and band.intersects(rect)
        and not any(pdf.Rect(rect).intersects(r + (-1, -1, 1, 1)) for r in detached)
        for op, rect in page.get_bboxlog()
    ):
        return
    lines = [s for s in _spans(page) if band.intersects(s["bbox"])]
    if len(lines) != 2:
        return
    a, b = lines
    size = a["size"]
    if (
        size < 11
        or a["font"] != b["font"]
        or abs(size - b["size"]) > 0.01
        or not re.fullmatch(r"[\u3400-\u9fff]{1,2}", b["text"])
        or len(re.findall(r"[\u3400-\u9fff]", a["text"])) < 6
        or abs(a["bbox"][0] - b["bbox"][0]) > 1
        or not size < b["origin"][1] - a["origin"][1] < 2.2 * size
        or not all(band.contains(s["bbox"]) for s in lines)
    ):
        return
    first, last = pdf.Rect(a["bbox"]), pdf.Rect(b["bbox"])
    if first.width + last.width + 2 * size > band.width:
        return
    x = center - (first.width + last.width) / 2
    y = (band.y0 + band.y1 - first.y0 - first.y1) / 2
    return [(first, x - first.x0, y), (last, x + first.width - last.x0, y + first.y0 - last.y0)]


def _proof(page, masks):
    pix = page.get_pixmap(colorspace=pdf.csRGB)
    for box in masks:
        pix.clear_with(255, box.irect)
    # PDF normalization may round text matrices by a fraction of a point.
    # Compare the rendered pixels and the exact, ordered text independently.
    return pix.digest, page.get_text("text", flags=pdf.TEXTFLAGS_TEXT), page.get_links()


def _aligned_pages(page, source):
    return (
        not page.rotation
        and not source.rotation
        and not page.first_annot
        and abs(page.rect.width - source.rect.width) <= 0.5
        and abs(page.rect.height - source.rect.height) <= 0.5
    )


def _reflected_fonts(page):
    """Index Type 3 resources whose glyph coordinates grow downwards."""
    candidates = {}
    for xr, _, kind, _, name, *_ in page.get_fonts():
        if not xr or kind != "Type3":
            continue
        typ, raw = page.parent.xref_get_key(xr, "FontMatrix")
        if typ != "array":
            continue
        try:
            a, b, c, d, e, f = map(float, raw[1:-1].split())
        except ValueError:
            continue
        if a > 0 > d and not (b or c or e or f):
            candidates[f"Type3 ({xr} 0 R)"] = xr, name, raw
    return candidates


def _glyph_ink(page, fonts):
    """Read actual ink relative to the baseline, independent of text scaling."""
    flags = pdf.TEXTFLAGS_TEXT | pdf.TEXT_ACCURATE_BBOXES | pdf.TEXT_IGNORE_ACTUALTEXT
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block["lines"]:
            for span in line["spans"]:
                font = fonts.get(span["font"])
                if not font:
                    continue
                size = span["size"]
                for ch in span["chars"]:
                    if ch.get("synthetic"):
                        continue
                    x0, y0, _, y1 = ch["bbox"]
                    if y1 <= y0 or size <= 0:
                        continue
                    y = ch["origin"][1]
                    yield (
                        font,
                        x0,
                        line["dir"],
                        ch["c"],
                        round((y - y0) / size, 1),
                        round((y1 - y) / size, 1),
                    )


def _orient_fonts(doc, source):
    # Some TeX fonts use a reflected FontMatrix and a compensating text
    # matrix. Reflow resets the latter. Change the shared font only if
    # the ink in every occurrence mirrors the corresponding source glyph.
    mirrored = {}
    keep = set()
    for page in doc:
        fonts = _reflected_fonts(page)
        if not fonts:
            continue
        ref = source[page.number]
        if not _aligned_pages(page, ref):
            keep.update(xr for xr, _, _ in fonts.values())
            continue
        originals = {
            (name, raw, text, above, below)
            for (_, name, raw), _, direction, text, above, below in _glyph_ink(
                ref, _reflected_fonts(ref)
            )
            if direction == (1, 0)
        }
        for (xr, name, raw), x, direction, text, above, below in _glyph_ink(page, fonts):
            if (
                x < 0
                or direction != (1, 0)
                or (name, raw, text, below, above) not in originals
                or (name, raw, text, above, below) in originals
            ):
                keep.add(xr)
            else:
                mirrored[xr] = raw

    restore = mirrored.keys() - keep
    for xr in restore:
        matrix = mirrored[xr][1:-1].split()
        matrix[3] = matrix[3].removeprefix("-")
        doc.xref_set_key(xr, "FontMatrix", "[" + " ".join(matrix) + "]")
    return len(restore)


def _wrapped_labels(source, page, paths):
    """Rejoin a short translated instruction that wraps through its bottom rule.

    Require a numbered source row ending above that line and a clear
    destination on the same baseline. Move original glyphs, never rewrite text.
    """
    rules = [
        d["rect"]
        for d in paths
        if d["rect"].x0 >= 0 and d["rect"].width > 40 and d["rect"].height <= 1.5
    ]
    if not rules or not re.search(r"[\u3400-\u9fff]\n[\u3400-\u9fff]{1,3}\n", page.get_text()):
        return
    words = source.get_text("words")
    spans = list(_spans(page, ink=True))
    for head, tail in pairwise(spans):
        size = head["size"]
        x, y = head["origin"]
        u, v = tail["origin"]
        if (
            x < 0
            or abs(x - u) > 0.2 * size
            or not size < v - y < 2 * size
            or size != tail["size"]
            or head["font"] != tail["font"]
            or head["color"] != tail["color"]
            or not re.fullmatch(r"[\u3400-\u9fff]{2,}", head["text"])
            or not re.fullmatch(r"[\u3400-\u9fff]{1,3}", tail["text"])
        ):
            continue
        spill = pdf.Rect(tail["bbox"])
        left = head["bbox"][2] - u
        down = y - v
        target = spill + (left, down, left, down)
        if not any(
            rule.x0 <= spill.x0 and target.x1 < rule.x1 and spill.y0 < rule.y0 < spill.y1
            for rule in rules
        ):
            continue
        if not any(
            re.fullmatch(r"\d+[:.]", label) and 0 < x - right < size * 2 and top < y < end
            for _, top, right, end, label, *_ in words
        ):
            continue
        if any(s is not head and target.intersects(s["bbox"]) for s in spans):
            continue
        pixels = page.get_pixmap(matrix=pdf.Matrix(2, 2), clip=target, annots=False)
        if pixels.width and pixels.height and min(pixels.samples) > 244:
            yield spill + (-0.05, -0.05, 0.05, 0.05), left, down


def _parameter_strokes(page, paths, names):
    """Only a newly printed literal can supersede the matching vector."""
    if not names:
        return
    words = Counter(re.findall(r"\b\w+\b", page.get_text()))
    expected = Counter(name for name, _ in names)
    for name, marks in names:
        if words[name] != expected[name]:
            continue
        for x, r, y in marks:
            hits = [
                p["rect"]
                for p in paths
                if _plain_stroke(p, 0)
                and max(abs(p["rect"].x0 - x), abs(p["rect"].x1 - r), abs(p["rect"].y0 - y)) < 0.42
            ]
            if len(hits) == 1:
                yield hits[0]


def _adjust(document, original, context):
    uses = None
    changes = 0
    for page in document:
        source = original[page.number]
        if not _aligned_pages(page, source):
            continue
        if expected := context.oblique.get(page.number + 1):
            changes += restore_labels(source, page, expected)
        paths = page.get_drawings()
        detached = _detached(source, page, paths)
        detached.extend(_underlines(source, page, paths))
        detached.extend(_parameter_strokes(page, paths, context.parameters.get(page.number + 1)))
        outlines, spacing = callout_repairs(source, page, paths)
        detached.extend(outlines)
        moves = []
        for line, hits in table_contacts(page, 0, paths):
            if line["rect"] in detached:
                continue
            y = _table_clearance(source, page, line, hits, paths)
            if y is not None:
                moves.append((line["rect"], y, line["width"]))
        for drawing, crossed, spans, _ in crossed_rules(page, paths):
            # A detached underline is removed, never moved as a separator.
            if drawing["rect"] in detached:
                continue
            y = _position(source, page, drawing, crossed, spans, paths)
            if y is not None:
                moves.append((drawing["rect"], y, drawing["width"]))
        accents = context.accents.get(page.number + 1)
        title = _framed_title(source, page, paths, detached)
        shifts = joined_citations(source, page, paths)
        shifts.extend(spacing)
        shifts.extend(_wrapped_labels(source, page, paths))
        if not moves:
            shifts.extend(_center_headings(source, page, paths))
            shifts.extend(_paired_baselines(source, page, paths))
        if title and not moves:
            shifts.extend(title)
        if not moves and not shifts and not detached:
            shifts.extend(_crowded_lines(source, page, paths))
        # A split word in body text must not suppress a table repair on
        # the same page. Exclude both endpoints of side-by-side repairs.
        shifts.extend(prose_spacing(source, page, shifts))
        painted = [p for p in paths if p["type"] in {"s", "f"}]
        cells = list(overrunning_cells(page, 0, painted)) if not (moves or detached) else []
        if not moves and not detached and not accents and not shifts and not cells:
            continue
        masks = [
            pdf.Rect(r.x0 - 1, pos - 1, r.x1 + 1, pos + 1) for r, y, _ in moves for pos in (r.y0, y)
        ]
        masks.extend(r + (-1, -1, 1, 1) for r in detached)
        if uses is None:
            # Never edit a path painted by another page from the same stream.
            uses = Counter(
                xr
                for pg in document
                for xr in [*pg.get_contents(), *(r[0] for r in pg.get_xobjects())]
            )
        if shifts:
            changes += move_glyph_runs(page, shifts, uses)
        if accents:
            changes += restore_accents(source, page, accents, uses)
        if cells:
            changes += fit_cells(source, page, painted, cells, uses)
        if not moves and not detached:
            continue
        before = _proof(page, masks)
        if not unpaint(page, paths, detached + [mv[0] for mv in moves], uses):
            continue
        for r, y, width in moves:
            page.draw_line((r.x0, y), (r.x1, y), width=width)
        if _proof(page, masks) != before or any(crossed_rules(page)):
            return 0
        if detached and any(path["rect"] in detached for path in page.get_drawings()):
            return 0
        changes += len(moves) + len(detached)
    return changes + _orient_fonts(document, original)


def repair_reflow(source_path: Path, path: Path, context: SourcePages | None = None) -> int:
    """Apply source-confirmed edits in the translation's own frame before assembly."""
    with pdf.open(source_path) as original, pdf.open(path) as doc:
        if doc.page_count != original.page_count:
            return 0
        count = _adjust(doc, original, context or SourcePages())
        if not count:
            return 0
        temporary = path.with_name(f".{path.name}.rules.partial.pdf")
        doc.save(temporary, garbage=0, deflate=True)
    os.replace(temporary, path)
    return count
