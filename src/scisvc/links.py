"""Reconstruct original document outlines and supported link targets on rendered pages."""

import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import pymupdf

from scisvc.translation.anchors import PageSearch, _rect_overlap_fraction, assign, same_link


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


def _restore_source_toc(source, translated, *, first_source_page: int) -> int:
    """Write the source outline into an output that has none.

    The engine migrates the table of contents only to the bilingual
    PDF, so the monolingual PDF loses it entirely (and a merged
    recovery output loses it for either kind). Entries are page-mapped
    like internal links; destinations become plain page jumps because
    the source named destinations do not exist in the output. An
    output that already carries an outline is left untouched.
    """

    if translated.get_toc():
        return 0
    entries = []
    previous_level = 0
    for level, title, page, *rest in source.get_toc(simple=False):
        destination = rest[0] if rest and isinstance(rest[0], dict) else {}
        destination_page = destination.get("page")
        if not isinstance(destination_page, int) or destination_page < 0:
            destination_page = page - 1
        target_page = destination_page - first_source_page
        if target_page < 0 or target_page >= translated.page_count:
            continue
        level = max(1, min(int(level), previous_level + 1))
        previous_level = level
        point = destination.get("to")
        entries.append(
            [
                level,
                title,
                target_page + 1,
                {
                    "kind": pymupdf.LINK_GOTO,
                    "page": target_page,
                    "to": pymupdf.Point(point) if point is not None else pymupdf.Point(0, 0),
                },
            ]
        )
    if not entries:
        return 0
    translated.set_toc(entries)
    return len(entries)


def _destination(link: dict, offset: int, count: int, metrics: dict) -> dict | None:
    """Restore public URLs and page jumps confined to the selected source range."""
    metrics["source_links"] += 1
    kind = link.get("kind")
    if kind in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED):
        page = link.get("page")
        point = link.get("to")
        if (
            type(page) is int
            and offset <= page < offset + count
            and point is not None
            and link.get("from") is not None
        ):
            return {"kind": pymupdf.LINK_GOTO, "page": page - offset, "to": pymupdf.Point(point)}
        metrics["internal_links_not_restored"] += 1
    elif kind == pymupdf.LINK_URI and web_link(link.get("uri")) and link.get("from") is not None:
        return {"kind": kind, "uri": link["uri"]}
    elif kind == pymupdf.LINK_GOTOR:
        metrics["internal_links_not_restored"] += 1
    metrics["skipped_links"] += 1
    return None


def _put(page, target: dict, rect, existing: list[dict], metrics: dict, *, mirror=False) -> bool:
    overlapping = [
        link
        for link in existing
        if link.get("from") is not None
        and _rect_overlap_fraction(tuple(rect), tuple(link["from"])) >= 0.5
    ]
    if overlapping and not any(same_link(link, target) for link in overlapping):
        if "uri" not in target:
            metrics["internal_links_not_restored"] += 1
        metrics["conflicting_links"] += 1
        metrics["skipped_links"] += 1
        return False
    if not overlapping:
        new = {**target, "from": rect}
        page.insert_link(new)
        existing.append(new)
    if mirror:
        metrics["translated_url_links" if "uri" in target else "translated_internal_links"] += 1
    else:
        metrics["restored_links" if "uri" in target else "internal_links_restored"] += 1
    return not overlapping


def _restore_page(source, output, offset: int, count: int, bilingual: bool, metrics: dict) -> bool:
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
    for link in links:
        destination = _destination(link, offset, count, metrics)
        if destination is None:
            continue
        rect = pymupdf.Rect(link["from"])
        visible, colors, context = printed.source_anchor(rect)
        literal = "uri" in destination and (
            re.sub(r"^[0-9]{1,3}(?=https?://)", "", visible) == destination["uri"]
        )
        if intact:
            # The source half retains its coordinates, including image
            # anchors that have no searchable text in either language.
            changed |= _put(output, destination, rect, existing, metrics)
            # Never mirror a URL hidden behind a label. Internal jumps
            # and printed addresses must earn their own translated anchor.
            if not literal and "uri" in destination:
                continue
        if literal:
            entries.append(search.literal_url(destination, rect, translated))
        else:
            entries.append(search.anchor(destination, rect, visible, colors, context))
    assigned = assign(entries, source.rect, translated)
    for i, entry in enumerate(entries):
        if i not in assigned:
            if intact:
                # Its source anchor is already handled above.
                continue
            metrics[
                "unmatched_links" if "uri" in entry.target else "internal_links_not_restored"
            ] += 1
            continue
        changed |= _put(
            output, entry.target, pymupdf.Rect(assigned[i]), existing, metrics, mirror=intact
        )
    return changed


def restore_source_links(
    source_path: Path, artifacts: dict[str, Path], *, first_source_page: int
) -> dict[str, dict[str, int]]:
    """Copy intact source geometry or reassign reflowed link anchors by page."""
    result = {}
    with pymupdf.open(source_path) as source:
        for kind, path in artifacts.items():
            metrics = dict(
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
                changed = False
                for index, page in enumerate(output):
                    original = index + first_source_page
                    if 0 <= original < source.page_count:
                        changed |= _restore_page(
                            source[original],
                            page,
                            first_source_page,
                            output.page_count,
                            kind == "bilingual",
                            metrics,
                        )
                metrics["toc_entries_restored"] = _restore_source_toc(
                    source, output, first_source_page=first_source_page
                )
                changed |= bool(metrics["toc_entries_restored"])
                if changed:
                    output.save(temporary, garbage=0, deflate=False)
            if changed:
                os.replace(temporary, path)
            result[kind] = metrics
    return result
