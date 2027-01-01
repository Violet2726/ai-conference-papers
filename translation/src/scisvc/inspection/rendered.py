"""Check searchability, horizontal rule collisions and embedded CJK fonts on paper pages."""

import re
import unicodedata
from collections import Counter

import pymupdf as pdf

from scisvc.inspection.fidelity import han_sequence

_HAN_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]{3,}")


def _page_text_searchable(page, page_text: str, *, clip=None) -> bool:
    """Verify text search inside the requested output region.

    Sampling only the first few Han trigrams rejected valid pages whose
    first Han characters were figure labels separated by spaces or line
    breaks. Candidates are real contiguous Han runs from the extracted
    text, sampled evenly across the page; coverage itself is checked
    separately against the translation tracking record.
    """
    # Probe the extracted text as-is and NFKC-normalized: a
    # compatibility ideograph in the text layer normalizes to a
    # different codepoint than the one search can find.
    runs = _HAN_RUN.findall(page_text) + _HAN_RUN.findall(unicodedata.normalize("NFKC", page_text))
    if runs:
        if len(runs) <= 24:
            candidates = runs
        else:
            step = len(runs) / 24
            candidates = [runs[int(index * step)] for index in range(24)]
        # Extraction joins Han glyphs that layout keeps apart
        # (justified spacing, line breaks, figure labels), so a
        # trigram can be unsearchable on a page whose text layer
        # is fine -- a real 25-page paper failed whole-task
        # validation this way. Shorter probes still prove the
        # layer: a broken ToUnicode map finds no Han at all.
        return any(
            page.search_for(run[:length], clip=clip) for length in (3, 2, 1) for run in candidates
        )
    han = han_sequence(page_text)
    if len(han) < 3:
        return any(page.search_for(char, clip=clip) for char in han)
    if len(han) > 34:
        positions = sorted({round(index * (len(han) - 3) / 31) for index in range(32)})
    else:
        positions = list(range(len(han) - 2))
    return any(page.search_for(han[position : position + 3], clip=clip) for position in positions)


def _strike(page, path, dx):
    """Identify an editorial stroke by the actual letters it deletes."""
    rule = path["rect"]
    if path["type"] != "s" or rule.height > 0.01 or not 0 < path["width"] <= 1:
        return None
    layer = page.get_text(
        "rawdict",
        flags=pdf.TEXTFLAGS_TEXT | pdf.TEXT_COLLECT_STYLES,
        clip=rule + (-24, -24, 24, 24),
    )
    ink = []
    for block in layer["blocks"]:
        for line in block["lines"]:
            for span in line["spans"]:
                for ch in span["chars"]:
                    x, y, r, b = ch["bbox"]
                    if ch["c"].isspace() or not (
                        rule.x0 < (x + r) / 2 < rule.x1 and y < rule.y0 < b
                    ):
                        continue
                    if not span["char_flags"] & 1:
                        return None
                    a, t = ch["origin"]
                    ink.append((ch["c"], round(a - dx, 2), round(t, 2)))
    if ink:
        geometry = tuple(round(v, 2) for v in (rule.x0 - dx, rule.x1 - dx, rule.y0, path["width"]))
        return geometry, tuple(ink)
    return None


def example_strikes(page, panel):
    from scisvc.translation.rules import crossed_rules

    for path, *_ in crossed_rules(page):
        r = path["rect"]
        if panel[0] <= r.x0 < r.x1 <= panel[2] and panel[1] < r.y0 < panel[3]:
            if key := _strike(page, path, 0):
                yield key


def rule_collision_pages(document, *, bilingual=False, strikes=None) -> list[int]:
    """Use the same glyph overlap test as the layout pass on the final file."""
    from scisvc.translation.graphics import overrunning_cells
    from scisvc.translation.rules import crossed_rules, ruled_headings, table_contacts

    issues = []
    for page in document:
        dx = page.rect.width / 2 if bilingual else 0
        paths = page.get_drawings()
        # Compare a multiset. Missing, moved, duplicated and newly
        # introduced crossings all need review. Only a source example
        # with the very same words and geometry can justify a strike.
        expected = (strikes or {}).get(page.number + 1)
        contacts = (p for p, *_ in crossed_rules(page, paths) if p["rect"].x1 > dx)
        changed = (
            Counter(_strike(page, p, dx) for p in contacts) != expected
            if expected
            else any(contacts)
        )
        if (
            changed
            or any(table_contacts(page, dx, paths))
            or any(ruled_headings(page, dx, paths))
            or any(overrunning_cells(page, dx, [p for p in paths if p["type"] in {"s", "f"}]))
        ):
            issues.append(page.number + 1)
    return issues


def _embedded_cjk_fonts(document) -> list[str]:
    names = set()
    inspected: set[int] = set()
    cjk_font = re.compile(r"source.?han|noto.*(?:cjk|sc)|cjk|chinese|simsun|simhei|ming", re.I)
    for page in document:
        for font in page.get_fonts(full=True):
            xref, extension, _kind, basefont = font[:4]
            if xref in inspected or not cjk_font.search(str(basefont)):
                continue
            inspected.add(xref)
            try:
                _name, embedded_extension, _font_type, data = document.extract_font(xref)
            except Exception:
                continue
            if data and embedded_extension.lower() in {"ttf", "otf", "cff"}:
                names.add(str(basefont))
    return sorted(names)
