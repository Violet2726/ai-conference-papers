"""Search and assign original PDF link anchors after text reflow."""

import re
from dataclasses import dataclass
from itertools import groupby

import pymupdf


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


def key(rect) -> tuple:
    return tuple(round(value, 2) for value in rect)


def same_link(existing: dict, target: dict) -> bool:
    if "uri" in target:
        return existing.get("uri") == target["uri"]
    return (
        existing.get("page") == target["page"]
        and existing.get("to") is not None
        and key(existing["to"]) == key(target["to"])
    )


@dataclass(slots=True)
class Anchor:
    target: dict
    source: pymupdf.Rect
    matches: set[tuple]
    weak: bool
    length: int


class PageSearch:
    """Share one lazy search text page and the result for each spelling."""

    def __init__(self, page):
        self.page = page
        self.layer = None
        self.cache = {}
        self.urls: dict[str, set[tuple]] | None = None

    def literal_url(self, target: dict, rect, clip) -> Anchor:
        """Match complete, case-sensitive addresses after inline font changes."""
        if self.urls is None:
            self.urls = {}
            words = self.page.get_text("words", clip=clip)
            for _, line in groupby(words, key=lambda w: w[5:7]):
                parts = list(line)
                for i, word in enumerate(parts):
                    token = re.sub(r"^[0-9]{1,3}(?=https?://)", "", word[4])
                    if not token.lower().startswith(("https://", "http://")):
                        continue
                    if token != word[4]:
                        # A superscript footnote marker can share a PDF word
                        # with the URL. Keep the marker outside the link.
                        self.urls.setdefault(token, set()).update(
                            hit
                            for hit in self._matches(token)
                            if _rect_overlap_fraction(hit, word[:4]) > 0.95
                        )
                        continue
                    self.urls.setdefault(token, set()).add(word[:4])
                    # Subscripts and symbols can split a visible address into
                    # multiple runs. Only index the entire contiguous suffix.
                    box = pymupdf.Rect(word[:4])
                    end = i + 1
                    while end < len(parts):
                        nxt = parts[end]
                        if nxt[4].lower().startswith(("https://", "http://")) or not (
                            -1 <= nxt[0] - box.x1 <= box.height
                        ):
                            break
                        box.include_rect(nxt[:4])
                        end += 1
                    if end > i + 1:
                        token = "".join(part[4] for part in parts[i:end])
                        self.urls.setdefault(token, set()).add(tuple(box))
        uri = target["uri"]
        return Anchor(target, rect, self.urls.get(uri, set()), False, len(uri))

    def _matches(self, variant: str):
        if variant not in self.cache:
            if self.layer is None:
                # Use the same dehyphenation and ligature handling as search_for.
                self.layer = self.page.get_textpage(
                    flags=(
                        pymupdf.TEXT_DEHYPHENATE
                        | pymupdf.TEXT_PRESERVE_WHITESPACE
                        | pymupdf.TEXT_PRESERVE_LIGATURES
                        | pymupdf.TEXT_MEDIABOX_CLIP
                    )
                )
            self.cache[variant] = {
                key(rect) for rect in self.page.search_for(variant, textpage=self.layer)
            }
        return self.cache[variant]

    def anchor(self, target: dict, rect, visible: str, existing: list[dict]) -> Anchor:
        hits = {
            key(item["from"])
            for item in existing
            if item.get("from") is not None and same_link(item, target)
        }
        reduced = False
        if visible:
            for tier, variants in enumerate(_anchor_search_variants(visible)):
                found = set()
                for word in variants:
                    found.update(self._matches(word))
                if found:
                    hits.update(found)
                    reduced = tier == 1
                    break
        weak = bool(visible) and "uri" not in target and _anchor_is_weak(visible, reduced=reduced)
        return Anchor(target, rect, hits, weak, len(visible))


def assign(entries: list[Anchor], source_rect, target_rect) -> dict[int, tuple]:
    """Prefer specific links and closest occurrences without assigning one glyph twice."""
    scale_x = target_rect.width / max(1.0, source_rect.width)
    scale_y = target_rect.height / max(1.0, source_rect.height)
    limit_sq = 0.3**2 * (target_rect.width**2 + target_rect.height**2)
    candidates = []
    for i, entry in enumerate(entries):
        sx = target_rect.x0 + (entry.source.x0 + entry.source.x1) * scale_x / 2
        sy = (entry.source.y0 + entry.source.y1) * scale_y / 2
        for box in entry.matches:
            x = (box[0] + box[2]) / 2
            y = (box[1] + box[3]) / 2
            distance = (sx - x) ** 2 + (sy - y) ** 2
            if entry.weak and distance > limit_sq:
                continue
            candidates.append((entry.weak, -entry.length, distance, i, box))
    result = {}
    for _, _, _, index, box in sorted(candidates):
        if index in result:
            continue
        # A short anchor inside an assigned marker, such as 4 in 3.4,
        # must take another occurrence or remain unlinked.
        if any(
            _rect_overlap_fraction(box, other) >= 0.5 or _rect_overlap_fraction(other, box) >= 0.5
            for other in result.values()
        ):
            continue
        result[index] = box
    return result
