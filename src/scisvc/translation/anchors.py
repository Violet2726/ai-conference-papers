"""Search and assign original PDF link anchors after text reflow."""

import re
import unicodedata
from dataclasses import dataclass
from functools import cached_property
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


_REFERENCE_NAMES = {
    "figure": ("图",),
    "fig": ("图",),
    "table": ("表",),
    "equation": ("方程", "公式"),
    "eq": ("方程", "公式"),
    "theorem": ("定理",),
    "lemma": ("引理",),
    "algorithm": ("算法",),
}


def _translated_refs(label: str) -> tuple[str, ...]:
    """A numbered reference changes language, but not kind or identifier."""
    match = re.fullmatch(r"([A-Za-z]+)\.?(\d+(?:\.\d+)*[a-z]?)", label)
    if not match:
        return ()
    name, number = match.groups()
    return tuple(noun + number for noun in _REFERENCE_NAMES.get(name.casefold(), ()))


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
        self.cache: dict[tuple[str, str, bool], dict[tuple, tuple]] = {}
        self.urls: dict[str, set[tuple]] = {}

    def _address(self, uri: str, line: int, start: int) -> tuple:
        """Follow one exact spelling across adjacent lines without linking the gap."""
        boxes = []
        rest = uri
        while rest and line < len(self.lines):
            text, raw, positions, bounds = self.lines[line]
            if boxes and not (
                0 < bounds.y0 - boxes[-1].y0 <= bounds.height * 2
                and bounds.x0 <= boxes[-1].x0 + bounds.height
            ):
                return ()
            end = min(len(text), start + len(rest))
            part = text[start:end]
            printed = raw[positions[start][0] : positions[end - 1][0] + 1]
            if not rest.startswith(part) or "".join(printed.split()) != part:
                return ()
            # Accept a typeset line break at a URL delimiter, never a
            # continuation through intervening words or another column.
            rest = rest[len(part) :]
            if rest and not part.endswith(tuple(":/-_.?#=&")):
                return ()
            if not rest:
                tail = raw[positions[end - 1][0] + 1 :]
                if not re.match(r"[.,;:!?。，；：！？)\]]*(?:\s|$)", tail):
                    return ()
            box = pymupdf.Rect()
            for _, glyph, _ in positions[start:end]:
                if not box.is_empty and glyph[0] - box.x1 > box.height:
                    return ()
                box.include_rect(glyph)
            if boxes and boxes[-1].y1 > box.y0:
                # Adjacent font boxes can overlap even with distinct baselines.
                boxes[-1].y1 = box.y0 = (boxes[-1].y1 + box.y0) / 2
            boxes.append(box)
            line += 1
            start = 0
        return () if rest else tuple(tuple(box) for box in boxes)

    def url_boxes(self, uri: str) -> set[tuple]:
        """Match complete, case-sensitive addresses after changes in line or font runs."""
        if uri not in self.urls:
            hits = self.urls[uri] = set()
            for index, (text, raw, positions, _) in enumerate(self.lines):
                start = text.find(uri[:4])
                while start >= 0:
                    # A superscript can share a PDF word with the address.
                    prefix = raw[: positions[start][0]]
                    if re.search(r"(?:^|\s)\d{0,3}$", prefix) and (
                        boxes := self._address(uri, index, start)
                    ):
                        hits.add(boxes)
                    start = text.find(uri[:4], start + 1)
        return self.urls[uri]

    def literal_url(self, target: dict, rect) -> Anchor:
        uri = target["uri"]
        return Anchor(target, rect, self.url_boxes(uri), False, len(uri))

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
                        normalized = unicodedata.normalize("NFKC", char["c"])
                        for c in normalized:
                            if not c.isspace():
                                letters.append("." if c == "。" else c)
                                positions.append((len(raw), char["bbox"], span["color"]))
                            raw.append(char["c"] if len(normalized) == 1 else c)
                if positions:
                    output.append(
                        ("".join(letters), "".join(raw), positions, pymupdf.Rect(line["bbox"]))
                    )
        return output

    @cached_property
    def citations(self):
        """Map whole numeric operands to their complete printed citation."""
        groups = {}
        for i, (text, _, _, box) in enumerate(self.lines):
            if "[" not in text:
                continue
            run = text
            if text.endswith(",") and i + 1 < len(self.lines):
                following, _, _, other = self.lines[i + 1]
                if (
                    0 < other.y0 - box.y0 <= 2 * box.height
                    and box.x0 - box.height <= other.x0 <= box.x1
                ):
                    run += following
            for match in re.finditer(r"\[\d+(?:,\d+)*\]", run):
                if match.start() >= len(text):
                    break
                for value in re.finditer(r"\d+", match[0]):
                    start, end = match.start() + value.start(), match.start() + value.end()
                    if start >= len(text):
                        groups[i + 1, start - len(text), end - len(text)] = match[0]
                    else:
                        groups[i, start, end] = match[0]
        return groups

    def _edges(self, index: int, start: int, end: int) -> tuple[str, str, str]:
        text = self.lines[index][0]
        first, last = start, end
        while first < last and text[first] in "[,":
            first += 1
        while last > first and text[last - 1] in ",]":
            last -= 1
        return (
            re.sub("[^a-zA-Z0-9]", "", text[max(0, start - 24) : start])[::-1],
            re.sub("[^a-zA-Z0-9]", "", text[end : end + 24]),
            self.citations.get((index, first, last), ""),
        )

    def source_anchor(self, rect):
        """Use one actual line. A link box may brush a footnote or a neighbouring line."""
        best = ("", set(), ("", "", ""))
        for index, (_, raw, positions, line) in enumerate(self.lines):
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
                best = (label, colors, self._edges(index, first, end))
        return best

    def _matches(self, label: str, *, group: str = "", reference: bool = False):
        needle = _compact(label)
        if not needle or not any(c.isalnum() for c in needle):
            return {}
        cache_key = (needle, group, reference)
        if cache_key in self.cache:
            return self.cache[cache_key]
        hits = {}
        for index, (text, raw, positions, _) in enumerate(self.lines):
            start = 0
            while (at := text.find(needle, start)) >= 0:
                start = at + len(needle)
                # A matching caption at the top of a column is not a body reference.
                if reference and at == 0 and text[start : start + 1] in {"", ":", "."}:
                    continue
                first, last = positions[at][0], positions[start - 1][0] + 1
                edges = self._edges(index, at, start)
                if (not group or edges[2] != group) and _embedded(raw, first, last):
                    continue
                box = pymupdf.Rect()
                colors = set()
                for _, bounds, ink in positions[at:start]:
                    box.include_rect(bounds)
                    if ink:
                        colors.add(ink)
                hits[tuple(box)] = colors, edges
        self.cache[cache_key] = hits
        return hits

    def anchor(
        self, target: dict, rect, label: str, colors: set[int], context: tuple[str, str, str]
    ) -> Anchor:
        # Repeated years are common. Nearby unchanged names identify
        # their citations even if reflow lost the link's font color.
        label = _compact(label)
        reduced = label.strip(".,;:)]}([{")
        weak = False
        matches = set()
        localized = _translated_refs(reduced) if "uri" not in target else ()
        for spelling in dict.fromkeys((label, reduced, *localized)):
            weak = "uri" not in target and _anchor_is_weak(label, reduced=label != spelling)
            ranked = {}
            group = context[2] if "uri" not in target else ""
            for box, (ink, edges) in self._matches(
                spelling, group=group, reference=spelling in localized
            ).items():
                shared = max(
                    len(commonprefix(pair)) for pair in zip(context[:2], edges[:2], strict=True)
                )
                colored = bool(colors & ink)
                if (
                    colors
                    and not colored
                    and shared < 4
                    and len(re.sub("[^a-zA-Z]", "", spelling)) < 5
                ):
                    continue
                matched = bool(group and group == edges[2])
                ranked[box] = (matched, shared if shared >= 4 and not matched else 0, colored)
            if ranked:
                best = max(ranked.values())
                matches = {box for box, evidence in ranked.items() if evidence == best}
                break
        return Anchor(target, rect, {(box,) for box in matches}, weak, len(label))


