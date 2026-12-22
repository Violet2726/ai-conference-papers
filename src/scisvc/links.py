"""Reconstruct original document outlines and supported link targets on rendered pages."""

import os
import re
from pathlib import Path
from urllib.parse import urlsplit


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


def _rect_overlap_fraction(
    rect: tuple[float, float, float, float],
    other: tuple[float, float, float, float],
) -> float:
    """Overlap area of two rects as a fraction of the first rect's area."""
    width = min(rect[2], other[2]) - max(rect[0], other[0])
    height = min(rect[3], other[3]) - max(rect[1], other[1])
    if width <= 0 or height <= 0:
        return 0.0
    area = max(1.0, (rect[2] - rect[0]) * (rect[3] - rect[1]))
    return width * height / area


_FULLWIDTH_ANCHOR_PUNCTUATION = str.maketrans(
    {"(": "（", ")": "）", "[": "［", "]": "］", ",": "，", ";": "；", ":": "：", ".": "。"}
)


_HALFWIDTH_ANCHOR_PUNCTUATION = str.maketrans(
    {"（": "(", "）": ")", "［": "[", "］": "]", "，": ",", "；": ";", "：": ":", "。": "."}
)


def _anchor_search_variants(anchor: str) -> tuple[list[str], list[str]]:
    """Search spellings for a source link anchor in the translated PDF.

    The first tier is the anchor itself plus its full/half-width
    punctuation spellings: translated text mixes both (an equation
    reference may render as ``(5)`` in one paragraph and ``（5）`` in
    the next), so every spelling is searched and the occurrences are
    pooled. The second tier strips edge punctuation, for anchors whose
    source link rect covered only part of the marker (``3.2)``,
    ``2,``); it is searched only when the first tier finds nothing,
    because the stripped token is less specific.
    """
    exact = list(
        dict.fromkeys(
            (
                anchor,
                anchor.translate(_FULLWIDTH_ANCHOR_PUNCTUATION),
                anchor.translate(_HALFWIDTH_ANCHOR_PUNCTUATION),
            )
        )
    )
    stripped = re.sub(r"^[\s.,;:)\]}(\[{]+|[\s.,;:)\]}(\[{]+$", "", anchor)
    reduced = [
        variant
        for variant in dict.fromkeys(
            (
                stripped,
                stripped.translate(_FULLWIDTH_ANCHOR_PUNCTUATION),
                stripped.translate(_HALFWIDTH_ANCHOR_PUNCTUATION),
            )
        )
        if variant and variant not in exact
    ]
    return exact, reduced


def _anchor_is_weak(anchor: str, *, reduced: bool) -> bool:
    """Whether an anchor match does not identify its referent by itself.

    A complete numeric marker (``[38]``, ``(5)``, ``3.2``) or a long
    word identifies the same referent wherever it occurs on the page,
    so reflow distance is not evidence against it. A fragment the
    source rect cut out of a larger marker (``4)`` from ``(Section
    4)``, ``48]``), a punctuation-stripped token, or a short generic
    word (``here``) can equally match an unrelated occurrence, so
    those matches are only trusted near the source position.
    """
    if reduced:
        return True
    pairs = {"(": ")", "[": "]", "{": "}", "（": "）", "［": "］"}
    closers = set(pairs.values())
    stack: list[str] = []
    for char in anchor:
        if char in pairs:
            stack.append(pairs[char])
        elif char in closers:
            if not stack or stack[-1] != char:
                return True
            stack.pop()
    if stack:
        return True
    if len(anchor.strip()) < 3:
        # A bare digit or letter (``4``, ``B.``) occurs all over a page;
        # bracketed forms (``[6]``, ``(5)``) are complete markers.
        return True
    return not any(char.isdigit() for char in anchor) and len(anchor.strip()) < 8


def _restore_source_toc(source, translated, *, first_source_page: int) -> int:
    """Write the source outline into an output that has none.

    The engine migrates the table of contents only to the bilingual
    PDF, so the monolingual PDF loses it entirely (and a merged
    recovery output loses it for either kind). Entries are page-mapped
    like internal links; destinations become plain page jumps because
    the source named destinations do not exist in the output. An
    output that already carries an outline is left untouched.
    """
    import pymupdf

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


