"""Short semantic cues for masked scientific values, without embedding arbitrary paper text."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable

from scisvc.protection import MEASUREMENT
from scisvc.text_shape import ENGINE_PLACEHOLDER_PATTERN, MARKER_PATTERN, RICH_TAG_PATTERN

_YEAR = re.compile(r"(?:19|20)\d{2}[a-z]?")
_PERCENT = re.compile(r"[+−-]?\d+(?:\.\d+)?[%‰]")
_RATIO = re.compile(r"\d{1,3}/\d{1,3}")


_INLINE = re.compile(
    rf"</style>\s*{ENGINE_PLACEHOLDER_PATTERN.pattern}\s*<style\s+id=['\"]\d+['\"]>",
    re.IGNORECASE,
)


def _format_boundary(value: str) -> bool:
    """A marker can close a run, hold a formula, then open the next run."""
    depth = 0
    for tag in RICH_TAG_PATTERN.findall(value):
        depth += -1 if tag.startswith("</") else 1
        if depth < 0:
            return True
    return depth != 0


def marker_guidance(groups: Iterable[dict[str, str]]) -> str:
    """Only generated marker names and a closed set of categories enter the role prompt."""
    kinds: dict[str, list[str]] = defaultdict(list)
    boundaries: list[str] = []
    for markers in groups:
        ordered: list[str] = []
        for token, value in markers.items():
            if not MARKER_PATTERN.fullmatch(token):
                continue
            value = value.strip()
            if _YEAR.fullmatch(value):
                kinds["year-shaped value (an event year after its name, not a count)"].append(token)
            elif _PERCENT.fullmatch(value):
                kinds["percentage or rate, including its unit"].append(token)
            elif _RATIO.fullmatch(value):
                kinds["fraction or split ratio"].append(token)
            elif ENGINE_PLACEHOLDER_PATTERN.fullmatch(value) or _INLINE.fullmatch(value):
                # A complete expression between two styles is movable.
                # Ordering it like a tag can exchange the variables when
                # Chinese reverses the order of two noun phrases.
                kinds[
                    "inline expressions (move each with its referent when reordering clauses)"
                ].append(token)
            else:
                if MEASUREMENT.fullmatch(RICH_TAG_PATTERN.sub("", value)):
                    kinds["measured results with a parenthetical value or uncertainty"].append(
                        token
                    )
                if _format_boundary(value):
                    ordered.append(token)
        if len(ordered) > 1:
            boundaries.append(" ".join(ordered))
    hints: list[str] = []
    if kinds:
        hints.append(
            "Protected value types. Preserve each marker once. "
            + " ".join(f"{name}: {' '.join(tokens)}." for name, tokens in kinds.items())
        )
    if boundaries:
        hints.append(
            "These markers are linked formatting boundaries, some also containing a value. "
            "Keep them in this exact order within each row. Rephrase the Chinese around them "
            "to keep each variable with its referent. If the last boundary ends the source, "
            "end the translation at that boundary. Sequences: " + " / ".join(boundaries) + "."
        )
    return "".join("\n" + hint for hint in hints)