def assign(entries: list[Anchor], source_rect, target_rect) -> dict[int, tuple]:
    """Prefer specific links and closest occurrences without assigning one glyph twice."""
    scale_x = target_rect.width / max(1.0, source_rect.width)
    scale_y = target_rect.height / max(1.0, source_rect.height)
    limit_sq = 0.3**2 * (target_rect.width**2 + target_rect.height**2)
    candidates = []
    for i, entry in enumerate(entries):
        sx = target_rect.x0 + (entry.source.x0 + entry.source.x1) * scale_x / 2
        sy = (entry.source.y0 + entry.source.y1) * scale_y / 2
        for boxes in entry.matches:
            box = boxes[0]
            x = (box[0] + box[2]) / 2
            y = (box[1] + box[3]) / 2
            distance = (sx - x) ** 2 + (sy - y) ** 2
            if entry.weak and distance > limit_sq:
                continue
            candidates.append((entry.weak, -entry.length, distance, i, boxes))
    result = {}
    for _, _, _, index, boxes in sorted(candidates):
        if index in result:
            continue
        # A short anchor inside an assigned marker, such as 4 in 3.4,
        # must take another occurrence or remain unlinked.
        if any(
            _rect_overlap_fraction(box, other) >= 0.5 or _rect_overlap_fraction(other, box) >= 0.5
            for box in boxes
            for previous in result.values()
            for other in previous
        ):
            continue
        result[index] = boxes
    return result
