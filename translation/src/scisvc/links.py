"""Reconstruct original document outlines and supported link targets on rendered pages."""

import os
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import pymupdf

from scisvc.printing import display_matrix, output_profile
from scisvc.translation.anchors import (
    Anchor,
    PageSearch,
    _rect_overlap_fraction,
    assign,
    same_link,
    wrapped_citation,
)


def web_link(uri: str | None) -> bool:
    if (
        not isinstance(uri, str)
        or not uri
        or len(uri) > 4096
        or not uri.isprintable()
        or any(c.isspace() for c in uri)
        or "\\" in uri
    ):
        return False
    try:
        parsed = urlsplit(uri)
        return (
            parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def _page_point(source, page: int, destination: dict) -> pymupdf.Point:
    """Normalize named PDF coordinates before writing a direct page jump."""
    if destination.get("to") is None:
        return pymupdf.Point(0, 0)
    point = pymupdf.Point(destination["to"])
    if destination.get("kind") == pymupdf.LINK_NAMED:
        return point * display_matrix(source[page])
    return point


def insert_display_link(page, link: dict) -> None:
    """get_links reads display coordinates. insert_link writes unrotated ones."""
    item = link.copy()
    if page.rotation:
        item["from"] = (
            pymupdf.Rect(link["from"]) * ~display_matrix(page) * page.transformation_matrix
        )
    if item["kind"] == pymupdf.LINK_GOTO:
        dest = page.parent[item["page"]]
        if dest.rotation:
            item["to"] = item["to"] * ~display_matrix(dest) * dest.transformation_matrix
    page.insert_link(item)


def _outline_point(page, point: pymupdf.Point) -> pymupdf.Point:
    # set_toc flips y at the crop height, then applies the rotation matrix.
    # Invert that convention after mapping the desired point back to PDF space.
    native = point * ~display_matrix(page) * ~page.rotation_matrix
    return pymupdf.Point(native.x, page.cropbox.height - native.y)


def _restore_source_toc(source, translated, *, first_source_page: int) -> int:
    """Restore the source outline, including locations lost during page assembly."""
    entries = []
    previous_level = 0
    for level, title, page, *rest in source.get_toc(simple=False):
        destination = rest[0] if rest and isinstance(rest[0], dict) else {}
        destination_page = destination.get("page")
        if not isinstance(destination_page, int) or destination_page < 0:
            destination_page = page - 1
        target_page = destination_page - first_source_page
        if destination_page >= source.page_count or not 0 <= target_page < translated.page_count:
            continue
        level = max(1, min(int(level), previous_level + 1))
        previous_level = level
        point = _page_point(source, destination_page, destination)
        entries.append(
            [
                level,
                title,
                target_page + 1,
                {
                    "kind": pymupdf.LINK_GOTO,
                    "page": target_page,
                    "to": _outline_point(translated[target_page], point),
                },
            ]
        )
    if not entries:
        return 0
    # The engine copies the source outline but replaces its destinations
    # with page tops. Preserve independent outlines.
    existing = translated.get_toc()
    if existing and existing != [row[:3] for row in entries]:
        return 0
    translated.set_toc(entries)
    return len(entries)


def _destination(source, link: dict, offset: int, count: int, metrics: dict) -> dict | None:
    """Restore public URLs and page jumps confined to the selected source range."""
    metrics["source_links"] += 1
    kind = link.get("kind")
    if kind in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED):
        page = link.get("page")
        point = link.get("to")
        if (
            type(page) is int
            and offset <= page < min(offset + count, source.page_count)
            and point is not None
            and link.get("from") is not None
        ):
            return {
                "kind": pymupdf.LINK_GOTO,
                "page": page - offset,
                "to": _page_point(source, page, link),
            }
        metrics["internal_links_not_restored"] += 1
    elif kind == pymupdf.LINK_URI and web_link(link.get("uri")) and link.get("from") is not None:
        return {"kind": kind, "uri": link["uri"]}
    elif kind == pymupdf.LINK_GOTOR:
        metrics["internal_links_not_restored"] += 1
    metrics["skipped_links"] += 1
    return None


def _put(
    page, target: dict, boxes: tuple, existing: list[dict], metrics: dict, *, mirror=False
) -> bool:
    # Validate the entire address before writing the first clickable line.
    pending = []
    for box in boxes:
        overlaps = [
            link
            for link in existing
            if link.get("from") is not None and _rect_overlap_fraction(box, link["from"]) >= 0.5
        ]
        if any(not same_link(link, target) for link in overlaps):
            if "uri" not in target:
                metrics["internal_links_not_restored"] += 1
            metrics["conflicting_links"] += 1
            metrics["skipped_links"] += 1
            return False
        if not overlaps:
            pending.append({**target, "from": pymupdf.Rect(box)})
    for link in pending:
        insert_display_link(page, link)
        existing.append(link)
    if mirror:
        metrics["translated_url_links" if "uri" in target else "translated_internal_links"] += len(
            boxes
        )
    else:
        metrics["restored_links" if "uri" in target else "internal_links_restored"] += len(boxes)
    return bool(pending)


