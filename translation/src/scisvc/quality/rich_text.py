"""Normalize rich text and enforce style tag fidelity."""

import re
from collections import Counter
from html.parser import HTMLParser
from itertools import pairwise

from scisvc.errors import ServiceError
from scisvc.protection import precedes_quantity
from scisvc.text_normalization import ends_with_quantity, without_engine_apparatus
from scisvc.text_shape import ENGINE_PLACEHOLDER_PATTERN, PAIRED_TAG_PATTERN, RICH_TAG_PATTERN


def visible_prose(text: str) -> str:
    """Strip formula markers before resolving decimal and word boundaries in styled runs."""
    return flatten_rich_text(without_engine_apparatus(text))


def flatten_rich_text(text: str) -> str:
    """Visible text of rich-tagged content, respecting run boundaries.

    A style-run boundary is a layout boundary, not always a character
    boundary. Fragments of one token join directly ("88<style>.</style>55%",
    "ELBO<style>3</style>", a word split across fonts), but two values
    that merely sit in adjacent runs -- a table-of-contents page number
    followed by the next section number, "6</style><style>2.1" -- are
    separate values in the rendered page and must not flatten into the
    invented value 62.1. Joining every fragment unconditionally made
    numeric validation read layout glue as content on the source side
    while the translation, whose leaders or spacing differ, read as
    different values again; both sides now flatten by the same
    boundary rules.
    """
    segments = RICH_TAG_PATTERN.split(text)
    flattened = segments[0]
    for segment in segments[1:]:
        if not flattened or not segment or flattened[-1].isspace() or segment[0].isspace():
            flattened += segment
            continue
        flattened += segment if _boundary_joins(flattened, segment) else f" {segment}"
    return flattened


def _boundary_joins(visible_before: str, segment: str) -> bool:
    """Whether two style runs are fragments of one token.

    Latin word and identifier fragments join; a Han character next to
    a digit across runs is a title next to its section or page number,
    which the rendered page separates.
    """
    left, right = visible_before[-1], segment[0]
    if right.isalpha() and ends_with_quantity(visible_before):
        return False
    if right.isdigit() and precedes_quantity(visible_before):
        return False
    # A numbered instruction after sentence punctuation starts a new token.
    if left in ".," and re.match(r"\d+[:：](?:\s|$)", segment):
        return False
    return (
        (left.isascii() and left.isalpha() and right.isascii() and right.isalpha())
        or (left.isascii() and left.isalpha() and right.isdigit())
        or (left.isdigit() and right in ".," and (len(segment) == 1 or segment[1].isdigit()))
        or (
            left in ".,"
            and right.isdigit()
            and len(visible_before) > 1
            and visible_before[-2].isdigit()
        )
        or (left.isdigit() and right in "%‰")
        or (left in "+-−" and right.isdigit())
        or (left in "-/" and right.isalnum())
        or right in "，。；：、,.!?;:%)]}」』"
        or left in "([{「『"
    )


def space_rich_boundaries(text: str) -> str:
    """Restore the separation a style-run boundary renders as.

    BabelDOC reflows a paragraph as continuous text, so adjacent runs
    that were separate lines or columns (a contents page number and
    the next section number) render glued together ("62.1") unless
    the boundary carries the space the layout implied. The space
    goes before the tag, between runs: a space inside the next run
    is stripped by its typesetting. Token fragments keep joining
    directly.
    """
    parts = RICH_TAG_PATTERN.split(text)
    tags = RICH_TAG_PATTERN.findall(text)
    rebuilt = parts[0]
    visible = parts[0]
    for tag, segment in zip(tags, parts[1:], strict=True):
        if (
            visible
            and segment
            and not visible[-1].isspace()
            and not segment[0].isspace()
            and not _boundary_joins(visible, segment)
        ):
            rebuilt += f" {tag}{segment}"
            visible += f" {segment}"
        else:
            rebuilt += f"{tag}{segment}"
            visible += segment
    return rebuilt


def _rich_tags_balanced(text: str) -> bool:
    stack: list[str] = []
    start = 0
    for match in PAIRED_TAG_PATTERN.finditer(text):
        token = match.group(0)
        name = match.group(1).casefold()
        # The PDF renderer parses style and formula runs as siblings.
        # A slot inside a style is swallowed even if its count is correct.
        if (
            stack
            and stack[-1] == "style"
            and (
                not token.startswith("</")
                or ENGINE_PLACEHOLDER_PATTERN.search(text, start, match.start())
            )
        ):
            return False
        start = match.end()
        if token.startswith("</"):
            if not stack or stack.pop() != name:
                return False
        elif not token.endswith("/>"):
            stack.append(name)
    return not stack


