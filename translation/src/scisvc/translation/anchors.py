"""Search and assign original PDF link anchors after text reflow."""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from itertools import accumulate
from os.path import commonprefix

import pymupdf

from scisvc.text_normalization import comparison_surface
from scisvc.text_shape import CITATION_YEAR, LIST_GLYPHS, NUMERIC_CITATION
from scisvc.translation.contents import contents_rows
from scisvc.translation.line_edges import raised_label
from scisvc.vocabulary import REFERENCE_NAMES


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


_NOUNS = {noun for aliases in REFERENCE_NAMES.values() for noun in aliases}
_IDENTIFIER = r"(?:[A-Z]|\d+)(?:\.\d+)*[a-z]?"


# References can enumerate several links under one noun. Resolve
# the elided noun in both languages using the same vocabulary as a
# standalone reference. A change of noun or sentence ends the list.
_EN_NOUN = "|".join(sorted(REFERENCE_NAMES, key=len, reverse=True))
_ZH_NOUN = "|".join(sorted(_NOUNS, key=len, reverse=True))
_LIST_HEAD = re.compile(
    rf"(?P<noun>(?<![A-Za-z])(?i:{_EN_NOUN})[sS]?\.?|{_ZH_NOUN})"
    rf"(?:\s*+(?:\(\s*+{_IDENTIFIER}\s*+\)|{_IDENTIFIER})\s*+"
    r"(?:(?:,\s*+)?\b(?i:and|or)\b|[、,和与及或])){1,8}\s*+\(?\s*$"
)


_YEAR = re.compile(CITATION_YEAR + r"(?![0-9A-Za-z])")
_YEARS = re.compile(
    rf"(?:^|[(;])([A-ZÀ-ÖØ-Þ][\w.'’-]+?)(?:etal\.?|等人?),({CITATION_YEAR}(?:,{CITATION_YEAR})+)(?=[);])"
)


_AUTHOR_TAIL = r"(?:et\s*al\.?|等(?:\s*人)?|(?:&|and)\s+[A-ZÀ-ÖØ-Þ][\w’'.-]+)"


def _following_year(text: str) -> str:
    text = re.sub(rf"^\s*{_AUTHOR_TAIL}\s*", "", text)
    match = _YEAR.match(text.lstrip(" ,.(\t\n"))
    return match[0] if match else ""


def wrapped_citation(left: str, right: str, after: str) -> str:
    """A linked year belongs to the name. A separately annotated year stays separate."""
    left = left.removeprefix("(").lstrip()
    right = right.rstrip(",;)")
    if not left or not right or not (right[0].isalpha() or right.startswith("&")):
        return ""
    if not (_following_year(after) or re.search(rf"\b{CITATION_YEAR}$", right)):
        return ""
    # Keep lexical hyphens between capitalized names. A discretionary
    # break can disappear only if the complete joined name is found.
    if left.endswith("-"):
        return (left[:-1] if right[0].islower() else left) + right
    return left + " " + right


