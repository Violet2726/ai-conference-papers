"""Search and assign original PDF link anchors after text reflow."""

import re
import unicodedata
from dataclasses import dataclass
from functools import cached_property
from itertools import groupby
from os.path import commonprefix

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


def _compact(label: str) -> str:
    return "".join(unicodedata.normalize("NFKC", label).replace("。", ".").split())


def _embedded(text: str, start: int, end: int) -> bool:
    """An appendix letter or figure number must not link a piece of a model or a decimal."""
    # A source link can include punctuation immediately after a
    # figure number. Test the number itself on both sides of the
    # match, even if the decimal separator fell inside the box.
    while start < end and text[start] in ".,":
        start += 1
    while end > start and text[end - 1] in ".,":
        end -= 1
    if start == end:
        return True
    for before, inner, after in (
        (text[max(0, start - 2) : start], text[start], False),
        (text[end : end + 2][::-1], text[end - 1], True),
    ):
        if not inner.isascii() or not inner.isalnum() or not before:
            continue
        outer = before[-1]
        if outer.isascii() and (outer.isalnum() or outer == "_"):
            return True
        if inner.isdigit():
            if after and outer in "%‰":
                return True
            if len(before) >= 2:
                neighbor = before[-2]
                if outer in ".," and neighbor.isdigit():
                    return True
                if outer == "-" and neighbor.isascii() and neighbor.isalnum():
                    return True
    return False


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

    def __init__(self, page, clip):
        self.page = page
        self.clip = clip
        self.cache: dict[tuple[str, bool], dict[tuple, tuple]] = {}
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
                            for hit in self._matches(token, literal=True)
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

    @cached_property
    def lines(self):
        # PDF search returns a rectangle per font run. A bare closing
        # bracket can share a hit with a year, but is never its anchor.
        # Record glyph positions on the translated side once per page.
        output = []
        for block in self.page.get_text("rawdict", clip=self.clip, flags=pymupdf.TEXTFLAGS_TEXT)[
            "blocks"
        ]:
            for line in block.get("lines", ()):
                raw = []
                letters = []
                positions = []
                for span in line["spans"]:
                    for char in span["chars"]:
                        for c in unicodedata.normalize("NFKC", char["c"]):
                            if not c.isspace():
                                letters.append("." if c == "。" else c)
                                positions.append((len(raw), char["bbox"], span["color"]))
                            raw.append(c)
                if positions:
                    output.append(
                        ("".join(letters), "".join(raw), positions, pymupdf.Rect(line["bbox"]))
                    )
        return output

    def source_anchor(self, rect):
        """Use one actual line. A link box may brush a footnote or a neighbouring line."""
        best = ("", set(), ("", ""))
        for text, raw, positions, line in self.lines:
            if not line.intersects(rect):
                continue
            selected = [
                i
                for i, (_, (x, y, xx, yy), _) in enumerate(positions)
                if rect.x0 <= (x + xx) / 2 <= rect.x1 and rect.y0 <= (y + yy) / 2 <= rect.y1
            ]
            if len(selected) > len(best[0]):
                first, end = selected[0], selected[-1] + 1
                colors = {c for _, _, c in positions[first:end] if c}
                # Keep the printed spelling for literal URL checks. Only
                # citation labels tolerate changes to spacing and punctuation.
                label = raw[positions[first][0] : positions[end - 1][0] + 1]
                best = (label, colors, _edges(text, first, end))
        return best

    def _matches(self, label: str, *, literal: bool = False):
        needle = _compact(label)
        if not needle or not any(c.isalnum() for c in needle):
            return {}
        cache_key = (needle, literal)
        if cache_key in self.cache:
            return self.cache[cache_key]
        hits = {}
        for text, raw, positions, _ in self.lines:
            start = 0
            while (at := text.find(needle, start)) >= 0:
                start = at + len(needle)
                first, last = positions[at][0], positions[start - 1][0] + 1
                if not literal and _embedded(raw, first, last):
                    continue
                box = pymupdf.Rect()
                colors = set()
                for _, bounds, ink in positions[at:start]:
                    box.include_rect(bounds)
                    if ink:
                        colors.add(ink)
                hits[tuple(box)] = colors, _edges(text, at, start)
        self.cache[cache_key] = hits
        return hits

    def anchor(
        self, target: dict, rect, label: str, colors: set[int], context: tuple[str, str]
    ) -> Anchor:
        # Repeated years are common. Nearby unchanged names identify
        # their citations even if reflow lost the link's font color.
        label = _compact(label)
        reduced = label.strip(".,;:)]}([{")
        weak = False
        matches = set()
        for spelling in dict.fromkeys((label, reduced)):
            weak = "uri" not in target and _anchor_is_weak(label, reduced=label != spelling)
            ranked = {}
            for box, (ink, edges) in self._matches(spelling).items():
                shared = max(len(commonprefix(pair)) for pair in zip(context, edges, strict=True))
                colored = bool(colors & ink)
                if (
                    colors
                    and not colored
                    and shared < 4
                    and len(re.sub("[^a-zA-Z]", "", spelling)) < 5
                ):
                    continue
                ranked[box] = (shared if shared >= 4 else 0, colored)
            if ranked:
                best = max(ranked.values())
                matches = {box for box, evidence in ranked.items() if evidence == best}
                break
        return Anchor(target, rect, matches, weak, len(label))


def _edges(text: str, start: int, end: int) -> tuple[str, str]:
    """A short run immediately to each side, read outwards from the link."""
    return (
        re.sub("[^a-zA-Z0-9]", "", text[max(0, start - 24) : start])[::-1],
        re.sub("[^a-zA-Z0-9]", "", text[end : end + 24]),
    )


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
