"""Compare specific, known layout elements in the generated synthetic pages."""

from __future__ import annotations

import pymupdf

from scripts.corpus.specimens import HEADINGS, LAYOUTS, Specimen


def _bars(page, offset):
    rows = []
    for obj in page.get_drawings():
        if not obj.get("fill") or obj["rect"].x0 < offset:
            continue
        x0, y0, x1, y1 = obj["rect"]
        rows.append((x0 - offset, y0, x1 - offset, y1, *obj["fill"]))
    return sorted(rows)


def _same_bars(original, output, offset):
    a = _bars(original, 0)
    b = _bars(output, offset)
    return len(a) == len(b) == 6 and all(
        len(row) == len(other) and all(abs(x - y) <= 0.01 for x, y in zip(row, other, strict=True))
        for row, other in zip(a, b, strict=True)
    )


def _cells(page, offset, layout):
    # Compare the string inside each *cell*, without relying on PDF extraction order.
    usable = layout.width - 2 * layout.margin
    cells = []
    for row in range(4):
        y = layout.height - 110 - row * 16
        for col in range(1, 4):
            x = offset + layout.margin + usable * col * 0.14
            box = pymupdf.Rect(x - 32, y - 12, x + 2, y + 4)
            cells.append(page.get_text(clip=box).strip())
    return cells


def layout_checks(specimen: Specimen, data: bytes, kind: str):
    """Return a list of page-local predicates for the author-defined geometry only."""
    layout = next(item for item in LAYOUTS if item.name == specimen.family)
    features = layout.features
    width, height = layout.width, layout.height
    offset = width if kind == "bilingual" else 0
    target = pymupdf.Rect(offset, 0, offset + width, height)
    title = next(iter(specimen.translations.values()))
    with (
        pymupdf.open(stream=specimen.data, filetype="pdf") as source,
        pymupdf.open(stream=data, filetype="pdf") as result,
    ):
        for i, page in enumerate(result):
            original = source[i]
            checks = {}
            checks["dimensions"] = (
                abs(page.rect.width - offset - width) < 0.1 and abs(page.rect.height - height) < 0.1
            )
            body = "".join(page.get_text(clip=target).split())
            if i == 0:
                checks["title"] = title in body
            checks["heading"] = HEADINGS[i][1] in body
            if "table" in features:
                cells = _cells(original, 0, layout)
                checks["table"] = all(cells) and cells == _cells(page, offset, layout)
            if "math" in features:
                checks["formula"] = f"f(x)=ax+b({i + 1})" in body
            if "chart" in features:
                checks["chart"] = _same_bars(original, page, offset)
            if "lines" in features:
                box = pymupdf.Rect(offset, 0, offset + layout.margin - 12, height)
                numbers = page.get_text(clip=box).split()
                checks["line_numbers"] = numbers == [str(i * 14 + n) for n in range(1, 15)]
            if "note" in features or "links" in features:
                uri = f"https://example.org/studies/{specimen.number}/{i + 1}"
                found = [link["from"] for link in page.get_links() if link.get("uri") == uri]
                if offset:
                    checks["source_links"] = any(
                        box.x1 <= width and uri == page.get_text(clip=box).strip() for box in found
                    )
                checks["translated_links"] = any(
                    box.x0 >= offset and uri == page.get_text(clip=box).strip() for box in found
                )
            yield i + 1, checks
