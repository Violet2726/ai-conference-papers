"""Keep isolated horizontal separators out of the reflowed text layer."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf as pdf


def _spans(page):
    for block in page.get_text("dict", flags=pdf.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", ()):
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


def crossed_rules(page):
    paths = page.get_drawings()
    spans = None
    for path in paths:
        rule = path["rect"]
        if rule.width < 40 or rule.height > 1.5:
            continue
        if spans is None:
            spans = list(_spans(page))
        if crossed := _crossings(rule, spans):
            yield path, crossed, spans, paths


def _position(source, page, offset, drawing, crossed, spans, paths):
    """Only an isolated source stroke in a prose gap may move to an adjacent gap."""
    rule = drawing["rect"]
    if (
        drawing["type"] != "s"
        or len(drawing["items"]) != 1
        or drawing["items"][0][0] != "l"
        or rule.height > 0.01
        or not 0 < drawing["width"] <= 1
        or drawing.get("color") != (0.0, 0.0, 0.0)
        or drawing.get("stroke_opacity") != 1
        or drawing.get("dashes") != "[] 0"
        or drawing.get("lineCap") != (0, 0, 0)
        or rule.x0 < offset
    ):
        return
    original = rule + (-offset, 0, -offset, 0)
    if not any(
        max(abs(a - b) for a, b in zip(path["rect"], original, strict=True)) < 0.25
        for path in source.get_drawings()
    ):
        return
    source_text = list(_spans(source))
    if any(
        span["bbox"][0] < original.x1
        and span["bbox"][2] > original.x0
        and span["bbox"][1] <= original.y0 <= span["bbox"][3]
        for span in source_text
    ):
        return
    # The source line above the rule must contain prose. This excludes
    # fraction bars, grid cells with bare values, and most diagram strokes.
    if not any(
        s["bbox"][0] < original.x1
        and s["bbox"][2] > original.x0
        and 0 < original.y0 - s["bbox"][3] < s["size"]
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
    y = (top + max(edges)) / 2
    if not 0 < rule.y0 - y <= size:
        return
    strip = pdf.Rect(rule.x0 - 3, y - 3, rule.x1 + 3, rule.y0 + 3)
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


def _proof(page, masks):
    pix = page.get_pixmap(colorspace=pdf.csRGB)
    for box in masks:
        pix.clear_with(255, box.irect)
    # PDF normalization may round text matrices by a fraction of a point.
    # Compare the rendered pixels and the exact, ordered text independently.
    return pix.digest, page.get_text("text", flags=pdf.TEXTFLAGS_TEXT), page.get_links()


def _adjust(document, original, offset):
    changes = 0
    for page in document:
        if page.rotation or page.first_annot:
            continue
        moves = []
        for drawing, crossed, spans, paths in crossed_rules(page):
            source = original[page.number]
            if source.rotation or abs(page.rect.height - source.rect.height) > 0.5:
                continue
            dx = offset * source.rect.width
            if abs(page.rect.width - dx - source.rect.width) > 0.5:
                continue
            y = _position(source, page, dx, drawing, crossed, spans, paths)
            if y is not None:
                moves.append((drawing["rect"], y, drawing["width"]))
        if not moves:
            continue
        masks = [
            pdf.Rect(r.x0 - 1, pos - 1, r.x1 + 1, pos + 1) for r, y, _ in moves for pos in (r.y0, y)
        ]
        before = _proof(page, masks)
        for r, _, _ in moves:
            page.add_redact_annot(r + (-2.5, -2.5, 2.5, 2.5), fill=False, cross_out=False)
        page.apply_redactions(
            images=pdf.PDF_REDACT_IMAGE_NONE,
            graphics=pdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
            text=pdf.PDF_REDACT_TEXT_NONE,
        )
        for r, y, width in moves:
            page.draw_line((r.x0, y), (r.x1, y), width=width)
        if _proof(page, masks) != before or any(crossed_rules(page)):
            return 0
        changes += len(moves)
    return changes


def separate_rules(source_path: Path, artifacts: dict[str, Path]) -> int:
    """Commit only a verified change. The final inspector checks any remaining strikes."""
    total = 0
    with pdf.open(source_path) as original:
        for kind, path in artifacts.items():
            with pdf.open(path) as doc:
                if doc.page_count != original.page_count:
                    continue
                count = _adjust(doc, original, int(kind == "bilingual"))
                if not count:
                    continue
                temporary = path.with_name(f".{path.name}.rules.partial.pdf")
                doc.save(temporary, garbage=0, deflate=True)
            os.replace(temporary, path)
            total += count
    return total