_FENCES = str.maketrans("（）［］【】", "()[][]")
_ASIDE = re.compile(r"[(\[]([^()\[\]\r\n。！？；，、：,;.:!?]+)[)\]]")


def enclosed_phrases(text: str):
    """Yield simple matching parentheses or brackets without crossing a clause."""
    # One code point per delimiter keeps the original string offsets valid.
    for region in _ASIDE.finditer(text.translate(_FENCES)):
        if region[0][0] + region[0][-1] in ("()", "[]"):
            yield region


def _enclosed_styles(text: str):
    """Index single-run, single-formula phrases by their printed boundaries."""
    for region in enclosed_phrases(text):
        body = region[1]
        tags = RICH_TAG_PATTERN.findall(body)
        glyphs = ENGINE_PLACEHOLDER_PATTERN.findall(body)
        if len(tags) != 2 or len(glyphs) != 1 or "</style>" not in tags:
            continue
        tags.remove("</style>")
        if tags[0].startswith("<style ") and not re.search(r"[<>]", RICH_TAG_PATTERN.sub("", body)):
            yield (region[0][0], tags[0], glyphs[0]), region.span(1)


def _enclosed_edge(source: str, translated: str) -> str:
    """Keep a formula outside its adjacent style if a phrase reverses order."""
    originals = dict(_enclosed_styles(source))
    if not originals:
        return translated
    parts = []
    cursor = 0
    for key, (start, end) in _enclosed_styles(translated):
        if key not in originals:
            continue
        _, opening, slot = key
        if any(s.count(v) != 1 for s in (source, translated) for v in (opening, slot)):
            continue
        a, b = originals[key]
        before, after = source[a:b].strip(), translated[start:end]
        close = "</style>"
        if after.index(opening) < after.index(close):
            continue
        # Move just the displaced edge to the corresponding fence. The
        # expression, text, punctuation and order of ink never change.
        if before.endswith(close + slot) and close + slot in after:
            if not after.partition(opening)[2].strip():
                continue
            fixed = after.replace(close, "") + close
        elif before.startswith(slot + opening) and slot + opening in after:
            if not after.partition(close)[0].strip():
                continue
            fixed = opening + after.replace(opening, "")
        else:
            continue
        # Each phrase is disjoint. Check the complete result once, since a
        # second unmatched edge would invalidate a partial reconstruction.
        parts.extend((translated[cursor:start], fixed))
        cursor = end
    if not parts:
        return translated
    adjusted = "".join([*parts, translated[cursor:]])
    return adjusted if _rich_tags_balanced(adjusted) else translated


