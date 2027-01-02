"""Independent checks on the visible halves of credited, checksum-pinned PDF studies."""

from collections import defaultdict
from pathlib import Path

import numpy as np
import pymupdf

from scisvc.links import web_link
from scisvc.printing import display_matrix

DPI = 144
# Annotation coordinates round-trip through decimal PDF arrays and float32.
# A 0.02 pt movement is four hundredths of a pixel at the inspection resolution.
_POSITION_EPSILON = 0.02


def _near(a, b):
    return len(a) == len(b) and all(
        abs(x - y) <= _POSITION_EPSILON for x, y in zip(a, b, strict=True)
    )


def _point(doc, index, entry):
    point = pymupdf.Point(entry.get("to") or (0, 0))
    if entry.get("kind") == pymupdf.LINK_NAMED:
        point *= display_matrix(doc[index])
    return point


def _bookmarks(doc):
    by_page = defaultdict(list)
    for _, title, number, entry in doc.get_toc(simple=False):
        index = entry.get("page", number - 1)
        if type(index) is int and 0 <= index < len(doc):
            by_page[index].append((title, _point(doc, index, entry)))
    return by_page


def _links(page, start, count, *, right=None):
    """Group click rectangles by destination, normalizing each half independently."""
    links = defaultdict(list)
    excluded = outside = 0
    for entry in page.get_links():
        rect = pymupdf.Rect(entry["from"])
        if right is not None:
            seam = page.rect.width / 2
            if (rect.x0 + rect.x1 >= 2 * seam) != right:
                continue
            if rect.x0 < seam < rect.x1:
                excluded += 1
                continue
            if right:
                rect += (-seam, 0, -seam, 0)
        kind, dest = entry.get("kind"), entry.get("page")
        if kind == pymupdf.LINK_URI and web_link(entry.get("uri")):
            links[entry["uri"]].append(tuple(rect))
        elif (
            kind in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED)
            and type(dest) is int
            and start <= dest < start + count
            and entry.get("to") is not None
        ):
            point = _point(page.parent, dest, entry)
            if right:
                # A citation may target a page of a different width.
                point.x -= page.parent[dest].rect.width / 2
            links[dest - start].append((*rect, *point))
        else:
            excluded += 1
            if (
                kind in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED)
                and type(dest) is int
                and 0 <= dest < len(page.parent)
                and not start <= dest < start + count
            ):
                outside += 1
    return links, excluded, outside


def _navigation(page, spread, start, bookmarks, paired_bookmarks, *, right):
    """Compare actual annotations. Identical pixels cannot attest a working link."""
    count = len(spread.parent)
    expected, excluded, outside = _links(page, start, count)
    actual, invalid, _ = _links(spread, 0, count, right=right)
    # A reflowed label may be clickable only in the standalone edition.
    # A visible address must still work. Never accept a new mirror target.
    text = "".join(page.get_text().split()) if right else ""
    source_urls = (
        {
            link.get("uri")
            for link in spread.get_links()
            if link.get("kind") == pymupdf.LINK_URI and link["from"].x1 <= spread.rect.width / 2
        }
        if right
        else set()
    )
    matched = missing = label_only = 0
    for target, boxes in expected.items():
        # A changed URL behind a label in the standalone PDF cannot
        # silently turn into an intentional omission on the right.
        if right and isinstance(target, str) and target not in source_urls:
            invalid += len(boxes)
            continue
        remaining = actual[target]
        for box in boxes:
            hit = next((i for i, other in enumerate(remaining) if _near(box, other)), None)
            if hit is not None:
                remaining.pop(hit)
                matched += 1
            elif right and isinstance(target, str) and target.removeprefix("https://") not in text:
                label_only += 1
            else:
                missing += 1
    # A spread has one outline, pointing into the source half.
    entries = bookmarks[page.number]
    paired = paired_bookmarks[spread.number]
    outline = len(entries) == len(paired) and all(
        a == b and _near(p, q) for (a, p), (b, q) in zip(entries, paired, strict=True)
    )
    return {
        "matched": matched,
        "missing": missing,
        "unexpected": invalid + sum(map(len, actual.values())) + (excluded if right else 0),
        "excluded_source": 0 if right else excluded,
        "outside_selection": outside,
        "unmirrored_labels": label_only,
        "bookmarks": len(entries),
        "bookmarks_equal": outline,
    }, _targets(expected, page.rect.height)