def _referrer(label: str, before: str, after: str, *, colored: bool = False) -> str:
    """Identity printed outside an internal link, such as Section 3 vs Theorem 3."""
    if not re.fullmatch(_IDENTIFIER, label):
        return ""
    if _YEAR.fullmatch(label):
        # A PDF can split the final surname at a discretionary hyphen.
        before = re.sub(r"(?<=[a-zA-Z])-\s+(?=[a-z])", "", before)
        before = re.sub(r"(?<=[a-zA-Z])-\s+(?=[A-Z])", "-", before)
        author = re.search(
            r"([A-Z][^\W\d_]+(?:-[^\W\d_]+)*)(?:\s+et\s+al\.?|\s*等(?:\s*人)?)?[\s,(、\[]*$", before
        )
        if not author:
            author = re.search(r"([a-z]{2,})\s*(?:et\s+al\.?|等(?:\s*人)?)\s*[,(、\[]*\s*$", before)
        return author[1] if author else ""
    # A symbol immediately before a parenthesized equation number
    # identifies the callout even if it wrapped before the bracket.
    # A printed equation label has the same digits, but no such prefix.
    if after.lstrip().startswith(")") and (
        subject := re.search(r"(?<![A-Za-z0-9_])([A-Z]+)\s*\(\s*$", before)
    ):
        return "(" + subject[1] + ")"
    # A line can wrap in the middle of the reference noun.
    before = re.sub(r"(?<=[A-Za-z])-\s+(?=[a-z])", "", before)
    if series := _LIST_HEAD.search(before):
        before = before[: series.end("noun")]
    prefix = before.rstrip(" .(")
    if (
        after.lstrip().startswith("节")
        or prefix.endswith("§")
        or (prefix.endswith("第") and re.match(r"\s*[A-Z][A-Z0-9-]+\s*节", after))
    ):
        return "节"
    if match := re.search(r"[A-Za-z]+$", prefix):
        if not match.start() and after.startswith(":"):
            return ""
        names = REFERENCE_NAMES.get(match[0].casefold().removesuffix("s"))
        return names[0] if names else ""
    prefix = _compact(prefix)
    suffix = _compact(after)
    for names in REFERENCE_NAMES.values():
        if prefix.endswith(names):
            # A Chinese caption usually starts with a label and stop, but a
            # sentence can wrap immediately before a colored cross-reference.
            if prefix in names and (
                after.startswith(":") or (not colored and after.startswith(("。", ".")))
            ):
                return ""
            return names[0]
    # A proof heading may put its numbered statement before the noun.
    for names in REFERENCE_NAMES.values():
        if any(suffix.startswith((noun + "的证明", noun + "的重述")) for noun in names):
            return names[0]
    return ""


def identified_reference(word: str, context: tuple[str, str, str]) -> bool:
    """A named internal reference or a full author/year, never a bare number."""
    before, after, _ = context
    owner = _referrer(word, before, after)
    if owner:
        return owner in _NOUNS or bool(_YEAR.fullmatch(word) and len(owner) >= 3)
    return bool(
        _following_year(after)
        and re.fullmatch(r"[A-ZÀ-ÖØ-Þ][\w’'.-]+(?:\s+et\s+al\.?)?", word)
        and len(word) >= 4
    )


def _evidence(before: str, after: str) -> tuple[str, str]:
    return re.sub("[^a-zA-Z0-9]", "", before)[::-1], re.sub("[^a-zA-Z0-9]", "", after)


def _translated_refs(original: str, label: str) -> tuple[str, ...]:
    """Only fixed reference words change language. Names and identifiers survive."""
    # A publisher's link box can include the opening bracket and trailing
    # comma. They can move with reflow. Match the names in the same order,
    # allowing a line break at either side of a translated conjunction.
    names = original.strip(".,;:)]}([{").strip()
    if author := re.fullmatch(r"(.+)\s+et\s+al\.?", names):
        # Spaces permit line breaks at these boundaries, never inside the surname.
        return tuple(author[1] + s for s in (" 等 人", " 等"))
    pair = re.split(r"\s+(?:and|&)\s+", names, maxsplit=1)
    if len(pair) == 2 and all(
        re.fullmatch(r"[A-Z][^\W\d_]+", comparison_surface(name)) for name in pair
    ):
        return tuple(pair[0] + c + pair[1] for c in (" 和 ", " 与 "))
    match = re.fullmatch(rf"([A-Za-z]+)\.?({_IDENTIFIER})", label)
    if not match:
        return ()
    name, number = match.groups()
    nouns = REFERENCE_NAMES.get(name.casefold(), ())
    if "节" in nouns:
        return (f"第{number}节", f"{number}节", f"§{number}")
    # A translated reference may wrap between the noun and number.
    # _occurrences uses a space as a permitted visual break, never
    # as permission to split a name, identifier or subsection.
    return tuple(f"{noun} {number}" for noun in nouns)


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
        # Appendix C and subsection C.1 have different destinations.
        if after and inner.isupper() and outer == "." and before[0].isdigit():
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


def _same_position(left, right) -> bool:
    # A named destination can pass through a float32 transform before
    # serialization as a direct link. Compare distances, not rounded bins.
    return all(abs(a - b) <= 0.001 for a, b in zip(left, right, strict=True))


