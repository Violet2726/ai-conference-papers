"""Identity of numbered callouts in translated text and reflowed PDF links."""

import re
import unicodedata
from collections import Counter

from scisvc.vocabulary import REFERENCE_NAMES


def compact_label(label: str) -> str:
    return "".join(unicodedata.normalize("NFKC", label).replace("。", ".").split())


REFERENCE_NOUNS = {noun for aliases in REFERENCE_NAMES.values() for noun in aliases}
REFERENCE_ID = r"(?:[A-Z]|\d+)(?:\.\d+)*[a-z]?"


# References can enumerate several links under one noun. Resolve
# the elided noun in both languages using the same vocabulary as a
# standalone reference. A change of noun or sentence ends the list.
EN_NOUN = "|".join(sorted(REFERENCE_NAMES, key=len, reverse=True))
_ZH_NOUN = "|".join(sorted(REFERENCE_NOUNS, key=len, reverse=True))
_LIST_HEAD = re.compile(
    rf"(?P<noun>(?<![A-Za-z])(?i:{EN_NOUN})[sS]?\.?|{_ZH_NOUN})"
    rf"(?:\s*+(?:\(\s*+{REFERENCE_ID}\s*+\)|{REFERENCE_ID})\s*+"
    r"(?:(?:,\s*+)?\b(?i:and|or)\b|[、,和与及或])){1,8}\s*+\(?\s*$"
)


def _join_wraps(text: str) -> str:
    # A PDF line can break in the middle of the reference noun. Apply
    # this on both sides so a second, wrapped occurrence is not spare.
    return re.sub(r"(?<=[A-Za-z])-\s+(?=[a-z])", "", text)


def reference_noun(before: str, after: str, *, anchor: bool = False, colored: bool = False) -> str:
    """In link matching, ignore unlinked caption labels at the destination itself."""
    before = _join_wraps(before)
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
        if anchor and not match.start() and after.startswith(":"):
            return ""
        names = REFERENCE_NAMES.get(match[0].casefold().removesuffix("s"))
        return names[0] if names else ""
    prefix = compact_label(prefix)
    suffix = compact_label(after)
    for names in REFERENCE_NAMES.values():
        if prefix.endswith(names):
            # A Chinese caption usually starts with a label and stop, but a
            # sentence can wrap immediately before a colored cross-reference.
            if (
                anchor
                and prefix in names
                and (after.startswith(":") or (not colored and after.startswith(("。", "."))))
            ):
                return ""
            return names[0]
    # A proof heading may put its numbered statement before the noun.
    for names in REFERENCE_NAMES.values():
        if any(suffix.startswith((noun + "的证明", noun + "的重述")) for noun in names):
            return names[0]
    return ""


DISPLAY_KIND = r"\b(Table|Fig(?:ure)?\.?)"
_ORDINAL = r"[1-9][0-9]{0,3}(?!\d|[.,]\d|[%‰])"
_CALLOUT = re.compile(rf"{DISPLAY_KIND}\s+({_ORDINAL})(?![a-zA-Z_/-])")
_NUMBER = re.compile(rf"(?<![0-9.]){_ORDINAL}")


def display_label(kind: str) -> str:
    return REFERENCE_NAMES[kind.casefold().rstrip(".")][0]


def missing_callouts(source: str, translated: str) -> int:
    """Require an explicit printed figure or table number to keep its owner.

    Never infer a source obligation from a bare quantity after a comma.
    In translation a shared noun may govern a whole list in a different order.
    """
    needed = Counter((display_label(kind), n) for kind, n in _CALLOUT.findall(_join_wraps(source)))
    if not needed:
        return 0
    numbers = {n for _, n in needed}
    for match in _NUMBER.finditer(translated):
        if match[0] in numbers:
            before = translated[max(0, match.start() - 160) : match.start()]
            after = translated[match.end() : match.end() + 32]
            pair = reference_noun(before, after), match[0]
            if needed[pair]:
                needed[pair] -= 1
    return needed.total()
