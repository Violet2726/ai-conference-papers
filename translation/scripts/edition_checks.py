"""Independent checks on the visible halves of credited, checksum-pinned PDF studies."""

from pathlib import Path

import pymupdf


def _render(page, area):
    # Translate before rasterizing. Otherwise a fractional paper width shifts
    # every glyph on the right half relative to the standalone edition.
    return page.get_pixmap(
        matrix=pymupdf.Matrix(1, 1).pretranslate(-area.x0, -area.y0),
        colorspace=pymupdf.csGRAY,
        clip=area,
        alpha=False,
        annots=False,
    )


def _compare(standalone, spread, area) -> dict:
    source = standalone.get_text().split()
    printed = spread.get_text(clip=area).split()
    left = _render(standalone, standalone.rect)
    right = _render(spread, area)
    if (left.width, left.height) != (right.width, right.height):
        raise ValueError("Page dimensions changed in bilingual output")
    a, b = left.samples, right.samples
    changed = maximum = 0
    if a != b:
        for x, y in zip(a, b, strict=True):
            if x != y:
                changed += 1
                maximum = max(maximum, abs(x - y))
    # Retain even tiny anti-aliasing differences for inspection. An exact
    # match here says nothing about the meaning of the translated prose.
    return {
        "text_equal": "".join(source) == "".join(printed),
        "word_boundaries_equal": source == printed,
        "pixels": len(a),
        "different_pixels": changed,
        "max_gray_delta": maximum,
        "blank": right.is_unicolor,
    }


def compare_editions(original: Path, mono: Path, bilingual: Path, first: int) -> list[dict]:
    with (
        pymupdf.open(original) as source,
        pymupdf.open(mono) as translation,
        pymupdf.open(bilingual) as spreads,
    ):
        if not 1 <= first <= source.page_count or not (
            0 < translation.page_count == spreads.page_count <= source.page_count - first + 1
        ):
            raise ValueError("Inconsistent edition lengths or source range")
        result = []
        for index, page in enumerate(spreads):
            left, right = page.rect, page.rect
            left.x1 = right.x0 = page.rect.width / 2
            result.append(
                {
                    "source_page": first + index,
                    "original": _compare(source[first + index - 1], page, left),
                    "translation": _compare(translation[index], page, right),
                }
            )
        return result