def _wrapped_links(printed: PageSearch, anchors: list[tuple]) -> dict[int, int]:
    """Group annotated line fragments only when all point to the printed URL."""
    by_uri: dict[str, list[int]] = {}
    for i, (_, target) in enumerate(anchors):
        if "uri" in target:
            by_uri.setdefault(target["uri"], []).append(i)
    groups = {}
    for uri, indices in by_uri.items():
        if len(indices) < 2:
            continue
        for boxes in printed.url_boxes(uri):
            if len(boxes) < 2:
                continue
            parts = [
                [i for i in indices if _rect_overlap_fraction(box, anchors[i][0]) >= 0.8]
                for box in boxes
            ]
            if not all(len(part) == 1 for part in parts):
                continue
            selected = [part[0] for part in parts]
            if len(set(selected)) == len(selected):
                groups.update((i, selected[0]) for i in selected)
    return groups


def _wrapped_author(first, second, printed, search):
    """Two adjacent PDF annotations can name one citation split over a line."""
    rect, target = first
    other, dest = second
    if (
        "uri" in dest
        or not same_link(dest, target)
        or rect.x0 <= other.x0
        or not 0 < other.y0 - rect.y0 <= 2 * max(rect.height, other.height)
    ):
        return None
    left, ink, a = printed.source_anchor(rect)
    right, more, b = printed.source_anchor(other)
    if not (left and right and a[1].strip().startswith(right) and b[0].rstrip().endswith(left)):
        return None
    if ink != more or not (name := wrapped_citation(left, right, b[1])):
        return None
    # Even an unmatched citation is one unit. Matching the fragments
    # separately can make a different work with the same year clickable.
    return search.anchor(target, rect, name, ink, (a[0], b[1], ""))


def _one_position(matches):
    # A terminal full stop can be inside or outside an author annotation.
    # Permit both spellings at the very same origin, never two occurrences.
    if not matches or len({boxes[0][:2] for boxes in matches}) != 1:
        return None
    return max(matches, key=lambda boxes: sum(b[2] - b[0] for b in boxes))


def _across_break(entry, printed, output, offset, bilingual, adjacent):
    """Translation may move a citation across the page break inside a sentence."""
    if entry.reference is None:
        return None
    args = (entry.target, entry.source, *entry.reference)
    if not _one_position(printed.anchor(*args).matches):
        return None
    found = []
    for delta in (-1, 1):
        n = output.number + delta
        if n < 0 or n >= len(output.parent):
            continue
        if n not in adjacent:
            src = printed.page.parent[n + offset]
            dst = output.parent[n]
            clip = dst.rect
            if bilingual:
                if abs(clip.width / 2 - src.rect.width) >= 0.5:
                    continue
                clip.x0 = clip.width / 2
            adjacent[n] = PageSearch(src, src.rect), PageSearch(dst, clip), dst.get_links()
        original, translated, existing = adjacent[n]
        # The neighbour must have acquired this reference. It may not
        # already cite the same source, even at an unlinked position.
        match = translated.anchor(*args)
        if not match.matches or original.anchor(*args).matches:
            continue
        boxes = _one_position(match.matches)
        if match.weak or not boxes:
            return None
        y = boxes[0][1] / max(translated.page.rect.height, 1)
        if (delta < 0 and y >= 0.75) or (delta > 0 and y <= 0.25):
            found.append((translated.page, boxes, existing))
    return found[0] if len(found) == 1 else None


