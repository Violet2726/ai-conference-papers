"""Check searchability, horizontal rule collisions and embedded CJK fonts on paper pages."""

import re
import unicodedata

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


def rule_collision_pages(document) -> list[int]:
    """Pages where a retained horizontal rule strikes through text.

    Rules (algorithm-box borders, table rules) keep their source
    geometry while translated paragraphs reflow inside their boxes;
    a paragraph whose first line carries a tall inline fraction can
    render a full line higher than its box top, and the box border
    then crosses the translated line (DDPM p4: the algorithm box's
    bottom rule at y=175.8 through a body line whose source top was
    y=187.2). No text or coverage check sees this -- every glyph is
    present and searchable -- so it is reported for review, never a
    gate: the translation is usable, one line is struck through.

    Precision over recall, calibrated on five real papers' outputs
    (DDPM, Adam, ResNet, DPO, SAC): a rule counts only when it is
    long (>= 80pt, so fraction bars never qualify), passes through
    the upper body of at least three spans totalling >= 60pt of
    width on the same rule, and sits at least 0.3 font sizes below
    each span's top and 0.35 sizes above its baseline. Table rules
    resting just under cell text, title rules just above a heading,
    and single tight table cells all stay below those margins; the
    one true collision in the sample crossed five spans over
    ~340pt. A short struck line can be missed; that is the price of
    not flagging every ruled table.
    """
    pages: list[int] = []
    for page_number, page in enumerate(document, start=1):
        rules = [
            drawing["rect"]
            for drawing in page.get_drawings()
            if drawing["rect"].width >= 80.0 and drawing["rect"].height <= 1.5
        ]
        if not rules:
            continue
        crossed: dict[int, list[float]] = {}
        for block in page.get_text("dict")["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    if not span["text"].strip():
                        continue
                    x0, y0, x1, _y1 = (float(value) for value in span["bbox"])
                    baseline = float(span["origin"][1])
                    size = float(span["size"])
                    for index, rule in enumerate(rules):
                        overlap = min(x1, rule.x1) - max(x0, rule.x0)
                        if overlap < 0.6 * (x1 - x0):
                            continue
                        if y0 + 0.3 * size < rule.y0 < baseline - 0.35 * size:
                            crossed.setdefault(index, []).append(x1 - x0)
        if any(len(widths) >= 3 and sum(widths) >= 60.0 for widths in crossed.values()):
            pages.append(page_number)
    return pages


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
