"""Normalize rich text and enforce style tag fidelity."""

import re
from collections import Counter
from html.parser import HTMLParser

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