def restore_source_links(
    source_path: Path,
    artifacts: dict[str, Path],
    *,
    first_source_page: int,
) -> dict[str, dict[str, int]]:
    """Restore source links and outline on each translated PDF.

    The engine preserves no link annotations, so every link is
    rebuilt here. On the bilingual PDF the preserved source half
    keeps the original geometry and internal links are pasted back at
    their source rect. Everywhere else (the monolingual PDF, whose
    text reflowed) internal and external links alike are located by
    searching the anchor text and assigning occurrences one-to-one
    nearest the source position; weak anchors (see
    ``_anchor_is_weak``) additionally require the match within 30% of
    the page diagonal, so a fragment is not pasted onto an unrelated
    occurrence across the page. Anchors that cannot be located are
    counted, never silently dropped.
    """
    import pymupdf

    result = {}
    # Anchor text depends only on the source page and link rect, not on
    # the artifact kind; extract it once instead of once per output.
    anchor_text_cache: dict[tuple[int, tuple[float, float, float, float]], str] = {}

    def anchor_text(source_index: int, source_page, source_link_rect) -> str:
        cache_key = (source_index, tuple(round(value, 2) for value in source_link_rect))
        cached = anchor_text_cache.get(cache_key)
        if cached is None:
            # get_textbox re-extracts every character on the page in
            # Python per link (seconds on link-dense papers) and pulls
            # in same-line text outside the link rect; clip extraction
            # is native and bounded to the rect.
            cached = re.sub(
                r"\s+",
                " ",
                source_page.get_text("text", clip=source_link_rect),
            ).strip()
            anchor_text_cache[cache_key] = cached
        return cached

    with pymupdf.open(source_path) as source:
        for kind, artifact_path in artifacts.items():
            metrics = {
                "source_links": 0,
                "restored_links": 0,
                "internal_links_restored": 0,
                "internal_links_not_restored": 0,
                "unmatched_links": 0,
                "conflicting_links": 0,
                "skipped_links": 0,
                "toc_entries_restored": 0,
            }
            temporary = artifact_path.with_name(f".{artifact_path.name}.links.partial.pdf")
            changed = False
            with pymupdf.open(artifact_path) as translated:
                for source_index, source_page in enumerate(source):
                    target_index = source_index - first_source_page
                    if target_index < 0 or target_index >= translated.page_count:
                        continue
                    target_page = translated[target_index]
                    target_rect = target_page.rect
                    source_rect = source_page.rect
                    scale_x = target_rect.width / max(1.0, source_rect.width)
                    scale_y = target_rect.height / max(1.0, source_rect.height)
                    weak_anchor_limit = 0.3 * (target_rect.width**2 + target_rect.height**2) ** 0.5
                    search_cache: dict[str, list] = {}
                    # search_for rebuilds the page text layer on every
                    # call unless handed a textpage; anchor searches on
                    # one page share it (inserting links changes no text).
                    target_textpage: list = [None]
                    entries = []
                    existing_links = target_page.get_links()

                    def search_anchor(
                        anchor: str,
                        _page=target_page,
                        _cache=search_cache,
                        _textpage=target_textpage,
                    ) -> tuple[list, bool]:
                        exact, reduced = _anchor_search_variants(anchor)
                        for variants, is_reduced in ((exact, False), (reduced, True)):
                            matches = []
                            for candidate in variants:
                                if candidate not in _cache:
                                    if _textpage[0] is None:
                                        # Same flags search_for uses by
                                        # default; a plain textpage loses
                                        # dehyphenation/ligature handling
                                        # and anchor matches with it.
                                        _textpage[0] = _page.get_textpage(
                                            flags=(
                                                pymupdf.TEXT_DEHYPHENATE
                                                | pymupdf.TEXT_PRESERVE_WHITESPACE
                                                | pymupdf.TEXT_PRESERVE_LIGATURES
                                                | pymupdf.TEXT_MEDIABOX_CLIP
                                            )
                                        )
                                    _cache[candidate] = _page.search_for(
                                        candidate, textpage=_textpage[0]
                                    )
                                matches.extend(_cache[candidate])
                            if matches:
                                return matches, is_reduced
                        return [], False

                    for link in source_page.get_links():
                        metrics["source_links"] += 1
                        link_kind = link.get("kind")
                        if link_kind in {pymupdf.LINK_GOTO, pymupdf.LINK_NAMED}:
                            source_destination = link.get("page")
                            destination_index = (
                                source_destination - first_source_page
                                if isinstance(source_destination, int)
                                else -1
                            )
                            if (
                                destination_index < 0
                                or destination_index >= translated.page_count
                                or link.get("from") is None
                                or link.get("to") is None
                            ):
                                metrics["internal_links_not_restored"] += 1
                                metrics["skipped_links"] += 1
                                continue

                            source_link_rect = pymupdf.Rect(link["from"])
                            destination_point = pymupdf.Point(link["to"])
                            if (
                                kind == "bilingual"
                                and abs(target_rect.width / 2 - source_rect.width) < 0.5
                                and abs(target_rect.height - source_rect.height) < 0.5
                            ):
                                destination_key = tuple(
                                    round(value, 2) for value in destination_point
                                )
                                link_rect = tuple(source_link_rect)
                                overlapping = [
                                    existing
                                    for existing in existing_links
                                    if existing.get("from") is not None
                                    and _rect_overlap_fraction(link_rect, tuple(existing["from"]))
                                    >= 0.5
                                ]
                                if overlapping:
                                    if any(
                                        existing.get("page") == destination_index
                                        and existing.get("to") is not None
                                        and tuple(round(value, 2) for value in existing["to"])
                                        == destination_key
                                        for existing in overlapping
                                    ):
                                        metrics["internal_links_restored"] += 1
                                    else:
                                        metrics["internal_links_not_restored"] += 1
                                        metrics["conflicting_links"] += 1
                                        metrics["skipped_links"] += 1
                                    continue

                                target_page.insert_link(
                                    {
                                        "kind": pymupdf.LINK_GOTO,
                                        "from": source_link_rect,
                                        "page": destination_index,
                                        "to": destination_point,
                                    }
                                )
                                existing_links.append(
                                    {
                                        "kind": pymupdf.LINK_GOTO,
                                        "from": source_link_rect,
                                        "page": destination_index,
                                        "to": destination_point,
                                    }
                                )
                                metrics["internal_links_restored"] += 1
                                changed = True
                                continue

                            # Reflowed output: locate the anchor in the
                            # translated text, like an external link.
                            destination_key = tuple(round(value, 2) for value in destination_point)
                            matches = [
                                pymupdf.Rect(existing["from"])
                                for existing in existing_links
                                if existing.get("page") == destination_index
                                and existing.get("to") is not None
                                and tuple(round(value, 2) for value in existing["to"])
                                == destination_key
                                and existing.get("from") is not None
                            ]
                            source_visible = anchor_text(
                                source_index, source_page, source_link_rect
                            )
                            reduced = False
                            if source_visible:
                                found, reduced = search_anchor(source_visible)
                                matches.extend(found)
                            unique_matches = {}
                            for match in matches:
                                rect_key = tuple(round(value, 2) for value in match)
                                unique_matches.setdefault(rect_key, pymupdf.Rect(rect_key))
                            matches = list(unique_matches.values())
                            if not matches:
                                metrics["internal_links_not_restored"] += 1
                                continue
                            entries.append(
                                {
                                    "uri": None,
                                    "page": destination_index,
                                    "to": destination_point,
                                    "source_rect": source_link_rect,
                                    "matches": matches,
                                    "weak_anchor": bool(source_visible)
                                    and _anchor_is_weak(source_visible, reduced=reduced),
                                    "anchor_length": len(source_visible),
                                }
                            )
                            continue

                        uri = link.get("uri")
                        if link_kind != pymupdf.LINK_URI or not web_link(uri):
                            if link_kind == pymupdf.LINK_GOTOR:
                                metrics["internal_links_not_restored"] += 1
                            metrics["skipped_links"] += 1
                            continue
                        try:
                            source_link_rect = pymupdf.Rect(link["from"])
                            source_visible = anchor_text(
                                source_index, source_page, source_link_rect
                            )
                        except (KeyError, TypeError, ValueError):
                            source_link_rect = pymupdf.Rect(0, 0, 0, 0)
                            source_visible = ""
                        matches = [
                            pymupdf.Rect(existing["from"])
                            for existing in existing_links
                            if existing.get("uri") == uri and existing.get("from") is not None
                        ]
                        if source_visible:
                            found, _reduced = search_anchor(source_visible)
                            matches.extend(found)
                        unique_matches = {}
                        for match in matches:
                            rect_key = tuple(round(value, 2) for value in match)
                            unique_matches.setdefault(rect_key, pymupdf.Rect(rect_key))
                        matches = list(unique_matches.values())
                        if not matches:
                            metrics["unmatched_links"] += 1
                            continue
                        entries.append(
                            {
                                "uri": uri,
                                "page": None,
                                "to": None,
                                "source_rect": source_link_rect,
                                "matches": matches,
                                "weak_anchor": False,
                                "anchor_length": len(source_visible),
                            }
                        )

                    # Assign target occurrences one-to-one, specific
                    # anchors before weak ones so a fragment cannot claim
                    # glyphs inside a whole marker (the ``1`` in
                    # ``(13)``) ahead of that marker's own link. Within a
                    # specificity tier this keeps equal anchor text at
                    # separate source positions tied to the closest
                    # corresponding occurrence in the reconstructed
                    # layout, and leaves genuinely ambiguous links unlinked.
                    candidates = []
                    for entry_index, entry in enumerate(entries):
                        rects = {
                            tuple(round(value, 2) for value in match) for match in entry["matches"]
                        }
                        source_anchor = entry["source_rect"]
                        source_x = (source_anchor.x0 + source_anchor.x1) * scale_x / 2
                        source_y = (source_anchor.y0 + source_anchor.y1) * scale_y / 2
                        max_distance = weak_anchor_limit if entry["weak_anchor"] else None
                        for rect_key in rects:
                            match = pymupdf.Rect(rect_key)
                            target_x = (match.x0 + match.x1) / 2
                            target_y = (match.y0 + match.y1) / 2
                            distance = (source_x - target_x) ** 2 + (source_y - target_y) ** 2
                            if max_distance is not None and distance > max_distance**2:
                                continue
                            candidates.append(
                                (
                                    entry["weak_anchor"],
                                    -entry["anchor_length"],
                                    distance,
                                    entry_index,
                                    rect_key,
                                    match,
                                )
                            )
                    assigned_entries: set[int] = set()
                    assigned_rects: list[tuple[float, float, float, float]] = []
                    assignments = []
                    for _weak, _length, _distance, entry_index, rect_key, match in sorted(
                        candidates
                    ):
                        if entry_index in assigned_entries:
                            continue
                        # Two anchors cannot occupy the same glyphs: a
                        # short fragment whose nearest occurrence lies
                        # inside another anchor's rect (the ``4`` in
                        # ``3.4``) is a different referent, so the entry
                        # takes its next occurrence instead of pasting
                        # over the other link.
                        if any(
                            _rect_overlap_fraction(rect_key, assigned) >= 0.5
                            or _rect_overlap_fraction(assigned, rect_key) >= 0.5
                            for assigned in assigned_rects
                        ):
                            continue
                        assigned_entries.add(entry_index)
                        assigned_rects.append(rect_key)
                        assignments.append((entries[entry_index], match))
                    for entry_index, entry in enumerate(entries):
                        if entry_index in assigned_entries:
                            continue
                        if entry["uri"] is not None:
                            metrics["unmatched_links"] += 1
                        else:
                            metrics["internal_links_not_restored"] += 1

                    for entry, match in assignments:
                        match_rect = tuple(match)
                        overlapping = [
                            existing
                            for existing in existing_links
                            if existing.get("from") is not None
                            and _rect_overlap_fraction(match_rect, tuple(existing["from"])) >= 0.5
                        ]
                        if entry["uri"] is not None:
                            same_link = any(
                                existing.get("uri") == entry["uri"] for existing in overlapping
                            )
                        else:
                            destination_key = tuple(round(value, 2) for value in entry["to"])
                            same_link = any(
                                existing.get("page") == entry["page"]
                                and existing.get("to") is not None
                                and tuple(round(value, 2) for value in existing["to"])
                                == destination_key
                                for existing in overlapping
                            )
                        if overlapping:
                            if same_link:
                                if entry["uri"] is not None:
                                    metrics["restored_links"] += 1
                                else:
                                    metrics["internal_links_restored"] += 1
                            else:
                                if entry["uri"] is None:
                                    metrics["internal_links_not_restored"] += 1
                                metrics["conflicting_links"] += 1
                                metrics["skipped_links"] += 1
                            continue
                        if entry["uri"] is not None:
                            inserted = {
                                "kind": pymupdf.LINK_URI,
                                "from": match,
                                "uri": entry["uri"],
                            }
                        else:
                            inserted = {
                                "kind": pymupdf.LINK_GOTO,
                                "from": match,
                                "page": entry["page"],
                                "to": entry["to"],
                            }
                        target_page.insert_link(inserted)
                        existing_links.append(inserted)
                        if entry["uri"] is not None:
                            metrics["restored_links"] += 1
                        else:
                            metrics["internal_links_restored"] += 1
                        changed = True
                metrics["toc_entries_restored"] = _restore_source_toc(
                    source, translated, first_source_page=first_source_page
                )
                if metrics["toc_entries_restored"]:
                    changed = True
                if changed:
                    translated.save(temporary, garbage=0, deflate=False)
            if changed:
                os.replace(temporary, artifact_path)
            result[kind] = metrics
    return result
