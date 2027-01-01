"""Independent checks on the visible halves of credited, checksum-pinned PDF studies."""

from pathlib import Path

import numpy as np
import pymupdf

DPI = 144


def _render(page, area):
    # Translate before rasterizing. Otherwise a fractional paper width shifts
    # every glyph on the right half relative to the standalone edition.
    scale = DPI / 72
    return page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale).pretranslate(-area.x0, -area.y0),
        colorspace=pymupdf.csRGB,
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
    a = np.frombuffer(left.samples_mv, dtype=np.uint8)
    b = np.frombuffer(right.samples_mv, dtype=np.uint8)
    changed = maximum = total = 0
    if not np.array_equal(a, b):
        # The strongest channel per pixel catches changed chart colours
        # even if their luminance and the selectable text are identical.
        diff = np.abs(a.astype(np.int16) - b).reshape(-1, 3).max(axis=1)
        changed = int(np.count_nonzero(diff))
        maximum = int(diff.max())
        total = int(diff.sum())
    # Retain even tiny anti-aliasing differences for inspection. An exact
    # match here says nothing about the meaning of the translated prose.
    return {
        "text_equal": "".join(source) == "".join(printed),
        "word_boundaries_equal": source == printed,
        "dpi": DPI,
        "pixels": left.width * left.height,
        "different_pixels": changed,
        "max_channel_delta": maximum,
        "sum_pixel_delta": total,
        # Reuse the RGB samples. Pixmap.is_unicolor calls back into
        # Python for each channel until the first non-margin pixel.
        "blank": bool(np.all(b.reshape(-1, 3) == b[:3])),
    }


def editions_match(checks: list[dict], requested: range) -> bool:
    """Reject partial page sets, text damage or a visible change on either side."""
    if not requested or [page["source_page"] for page in checks] != list(requested):
        return False
    # Allow subpixel rounding only. No pixel may shift by more than
    # 1/16 of the channel range, and the entire difference must amount
    # to less than a single full-contrast pixel on the half-page.
    return all(
        not side["blank"]
        and side["text_equal"]
        and side["word_boundaries_equal"]
        and side["max_channel_delta"] < 16
        and side["sum_pixel_delta"] < 255
        for page in checks
        for side in (page["original"], page["translation"])
    )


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
