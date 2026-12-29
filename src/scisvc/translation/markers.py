"""Normalize adjacent style markers and reconcile repeated literal values."""

import re
import unicodedata

from scisvc.text_shape import MARKER_PATTERN, RICH_TAG_PATTERN


def _literal_variants(plain: str) -> list[str]:
    """Spellings of a protected value the model may write literally.

    The copy may drop the hyphen ("ResNet50" for "ResNet-50"), space
    it ("ResNet 50"), or carry a multiplier suffix ("4x" for the
    protected "4"). Longest first so a suffixed copy is consumed
    whole instead of leaving its suffix behind.
    """
    variants = {plain, plain.replace("-", ""), plain.replace("-", " ")}
    if plain.isdigit():
        variants.update(f"{plain}{suffix}" for suffix in "xX×")
    return sorted((variant for variant in variants if variant), key=len, reverse=True)


def _drop_literal_marker_duplicates(
    candidate: str, markers: dict[str, str], protected_source: str = ""
) -> str:
    """Remove literal copies glued directly to their own marker.

    A copy immediately beside its marker, or parenthesised around it
    ("ResNet-50[[V1]]", "[[V1]]（ResNet-50）", "第[[V1]]4 页"), occupies the
    same slot the marker restores, so removing it cannot change what
    the sentence says. A copy anywhere else is a different matter:
    it may carry its own semantic role ("训练[[V1]]，即 ResNet-50 的四倍
    模型"), and deleting it to satisfy a count check leaves a
    dangling fragment while the gate passes. Distant copies are
    therefore left in place for the identifier/numeric gate to
    reject and the bounded repair to remove semantically (see
    _duplicated_literals). A literal is removed only when the
    protected source itself contains no unprotected copy of it, so
    genuinely unprotected text is never touched.
    """
    for marker, original in markers.items():
        plain = original.strip()
        if not plain or "<" in plain or marker not in candidate:
            continue
        if protected_source and plain in protected_source:
            continue
        # The delimiter can be copied along with a leading label.
        # Require both the original delimiter and an adjacent exact
        # repeat, so labels at different positions stay independent.
        if re.match(rf"{re.escape(marker)}\s*[:：]", protected_source.lstrip()):
            candidate = re.sub(
                rf"^(\s*){re.escape(marker)}\s*[:：]\s*{re.escape(plain)}\s*([:：])",
                rf"\g<1>{marker}\g<2>",
                candidate,
            )
        for variant in _literal_variants(plain):
            if variant in protected_source:
                continue
            # Parenthesised copies first, so no unbalanced bracket remains.
            for pattern in (
                f"{marker}（{variant}）",
                f"{marker}({variant})",
                f"{variant}（{marker}）",
                f"{variant}({marker})",
            ):
                candidate = candidate.replace(pattern, marker)
            escaped = re.escape(variant)
            candidate = re.sub(
                rf"(?<![A-Za-z0-9_]){escaped} ?{re.escape(marker)}",
                marker,
                candidate,
            )
            candidate = re.sub(
                rf"{re.escape(marker)} ?{escaped}(?![A-Za-z0-9_])",
                marker,
                candidate,
            )
    return candidate


def _duplicated_literals(
    candidate: str, markers: dict[str, str], protected_source: str = ""
) -> list[str]:
    """Literal copies of protected values remaining in the candidate.

    After adjacent copies are dropped, any remaining standalone copy
    is one the model placed at its own position. Naming these in the
    repair request lets the model remove them by rewriting the
    sentence, instead of the service deleting text until a count
    check passes. Values the source itself shows unprotected are
    real text and are never named.
    """
    found: list[str] = []
    for marker, original in markers.items():
        plain = original.strip()
        if not plain or "<" in plain or marker not in candidate:
            continue
        if protected_source and plain in protected_source:
            continue
        for variant in _literal_variants(plain):
            if variant in protected_source or variant in found:
                continue
            if re.search(
                rf"(?<![A-Za-z0-9_]){re.escape(variant)}(?![A-Za-z0-9_])",
                candidate,
            ):
                found.append(variant)
    return found