def _restore_page(
    source, output, offset: int, count: int, bilingual: bool, metrics: dict, labels: dict
) -> bool:
    links = source.get_links()
    if not links:
        return False
    intact = (
        bilingual
        and abs(output.rect.width / 2 - source.rect.width) < 0.5
        and abs(output.rect.height - source.rect.height) < 0.5
    )
    changed = False
    entries = []
    translated = output.rect
    if intact:
        translated.x0 = translated.width / 2
    search = PageSearch(output, translated)
    printed = PageSearch(source, source.rect)
    existing = output.get_links()

    anchors = [
        (pymupdf.Rect(link["from"]), dest)
        for link in links
        if (dest := _destination(source.parent, link, offset, count, metrics)) is not None
    ]
    wrapped = _wrapped_links(printed, anchors)
    continuation = None
    for i, (rect, destination) in enumerate(anchors):
        if intact:
            # The source half retains its coordinates, including image anchors.
            changed |= _put(output, destination, (tuple(rect),), existing, metrics)
        if i == continuation:
            continue
        if (
            "uri" not in destination
            and i + 1 < len(anchors)
            and (author := _wrapped_author(anchors[i], anchors[i + 1], printed, search))
        ):
            entries.append(author)
            continuation = i + 1
            continue
        if wrapped.get(i, i) != i:
            continue
        if i in wrapped:
            entries.append(search.literal_url(destination, rect))
            continue
        if "uri" not in destination and (
            internal := search.contents_link(destination, rect, printed)
            or search.note(destination, rect, printed)
        ):
            entries.append(internal)
            continue
        visible, colors, context = printed.source_anchor(rect)
        if (
            "uri" not in destination
            and not any(char.isalnum() for char in visible)
            and (jump := search.retained_jump(destination, rect, printed))
        ):
            entries.append(jump)
            continue
        if "uri" in destination:
            if stamp := search.identifier_link(destination, rect, printed):
                entries.append(stamp)
                continue
            if re.sub(r"^[0-9]{1,3}(?=https?://)", "", visible) == destination["uri"]:
                entries.append(search.literal_url(destination, rect))
                continue
            # An author may omit only the HTTPS scheme in a printed address.
            # Both papers must show its complete host and case-sensitive path.
            if destination["uri"].startswith("https://") and visible == destination["uri"][8:]:
                entries.append(search.literal_url(destination, rect, visible))
                continue
            if intact:
                # Never mirror a URL hidden behind a label.
                continue
            if not bilingual and labels and visible and colors:
                # Bind a translated navigation label only within its original
                # annotation, never to another occurrence elsewhere on the page.
                before = printed.label_at(rect, visible)
                if before and (word := labels.get(before[0] + visible)):
                    after = search.label_at(rect, word)
                    boxes = set()
                    if after and before[:2] == after[:2] and abs(before[2].x0 - after[2].x0) < 1:
                        boxes.add((tuple(after[2]),))
                    entries.append(Anchor(destination, rect, boxes, False, len(word)))
                    continue
        entries.append(search.anchor(destination, rect, visible, colors, context))
    assigned = assign(entries, source.rect, translated)
    adjacent = {}
    for i, entry in enumerate(entries):
        where = (
            (output, assigned[i], existing)
            if i in assigned
            else _across_break(entry, printed, output, offset, intact, adjacent)
        )
        if where is None:
            if intact:
                # Its source anchor is already handled above.
                continue
            metrics[
                "unmatched_links" if "uri" in entry.target else "internal_links_not_restored"
            ] += 1
            continue
        target = entry.target
        if intact and target["kind"] == pymupdf.LINK_GOTO:
            # A jump from the translation stays in the translated half,
            # even when the destination page has a different width.
            width = source.parent[target["page"] + offset].rect.width
            if abs(output.parent[target["page"]].rect.width / 2 - width) < 0.5:
                target = {**target, "to": target["to"] + pymupdf.Point(width, 0)}
        page, boxes, overlaps = where
        changed |= _put(page, target, boxes, overlaps, metrics, mirror=intact)
    return changed


def restore_source_links(
    source_path: Path,
    artifacts: dict[str, Path],
    *,
    first_source_page: int,
    labels: dict[str, str] | None = None,
) -> dict[str, dict[str, int | list[int]]]:
    """Copy intact source geometry or reassign reflowed link anchors by page."""
    result = {}
    with pymupdf.open(source_path) as source:
        profile = output_profile(source)
        for kind, path in artifacts.items():
            incomplete_pages = []
            metrics = Counter(
                source_links=0,
                restored_links=0,
                translated_url_links=0,
                translated_internal_links=0,
                internal_links_restored=0,
                internal_links_not_restored=0,
                unmatched_links=0,
                conflicting_links=0,
                skipped_links=0,
                toc_entries_restored=0,
            )
            temporary = path.with_name(f".{path.name}.links.partial.pdf")
            with pymupdf.open(path) as output:
                changed = profile.install(output) if profile else False
                for index, page in enumerate(output):
                    original = index + first_source_page
                    if 0 <= original < source.page_count:
                        page_metrics: Counter[str] = Counter()
                        changed |= _restore_page(
                            source[original],
                            page,
                            first_source_page,
                            output.page_count,
                            kind == "bilingual",
                            page_metrics,
                            labels or {},
                        )
                        metrics.update(page_metrics)
                        if (
                            page_metrics["unmatched_links"]
                            or page_metrics["skipped_links"]
                            or page_metrics["internal_links_not_restored"]
                        ):
                            incomplete_pages.append(index + 1)
                metrics["toc_entries_restored"] = _restore_source_toc(
                    source, output, first_source_page=first_source_page
                )
                changed |= bool(metrics["toc_entries_restored"])
                if changed:
                    output.save(temporary, garbage=0, deflate=False)
            if changed:
                os.replace(temporary, path)
            result[kind] = {**metrics, "incomplete_pages": incomplete_pages}
    return result