def fit_formula_styles(source: str, translated: str) -> str:
    """Move only the edge of a style run that a reordered formula crossed.

    A bare expression must be a sibling, never a child, of a PDF style.
    Preserve all ink in the model's order. Require the same exposed slots
    as in the source, or an intact sequence of style-to-style formula
    transitions. Interior styling, citations and clause boundaries stay put.
    """
    if "</style>" not in translated or not ENGINE_PLACEHOLDER_PATTERN.search(translated):
        return translated
    if _rich_tags_balanced(translated):
        return translated
    if (
        Counter(ENGINE_PLACEHOLDER_PATTERN.findall(source))
        == Counter(ENGINE_PLACEHOLDER_PATTERN.findall(translated))
        and Counter(RICH_TAG_PATTERN.findall(source))
        == Counter(RICH_TAG_PATTERN.findall(translated))
        and _rich_tags_balanced(source)
    ):
        enclosed = _enclosed_edge(source, translated)
        if enclosed != translated:
            return enclosed

    tags = list(RICH_TAG_PATTERN.finditer(translated))
    if len(tags) < 2:
        return translated
    start, end = tags[0], tags[-1]
    if start[0].startswith("<style ") and tags[1][0] == "</style>":
        slots = list(ENGINE_PLACEHOLDER_PATTERN.finditer(translated, start.end(), tags[1].start()))
        head, boundary, _ = source.partition(start[0])
        if (
            slots
            and boundary
            and "<" not in head
            and Counter(ENGINE_PLACEHOLDER_PATTERN.findall(head))
            == Counter(ENGINE_PLACEHOLDER_PATTERN.findall(translated[: tags[1].start()]))
        ):
            cut = slots[-1].end()
            return _shift_edge(translated, start, cut)

    def transitions(items: list[re.Match]) -> bool:
        """Closed runs, mathematical glyphs and their following runs stay together."""
        return (
            bool(items)
            and len(items) % 2 == 0
            and all(
                close[0] == "</style>"
                and opening[0].startswith("<style ")
                and ENGINE_PLACEHOLDER_PATTERN.fullmatch(translated[close.end() : opening.start()])
                and translated[close.start() : opening.end()] in source
                for close, opening in zip(items[::2], items[1::2], strict=True)
            )
        )

    if start[0] == "</style>" and (edge := RICH_TAG_PATTERN.search(source)):
        # A translated condition can precede its subject. Keep all intact
        # style-to-style transitions, moving only the unmatched outer tag.
        subject = source[: edge.start()]
        if (
            edge[0].startswith("<style ")
            and source.count(edge[0]) == translated.count(edge[0]) == 1
            and Counter(ENGINE_PLACEHOLDER_PATTERN.findall(source))
            == Counter(ENGINE_PLACEHOLDER_PATTERN.findall(translated))
        ):
            for i, tag in enumerate(tags):
                if tag[0] != edge[0]:
                    continue
                prefix = translated[: tag.start()]
                if not transitions(tags[:i]) or re.search(r"[。！？；.!?;]", prefix):
                    break
                if not subject:
                    shifted = tag[0] + prefix + translated[tag.end() :]
                    if _rich_tags_balanced(shifted):
                        return shifted
                elif (
                    ENGINE_PLACEHOLDER_PATTERN.fullmatch(subject)
                    and prefix.endswith(subject)
                    and source.count(subject) == 1
                ):
                    # A bare subject formula leads the original paragraph.
                    # Close the last condition run *before* that glyph, so it
                    # remains a sibling rather than being swallowed as text.
                    return _shift_edge(translated, start, len(prefix) - len(subject))
                break
    if end[0].startswith("<style "):
        for i, (a, b) in enumerate(pairwise(tags)):
            if a[0] != "</style>" or b[0] != "</style>":
                continue
            if transitions(tags[i + 1 :]):
                return _shift_edge(translated, a, end.end())
            break
    return translated


def _shift_edge(text: str, tag: re.Match, cut: int) -> str:
    distance = text[tag.end() : cut]
    if re.search(r"[。！？；.!?;]", distance):
        return text
    adjusted = text[: tag.start()] + distance + tag[0] + text[cut:]
    return adjusted if _rich_tags_balanced(adjusted) else text


class _RichTagTokenParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tokens: list[tuple] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        normalized_attrs = tuple(
            sorted(attrs, key=lambda item: (item[0], item[1] is not None, item[1] or ""))
        )
        self.tokens.append(("start", tag.casefold(), normalized_attrs))

    def handle_endtag(self, tag: str) -> None:
        self.tokens.append(("end", tag.casefold()))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        normalized_attrs = tuple(
            sorted(attrs, key=lambda item: (item[0], item[1] is not None, item[1] or ""))
        )
        self.tokens.append(("empty", tag.casefold(), normalized_attrs))


def _validate_rich_tags(source: str, translated: str) -> None:
    def normalize(match: re.Match) -> tuple:
        parser = _RichTagTokenParser()
        try:
            parser.feed(match.group(0))
            parser.close()
        except Exception:
            return ("invalid", match.group(0))
        return parser.tokens[0] if len(parser.tokens) == 1 else ("invalid", match.group(0))

    source_tags = Counter(normalize(match) for match in PAIRED_TAG_PATTERN.finditer(source))
    translated_tags = Counter(normalize(match) for match in PAIRED_TAG_PATTERN.finditer(translated))
    if (source_tags or translated_tags) and (
        not _rich_tags_balanced(source)
        or not _rich_tags_balanced(translated)
        or (source_tags and source_tags != translated_tags)
    ):
        raise ServiceError(
            "PROTECTED_CONTENT_MISMATCH",
            "The translation damaged paired rich-text tags.",
            422,
            details={
                "source_tag_count": sum(source_tags.values()),
                "translated_tag_count": sum(translated_tags.values()),
                "translated_tags_balanced": _rich_tags_balanced(translated),
            },
        )