def _space_glued_markers(candidate: str, protected_source: str, markers: dict[str, str]) -> str:
    """Restore source separation the model dropped around a marker.

    When the source separates a protected value from its neighbour with
    a space ("L2 of[[V1]]" style runs aside, the value and the word
    before it are distinct), a candidate that glues them ("L2of0.01"
    after restoration) has lost layout separation, not content. The
    space is restored deterministically from the source layout instead
    of failing the paragraph and spending a repair request on it.
    Gluing to a Han character is normal Chinese typesetting and is
    left alone; only ASCII word characters and adjacent markers count.
    """
    separated: dict[str, tuple[bool, bool]] = {}
    for marker in markers:
        index = protected_source.find(marker)
        if index < 0:
            continue
        before = protected_source[:index]
        after = protected_source[index + len(marker) :]
        separated[marker] = (
            bool(re.search(r"(?:[A-Za-z0-9]|\]\])\s+$", before)),
            bool(re.match(r"\s+(?:[A-Za-z0-9]|\[\[)", after)),
        )
    if not any(left or right for left, right in separated.values()):
        return candidate
    rebuilt: list[str] = []
    cursor = 0
    for match in MARKER_PATTERN.finditer(candidate):
        marker = match.group()
        if marker not in separated:
            continue
        left_separated, right_separated = separated[marker]
        segment = candidate[cursor : match.start()]
        if (
            left_separated
            and segment
            and (segment[-1].isascii() and segment[-1].isalnum() or segment.endswith("]]"))
        ):
            segment += " "
        rebuilt.append(segment)
        rebuilt.append(marker)
        cursor = match.end()
        following = candidate[cursor : cursor + 1]
        if (
            right_separated
            and following
            and (
                following.isascii()
                and following.isalnum()
                or candidate.startswith("[[", match.end())
            )
        ):
            rebuilt.append(" ")
    rebuilt.append(candidate[cursor:])
    return "".join(rebuilt)


def restore_spelled_acronyms(
    candidate: str, source: str, missing: dict[str, str], markers: dict[str, str]
) -> str | None:
    """Rebind literal acronyms in place without changing any translated words."""
    for token, word in missing.items():
        if (
            not re.fullmatch(r"[A-Z]{2,}", word)
            or word in source
            or sum(word in value for value in markers.values()) != 1
        ):
            return None
        # No partial match inside a different ID, literal or marker.
        pattern = rf"(?<![A-Za-z0-9_\[]){word}(?![A-Za-z0-9_\]])"
        candidate, count = re.subn(pattern, token, candidate)
        if count != 1:
            return None
    return candidate


def restore_boundary_styles(candidate: str, source: str, missing: dict[str, str]) -> str | None:
    """Only pure layout at a known endpoint has a predetermined position."""
    if not candidate.strip():
        return None
    for token, tag in missing.items():
        if (
            source.startswith(token)
            and tag.startswith("<style ")
            and RICH_TAG_PATTERN.fullmatch(tag)
        ):
            candidate = token + candidate
        elif source.endswith(token) and tag == "</style>":
            candidate += token
        else:
            return None
    return candidate


def preserves_marker_positions(candidate: str, repaired: str, missing: dict[str, str]) -> bool:
    """Undo just the insertions. Any existing value must stay at its original referent."""
    visible = MARKER_PATTERN.sub(" ", candidate)

    def undo(match: re.Match) -> str:
        value = missing.get(match[0])
        if value is None:
            return match[0]
        # A literal spelling may become its marker at the same position.
        return value if value in visible else ""

    def surface(text: str) -> str:
        # A CJK sentence stop and a terminal period are equivalent.
        # Keep decimal points, signs, superscripts and operators intact.
        text = text.rstrip()
        if text.endswith("。"):
            text = text[:-1] + "."
        return "".join(
            unicodedata.normalize("NFKC", ch) if unicodedata.category(ch).startswith("P") else ch
            for ch in text
            if not ch.isspace()
        )

    return surface(candidate) == surface(MARKER_PATTERN.sub(undo, repaired))