def _targets(links, height):
    # Reflow can split or join the lines of a linked citation. Compare distinct
    # destinations per page, independently of how many rectangles reach them.
    targets = defaultdict(list)
    for key, boxes in links.items():
        for box in boxes:
            targets[key, box[4:]].append(box[1] / height)
    return targets


def _matching(target, page):
    if target in page:
        return [target]
    key, point = target
    if isinstance(key, str):
        return []
    # Only a PDF landing point may need a float32 tolerance.
    return [other for other in page if key == other[0] and _near(point, other[1])]


def _destinations(published, translated):
    """Match each translated destination to publisher evidence."""
    stats = [dict(source=len(page), moved=0, missing=0) for page in published]
    pending = []
    for i, page in enumerate(published):
        for target in page:
            hits = _matching(target, translated[i])
            if len(hits) == 1:
                del translated[i][hits[0]]
            else:
                pending.append((i, target))

    # Only a citation carried across a page break can move. A same-page
    # reference always has priority. Never let one target cover two pages.
    for i, target in pending:
        matches = []
        if isinstance(target[0], int):
            for j in (i - 1, i + 1):
                if not 0 <= j < len(translated):
                    continue
                for hit in _matching(target, translated[j]):
                    positions = translated[j][hit]
                    if (j < i and min(positions) >= 0.75) or (j > i and max(positions) <= 0.25):
                        matches.append((j, hit))
        if len(matches) == 1:
            j, hit = matches[0]
            del translated[j][hit]
            stats[i]["moved"] += 1
        else:
            stats[i]["missing"] += 1
    for row, remaining in zip(stats, translated, strict=True):
        row["unexpected"] = len(remaining)
    return stats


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


def editions_match(checks: list[dict], requested: range, quality: dict | None = None) -> bool:
    """Reject damaged editions, changed destinations and unreported link loss."""
    if not requested or [page["source_page"] for page in checks] != list(requested):
        return False
    disclosed = set()
    if quality and quality.get("level") == "review":
        for reason in quality.get("reasons", []):
            if reason.get("code") != "pdf_links_not_fully_preserved":
                continue
            source = reason.get("source_pages") or []
            output = reason.get("output_pages") or []
            if len(source) == len(output):
                disclosed.update(zip(source, output, strict=True))
    for number, page in enumerate(checks, 1):
        targets = page["destinations"]
        if targets["unexpected"] or (
            targets["missing"] and (page["source_page"], number) not in disclosed
        ):
            return False

    # Allow subpixel rounding only. No pixel may shift by more than
    # 1/16 of the channel range, and the entire difference must amount
    # to less than a single full-contrast pixel on the half-page.
    return all(
        not side["blank"]
        and side["text_equal"]
        and side["word_boundaries_equal"]
        and side["navigation"]["bookmarks_equal"]
        and not side["navigation"]["unexpected"]
        and not side["navigation"]["missing"]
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
        published_targets, translated_targets = [], []
        original_toc, mono_toc, paired_toc = map(_bookmarks, (source, translation, spreads))
        for index, page in enumerate(spreads):
            left, right = page.rect, page.rect
            left.x1 = right.x0 = page.rect.width / 2
            published, translated = source[first + index - 1], translation[index]
            before = _compare(published, page, left)
            after = _compare(translated, page, right)
            before["navigation"], source_links = _navigation(
                published, page, first - 1, original_toc, paired_toc, right=False
            )
            after["navigation"], translated_links = _navigation(
                translated, page, 0, mono_toc, paired_toc, right=True
            )
            published_targets.append(source_links)
            translated_targets.append(translated_links)
            result.append({"source_page": first + index, "original": before, "translation": after})
        for row, audit in zip(
            result, _destinations(published_targets, translated_targets), strict=True
        ):
            row["destinations"] = audit
        return result