def same_link(existing: dict, target: dict) -> bool:
    if "uri" in target:
        return existing.get("uri") == target["uri"]
    return (
        existing.get("page") == target["page"]
        and existing.get("to") is not None
        and _same_position(existing["to"], target["to"])
    )


@dataclass(slots=True)
class Anchor:
    target: dict
    source: pymupdf.Rect
    matches: set[tuple]
    weak: bool
    length: int
    reference: tuple[str, set[int], tuple[str, str, str]] | None = None


def _continues(box, other):
    return 0 < other.y0 - box.y0 <= 2 * box.height and box.x0 - 2 * box.height <= other.x0 <= box.x1


class PageSearch:
    """Index the printed glyphs once and reuse matches for repeated references."""

    def __init__(self, page, clip):
        self.page = page
        self.clip = clip
        # PyMuPDF's rotation_matrix translates by the unscaled crop size.
        # Text extraction has already applied /UserUnit. Rotate that extent.
        self.rotation = pymupdf.Matrix(page.rotation)
        bounds = page.rect * ~self.rotation
        self.rotation.pretranslate(bounds.x0, bounds.y0)
        self.cache: dict[tuple[str, str, bool], dict[tuple, tuple]] = {}
        self.urls: dict[str, set[tuple]] = {}
        self.superscripts: dict[str, set[tuple]] = {}
        self.wrapped_notes: dict[tuple[str, int], set[tuple]] = {}
        self.rotated: list[tuple[str, pymupdf.Rect]] = []
        self.lines = self._read_lines()

    def _address(self, uri: str, line: int, start: int) -> tuple:
        """Follow one exact spelling across adjacent lines without linking the gap."""
        boxes = []
        rest = uri
        _, original, indices, _ = self.lines[line]
        wrapper = original[: indices[start][0]].rstrip()[-1:]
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
                # Chinese sentence punctuation often touches the next word.
                enclosed = {"（": "）", "【": "】", "「": "」"}.get(wrapper)
                if not (enclosed and tail.startswith(enclosed)) and not re.match(
                    r"(?:[）】」]*[。！？、，；：]|[.,;:!?)\]）】」]*(?:\s|$))", tail
                ):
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
                    if re.search(r"(?:^|\s|[：（「【(\[\u3400-\u9fff])\d{0,3}$", prefix) and (
                        boxes := self._address(uri, index, start)
                    ):
                        hits.add(boxes)
                    start = text.find(uri[:4], start + 1)
        return self.urls[uri]

    def literal_url(self, target: dict, rect, printed: str | None = None) -> Anchor:
        uri = printed or target["uri"]
        return Anchor(target, rect, self.url_boxes(uri), False, len(uri))

    def _read_lines(self):
        # PDF search returns a rectangle per font run. A bare closing
        # bracket can share a hit with a year, but is never its anchor.
        # Record glyph positions on the translated side once per page.
        output = []
        # Link boxes and the assembled spread use the displayed page frame.
        # Extract in that frame so rotated glyphs stay under their annotations.
        text = self.page.get_textpage(
            clip=self.clip, flags=pymupdf.TEXTFLAGS_TEXT, matrix=self.rotation
        )
        for block in text.extractRAWDICT()["blocks"]:
            for line in block.get("lines", ()):
                raw = []
                letters = []
                positions = []
                previous = None
                spans = line["spans"]
                for span in spans:
                    if number := raised_label(span, previous):
                        self.superscripts.setdefault(number, set()).add(tuple(span["bbox"]))
                    elif previous is None and len(spans) > 1 and span["color"] != spans[1]["color"]:
                        # MuPDF cannot mark a superscript when reflow moved
                        # it before the first baseline on the next line.
                        if number := raised_label(span, spans[1], leading=True):
                            self.wrapped_notes.setdefault((number, span["color"]), set()).add(
                                tuple(span["bbox"])
                            )
                    previous = span
                    for char in span["chars"]:
                        normalized = unicodedata.normalize("NFKC", char["c"])
                        for c in normalized:
                            if not c.isspace():
                                letters.append("." if c == "。" else c)
                                positions.append((len(raw), char["bbox"], span["color"]))
                            raw.append(char["c"] if len(normalized) == 1 else c)
                if positions:
                    if abs(line["dir"][1]) > 0.98:
                        self.rotated.append(("".join(raw), pymupdf.Rect(line["bbox"])))
                    output.append(
                        ("".join(letters), "".join(raw), positions, pymupdf.Rect(line["bbox"]))
                    )
        return output

    def identifier_link(self, target, rect, original: "PageSearch") -> Anchor | None:
        """A vertical preprint stamp can be offset from its glyph centres.

        Mirror only the exact identifier printed in both margins, and only
        when it names the canonical address of that very version.
        """
        match = re.fullmatch(r"https://arxiv\.org/abs/(\d{4}\.\d{4,5}v\d+)", target.get("uri", ""))
        if not match or rect.height <= rect.width:
            return None
        label = "arXiv:" + match[1]
        src = [
            s
            for s, b in original.rotated
            if s.split()[:1] == [label]
            and _rect_overlap_fraction(b, rect) >= 0.25
            and (b & rect).height >= b.height * 0.9
        ]
        if len(src) != 1:
            return None
        boxes = {(tuple(b),) for s, b in self.rotated if s == src[0]}
        if len(boxes) != 1:
            return None
        return Anchor(target, rect, boxes, False, len(label))

    @cached_property
    def citations(self):
        """Map whole numeric operands to their complete printed citation."""
        groups = {}
        for i, (text, raw, positions, box) in enumerate(self.lines):
            # For numbered pseudocode, only an explicitly labelled range
            # on both sides licenses a link to a number next to a dash.
            for span in re.finditer(r"(\d+)[-–](\d+)", text):
                before = raw[: positions[span.start()][0]]
                after = raw[positions[span.end() - 1][0] + 1 :]
                if re.search(r"\blines?\s+$", before, re.I) or (
                    before.rstrip().endswith("第") and after.lstrip().startswith("行")
                ):
                    for part in (1, 2):
                        groups[i, *span.span(part)] = f"lines {span[1]}-{span[2]}"
            # Adjacent years can lose their separating space after
            # reflow. Match only inside the same complete author/year
            # sequence, without treating general comma numbers as links.
            for authors in _YEARS.finditer(text):
                owner = authors[1] + ":" + authors[2]
                for year in re.finditer(CITATION_YEAR, authors[2]):
                    position = authors.start(2)
                    groups[i, position + year.start(), position + year.end()] = owner
            if "[" not in text:
                continue
            run = text
            if text.endswith((",", "–", "-")) and i + 1 < len(self.lines):
                following, _, _, other = self.lines[i + 1]
                if _continues(box, other):
                    run += following
            for match in NUMERIC_CITATION.finditer(run):
                if match.start() >= len(text):
                    break
                for value in re.finditer(r"\d+", match["ids"]):
                    start, end = (
                        match.start("ids") + value.start(),
                        match.start("ids") + value.end(),
                    )
                    if start >= len(text):
                        groups[i + 1, start - len(text), end - len(text)] = match[0]
                    else:
                        groups[i, start, end] = match[0]
        return groups

    def _edges(self, index: int, start: int, end: int) -> tuple[str, str, str]:
        text, raw, pos, bounds = self.lines[index]
        before = raw[: pos[start][0]]
        after = raw[pos[end - 1][0] + 1 :]

        # PDF lines also break at run boundaries. Borrow context only
        # from the same visual line or the adjacent line of this column.
        def adjacent(a, b):
            height = max(a.height, b.height)
            if abs(a.y0 - b.y0) < height * 0.45:
                return -height * 0.5 <= b.x0 - a.x1 < height
            return 0 < b.y0 - a.y0 < 2 * height and a.x0 < b.x1 and b.x0 < a.x1

        if (
            index
            and len(before) < 24
            and adjacent(self.lines[index - 1][3], bounds)
            and (
                before.strip() not in _NOUNS
                or self.lines[index - 1][1].rstrip().endswith(("见", "参阅"))
            )
        ):
            before = self.lines[index - 1][1] + " " + before
        if (
            index + 1 < len(self.lines)
            and re.fullmatch(rf"\s*(?:(?:{_AUTHOR_TAIL}|&|and)\s*)?[,，(（]?\s*", after)
            and adjacent(bounds, self.lines[index + 1][3])
        ):
            after = after + " " + self.lines[index + 1][1]
        first, last = start, end
        while first < last and text[first] in "[,":
            first += 1
        while last > first and text[last - 1] in ",])":
            last -= 1
        return (
            unicodedata.normalize("NFKC", before[-36:]),
            unicodedata.normalize("NFKC", after[:28]),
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
                # A source font can expose a final ligature as two letters
                # but give the second one the origin of the comma after it.
                # Require the exact overprint, not a wider annotation box.
                if end + 1 < len(positions):
                    j, right, ink = positions[end]
                    k, following, _ = positions[end + 1]
                    if (
                        ink
                        and ink == positions[end - 1][2]
                        and raw[j].isalpha()
                        and raw[k] in ",;:.)"
                        and abs(right[0] - following[0]) < 0.01
                        and right[0] < rect.x1
                    ):
                        end += 1
                colors = {c for _, _, c in positions[first:end] if c}
                # Keep the printed spelling for literal URL checks. Only
                # citation labels tolerate changes to spacing and punctuation.
                label = raw[positions[first][0] : positions[end - 1][0] + 1]
                best = (label, colors, self._edges(index, first, end))
        return best

    def _imprint(self, rect):
        """Identify all intersected glyphs, including partial ones, in their original lines."""
        return [
            ((raw, index, color), (x - self.clip.x0, y, right - self.clip.x0, bottom))
            for _, raw, positions, line in self.lines
            if line.intersects(rect)
            for index, (x, y, right, bottom), color in positions
            if x < rect.x1 and right > rect.x0 and y < rect.y1 and bottom > rect.y0
        ]

    def retained_jump(self, target, rect, original: "PageSearch") -> Anchor | None:
        """Preserve a clipped or symbol-only internal annotation on unchanged print."""
        dx = self.clip.x0 - original.clip.x0
        area = rect + (dx, 0, dx, 0)
        if rect not in original.clip or area not in self.clip:
            return None
        before = original._imprint(rect)
        if not any(color for (_, _, color), _ in before):
            return None
        after = self._imprint(area)
        if len(after) != len(before):
            return None
        for (glyph, box), (other, moved) in zip(before, after, strict=True):
            if glyph != other or not _same_position(box, moved):
                return None
        return Anchor(target, rect, {(tuple(area),)}, False, 0)

    def label_at(self, rect, label: str):
        """Prove one whole coloured row inside the original click area."""
        lines = [
            (raw, positions)
            for _, raw, positions, line in self.lines
            if line.intersects(rect)
            and any(_rect_overlap_fraction(box, rect) >= 0.5 for _, box, _ in positions)
        ]
        if len(lines) != 1:
            return None
        raw, positions = lines[0]
        prefix, sep, rest = raw.strip().partition(label)
        prefix = prefix.strip()
        if not sep or rest or (prefix and prefix not in LIST_GLYPHS):
            return None
        start = raw.index(label)
        glyphs = [(box, ink) for i, box, ink in positions if i >= start]
        color = glyphs[0][1]
        if not color or any(
            ink != color or _rect_overlap_fraction(box, rect) < 0.95 for box, ink in glyphs
        ):
            return None
        box = pymupdf.Rect()
        for glyph, _ in glyphs:
            box |= glyph
        return prefix, color, box & rect

    def _occurrences(self, label: str):
        """One clickable area per printed line, with the original word boundary at a wrap."""
        words = [_compact(word) for word in label.split()]
        needle = "".join(words)
        breaks = list(accumulate(map(len, words[:-1])))
        # PDF extraction may insert a space immediately before a
        # separately painted combining accent. Reflow can put the
        # physical break immediately after that same mark.
        breaks.extend(
            i + 1
            for i in list(breaks)
            if i + 1 < len(needle) and unicodedata.combining(needle[i]) and needle[i + 1].isalpha()
        )
        for index, (text, _, _, box) in enumerate(self.lines):
            start = 0
            while (at := text.find(needle, start)) >= 0:
                start = at + len(needle)
                yield ((index, at, start),)
            if not breaks or index + 1 == len(self.lines):
                continue
            following, _, _, other = self.lines[index + 1]
            if _continues(box, other):
                for i in breaks:
                    if text.endswith(needle[:i]) and following.startswith(needle[i:]):
                        yield ((index, len(text) - i, len(text)), (index + 1, 0, len(needle) - i))

    def _matches(self, label: str, *, group: str = "", reference: bool = False):
        needle = _compact(label)
        if not needle or not any(c.isalnum() for c in needle):
            return {}
        cache_key = (label, group, reference)
        if cache_key in self.cache:
            return self.cache[cache_key]
        hits = {}
        for spans in self._occurrences(label):
            index, at, stop = spans[0]
            final, begin, end = spans[-1]
            _, raw, pos, _ = self.lines[index]
            last_text, tail, last_pos, _ = self.lines[final]
            if (
                reference
                and at == 0
                and last_text[end : end + 1] in {"", ":", "."}
                and not re.fullmatch(_IDENTIFIER, needle)
            ):
                continue
            first, last = pos[at][0], last_pos[end - 1][0] + 1
            edges = self._edges(index, at, stop)
            if index != final:
                last += len(raw) + 1
                raw += " " + tail
                edges = (edges[0], self._edges(final, begin, end)[1], "")
            if (not group or edges[2] != group) and _embedded(raw, first, last):
                # Only the left edge may touch a confirmed reference noun.
                if not (
                    reference
                    and _referrer(needle, *edges[:2])
                    and not _embedded(raw[first:], 0, last - first)
                ):
                    continue
            boxes = []
            colors = set()
            for row, start, stop in spans:
                box = pymupdf.Rect()
                for _, bounds, ink in self.lines[row][2][start:stop]:
                    box.include_rect(bounds)
                    if ink:
                        colors.add(ink)
                boxes.append(tuple(box))
            if reference and colors:
                # A uniformly colored caption is not evidence that its number
                # was a link. Only the identifier may provide the color cue.
                if at:
                    colors.discard(pos[at - 1][2])
                if end < len(last_pos):
                    colors.discard(last_pos[end][2])
            hits[tuple(boxes)] = colors, edges
        self.cache[cache_key] = hits
        return hits

    @cached_property
    def _words(self):
        return self.page.get_textpage(
            clip=self.clip, flags=pymupdf.TEXTFLAGS_WORDS, matrix=self.rotation
        ).extractWORDS()

    @cached_property
    def _contents(self):
        if sum(text.count(".") for text, *_ in self.lines) < 9:
            return []
        return list(contents_rows(self._words))

    def contents_link(self, target, rect, original: "PageSearch") -> Anchor | None:
        """An internal link on a translated title needs both fixed ends of its row."""
        for label, title, page in original._contents:
            if (
                abs(rect.x0 - label[0]) > 2
                or abs(rect.x1 - title[-1][2]) > (page[3] - page[1]) / 2
                or not rect.y0 < (page[1] + page[3]) / 2 < rect.y1
            ):
                continue
            dx = self.clip.x0
            row = [
                w
                for w in self._words
                if page[1] < (w[1] + w[3]) / 2 < page[3]
                and label[0] <= (w[0] + w[2]) / 2 - dx <= page[2]
                and w[4] != "."
            ]
            row.sort(key=lambda w: w[0])
            if (
                len(row) < 3
                or row[0][4] != label[4]
                or row[-1][4] != page[4]
                or abs(row[0][0] - dx - label[0]) > 1
                or abs(row[-1][2] - dx - page[2]) > 1
                or not any(c.isalpha() for w in row[1:-1] for c in w[4])
            ):
                break
            box = (row[0][0], page[1], row[-2][2], page[3])
            return Anchor(target, rect, {(box,)}, False, len(title))
        return None

    def note(self, target, rect, original: "PageSearch") -> Anchor | None:
        """A footnote marker cannot be reassigned to an ordinary number."""
        for label, boxes in original.superscripts.items():
            if any(_rect_overlap_fraction(box, rect) >= 0.5 for box in boxes):
                matches = {(box,) for box in self.superscripts.get(label, ())}
                if not matches and self.wrapped_notes:
                    _, colors, _ = original.source_anchor(rect)
                    for color in colors:
                        matches.update((b,) for b in self.wrapped_notes.get((label, color), ()))
                return Anchor(target, rect, matches, False, len(label))
        return None

    def anchor(
        self, target: dict, rect, label: str, colors: set[int], context: tuple[str, str, str]
    ) -> Anchor:
        original = label.strip()
        label = _compact(original)
        reduced = label.strip(".,;:)]}([{")
        weak = False
        matches = set()
        internal = "uri" not in target
        localized = _translated_refs(original, reduced) if internal else ()
        evidence = _evidence(*context[:2])
        kind = _referrer(reduced, *context[:2]) if internal else ""
        group = context[2] if internal else ""
        year = _following_year(context[1]) if internal and any(c.isalpha() for c in label) else ""
        appendices = set()
        equations = {}
        for spelling in dict.fromkeys((original if internal else label, reduced, *localized)):
            ranked = {}
            for box, (ink, edges) in self._matches(
                spelling, group=group, reference=bool(kind) or spelling in localized
            ).items():
                # Compare the noun or author before using color or distance.
                # Reflow can swap the order of two different references to "3".
                if year and _following_year(edges[1]) != year:
                    continue
                if kind or localized:
                    found = _referrer(reduced, *edges[:2], colored=bool(colors & ink))
                    if not kind or found == kind:
                        matches.add(box)
                    elif (
                        kind.startswith("(")
                        and (not found or found.startswith("("))
                        and colors & ink
                        and edges[0].rstrip().endswith("(")
                        and edges[1].lstrip().startswith(")")
                    ):
                        # Word order can move an operand away from the
                        # equation number. Keep as weak evidence only a
                        # unique coloured callout within the same clause.
                        clause = re.split(r"[.,;:()，。；：]", edges[0].rstrip()[:-1])[-1]
                        equations[box] = bool(
                            re.search(
                                rf"(?<![A-Za-z0-9]){re.escape(kind[1:-1])}(?![A-Za-z0-9])", clause
                            )
                        )
                    elif (
                        kind == "节"
                        and found == "附录"
                        and re.fullmatch(r"[A-Z](?:\.\d+)*", reduced)
                    ):
                        appendices.add(box)
                    continue
                shared = max(
                    len(commonprefix(pair))
                    for pair in zip(evidence, _evidence(*edges[:2]), strict=True)
                )
                colored = bool(colors & ink)
                if (
                    colors
                    and not colored
                    and not year
                    and shared < 4
                    and len(re.sub("[^a-zA-Z]", "", spelling)) < 5
                ):
                    continue
                matched = bool(group and group == edges[2])
                ranked[box] = (matched, shared if shared >= 4 and not matched else 0, colored)
            if ranked:
                best = max(ranked.values())
                # PDF rectangles often include only the digits. The same complete
                # bracket group on both sides identifies a citation across line wraps.
                matched_group = best[0]
                weak = (
                    internal
                    and not matched_group
                    and _anchor_is_weak(label, reduced=label != _compact(spelling))
                )
                matches = {box for box, score in ranked.items() if score == best}
                break
        # Only accept a single localized appendix when no literal section
        # survived. Multiple plausible anchors remain an explicit review.
        if not matches and len(appendices) == 1:
            matches = appendices
        if not matches and len(equations) == 1 and all(equations.values()):
            matches = set(equations)
            weak = True
        # A joined annotation can span two rectangles. Looking up only
        # the first one at a page break would lose part of the identity.
        anchor = Anchor(target, rect, matches, weak, len(label))
        if not matches and internal and identified_reference(original, context):
            anchor.reference = original, colors, context
        return anchor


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
    # With two equivalent callouts the nearest occurrence may be
    # the other one's only valid match after a line wrap. Prefer the
    # more constrained anchor within each specificity class.
    choices = Counter(index for _, _, _, index, _ in candidates)
    result = {}
    for _, _, _, index, boxes in sorted(
        candidates, key=lambda c: (c[0], c[1], choices[c[3]], c[2])
    ):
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
