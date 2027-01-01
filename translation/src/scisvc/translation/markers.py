"""Normalize adjacent style markers and reconcile repeated literal values."""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise

from scisvc.literals import specimen
from scisvc.protection import ACRONYM
from scisvc.quality.changes import shared_gain_clauses
from scisvc.quality.results import misplaced_results
from scisvc.quality.rich_text import enclosed_phrases
from scisvc.text_shape import (
    CAPTION_PREFIX,
    ENGINE_PLACEHOLDER_PATTERN,
    IDENTIFIER_WITH_DIGIT_PATTERN,
    INTEGER_CALL,
    MARKER_PATTERN,
    RICH_TAG_PATTERN,
    UNCLOSED_MARKER,
)
from scisvc.translation.roles import readings


@dataclass(slots=True, frozen=True)
class Prose:
    text: str
    markers: dict[str, str]
    left: str = ""
    right: str = ""

    def wrap(self, candidate: str) -> str:
        text = candidate.strip()
        # A split reply can begin a quotation *after* its last sentence.
        # Never carry that new opener into the next independently translated
        # piece. Leave real quoted examples and closing punctuation alone.
        if (
            self.text.rstrip().endswith((".", "!", "?", "。", "！", "？"))
            and text.endswith(("。“", "！“", "？“"))
            and text.count("“") == 1
            and not any(mark in self.text for mark in ('"', "“", "”"))
        ):
            text = text[:-1]
        return self.left + text + self.right if text else ""


_STYLE_EDGE = re.compile(r"""(?:</style>|<style id=['"]\d+['"]>)+""")
_REFERENCE_EN = re.compile(rf"\b(Table|Fig(?:ure)?\.?)\s*({MARKER_PATTERN.pattern})")


def _caption_start(body: str, markers: dict[str, str]) -> tuple[str, str] | None:
    # The layout detector can exchange table and figure classes. Read the
    # noun from the complete printed locator, never from the predicted class.
    head = _REFERENCE_EN.match(body)
    if not head or not (stop := re.match(r"([.:])\s+", body[head.end() :])):
        return None
    kind, token = head.groups()
    if not CAPTION_PREFIX.fullmatch(f"{kind} {markers.get(token, '')}{stop[1]}"):
        return None
    label = "表" if kind == "Table" else "图"
    separator = "：" if stop[1] == ":" else ". "
    return label + " " + token + separator, body[head.end() + stop.end() :]


def model_prose(
    source: str, markers: dict[str, str], *, layout_label: str = "", fragment: bool = False
) -> Prose:
    """Keep deterministic layout outside the model. Check the full row after assembly.

    At a sentence cut an edge may switch between two paragraph runs.
    Keep those tags at the cut and check them again on the assembled row.
    """
    edges = list(MARKER_PATTERN.finditer(source))
    if not edges:
        return Prose(source, markers)
    left = edges[0][0] if edges[0].start() == 0 else ""
    right = edges[-1][0] if edges[-1].end() == len(source) else ""
    if not _STYLE_EDGE.fullmatch(markers.get(left, "")):
        left = ""
    if not _STYLE_EDGE.fullmatch(markers.get(right, "")):
        right = ""
    body = source.removeprefix(left)
    # Keep the complete label anchored, including a style run enclosing
    # just that label. Body values are still translated and checked in context.
    if layout_label in {"figure_caption", "table_caption", "table_footnote"} and (
        caption := _caption_start(body, markers)
    ):
        heading, body = caption
        if not re.search("[a-zA-Z]", MARKER_PATTERN.sub("", body)):
            return Prose(source, markers)
        if left and (edge := MARKER_PATTERN.match(body)) and markers.get(edge[0]) == "</style>":
            heading += edge[0]
            body = body[edge.end() :].lstrip()
            right = ""
        elif not left and not fragment:
            right = ""
        left += heading
    elif (not left or not right) and not fragment:
        return Prose(source, markers)
    body = body.removesuffix(right)
    if not (left or right) or not MARKER_PATTERN.sub("", body).strip():
        return Prose(source, markers)
    hidden = set(MARKER_PATTERN.findall(left + right))
    return Prose(body, {k: v for k, v in markers.items() if k not in hidden}, left, right)


def restore_marker_labels(candidate: str, markers: dict[str, str]) -> str:
    """The source-word prefix is a cue. The numeric ID still owns the value."""
    if not any("_" in token for token in markers):
        return candidate
    aliases = {}
    for token in markers:
        short = "[[" + token.rsplit("_", 1)[-1] if "_" in token else token
        aliases[short] = token if short not in aliases else short
    # Never relabel an explicit word. A duplicate, an unexpected ID, or a
    # renamed marker still fails the exact multiset check after this step.
    return MARKER_PATTERN.sub(lambda m: aliases.get(m[0], m[0]), candidate)


def resolve_acronym_copies(
    text: str,
    source: str,
    markers: dict[str, str],
    batch: dict[str, str] | None = None,
) -> str:
    """Recover explicit plural mentions represented by repeated acronym IDs.

    One batch can have several slots for the same name. Never borrow a
    slot: keep each owned ID once and expand only surplus uses to plain
    letters when the current source accounts for them exactly.
    """
    if not re.search(r"\b[A-Z]{2,}s\b", source):
        return text
    occurrences = Counter(MARKER_PATTERN.findall(text))
    expected = Counter(markers.keys())
    if expected - occurrences or not (extra := occurrences - expected):
        return text
    values = (batch or {}) | markers
    names = Counter()
    for token, count in extra.items():
        word = values.get(token, "")
        if not re.fullmatch("[A-Z]{2,}", word):
            return text
        names[word] += count
    for word, count in names.items():
        if count != len(re.findall(rf"(?<![\w/-]){word}s(?![\w/-])", source)):
            return text
        if any(v != word and word in v for v in markers.values()):
            return text
        if re.search(rf"(?<![A-Za-z0-9]){word}s?(?![A-Za-z0-9])", MARKER_PATTERN.sub("", text)):
            return text
        mentions = [m for m in MARKER_PATTERN.finditer(text) if values.get(m[0]) == word]
        if any(
            not re.search(r"[\u3400-\u9fff]", text[a.end() : b.start()])
            for a, b in pairwise(mentions)
        ):
            return text

    def expand(match):
        if expected[match[0]]:
            expected[match[0]] -= 1
            return match[0]
        return values[match[0]]

    return MARKER_PATTERN.sub(expand, text)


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


def _parenthesized_echo(text: str, token: str, literal: str, source: str) -> str:
    """Drop an adjacent duplicate without losing a source abbreviation's brackets."""
    if "(" not in text and "（" not in text:
        return text
    value, slot = re.escape(literal), re.escape(token)
    gap = r"[ \t\u00a0]*"
    wrapped = re.search(rf"\({gap}{slot}{gap}\)|（{gap}{slot}{gap}）", source)
    for left, right in (("（", "）"), ("(", ")")):
        if left not in text or right not in text:
            continue
        opening, closing = re.escape(left) + gap, gap + re.escape(right)
        bracketed_token = opening + slot + closing
        bracketed_value = opening + value + closing
        alternatives = [
            slot + gap + bracketed_value,
            rf"(?<![A-Za-z0-9_-]){value}{gap}{bracketed_token}",
        ]
        if wrapped:
            # Only the source can license the reverse order. An arbitrary
            # parenthesized quantity before the slot may be a separate term.
            alternatives.extend(
                (bracketed_value + gap + slot, rf"{bracketed_token}{gap}{value}(?![A-Za-z0-9_-])")
            )
        text = re.sub("|".join(alternatives), left + token + right if wrapped else token, text)
    return text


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
    # Models sometimes write the name in place, then append its ID
    # *after* the sentence. Both texts must have the same terminal
    # punctuation. Rebind only an exact, unique bare spelling.
    if protected_source and candidate.rstrip().endswith("]]"):
        end = re.search(r"([。！？])\s*(" + MARKER_PATTERN.pattern + r")\s*$", candidate)
        if end and protected_source.rstrip().endswith({"。": ".", "！": "!", "？": "?"}[end[1]]):
            token = end[2]
            word = markers.get(token, "")
            if (
                re.fullmatch(r"[A-Z]{2,}", word)
                and candidate.count(token) == protected_source.count(token) == 1
                and sum(value == word for value in markers.values()) == 1
            ):
                sentence = candidate[: end.start(2)].rstrip()
                rebound = restore_spelled_identifiers(
                    sentence, protected_source, {token: word}, markers
                )
                if rebound is not None:
                    candidate = rebound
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
            if variant in protected_source or variant not in candidate:
                continue
            # Parenthesised copies first, so no unbalanced bracket remains.
            candidate = _parenthesized_echo(candidate, marker, variant, protected_source)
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


_WRAPPED_MARKER = re.compile(rf"([（(])[ \t]*({MARKER_PATTERN.pattern})[ \t]*([）)])")


def unwrap_marker_echoes(candidate: str, source: str, markers: dict[str, str]) -> str:
    """Reject invented parentheses around an already wrapped citation or a style boundary."""

    def replace(match: re.Match) -> str:
        left, marker, right = match.groups()
        if (left, right) not in {("（", "）"), ("(", ")")} or marker not in markers:
            return match[0]
        before, found, after = source.partition(marker)
        if (
            not found
            or before.rstrip().endswith(("(", "（"))
            or after.lstrip().startswith((")", "）"))
        ):
            return match[0]
        value = markers[marker]
        visible = RICH_TAG_PATTERN.sub("", value).strip()
        if re.fullmatch(r"\([^()]+\)|（[^（）]+）", visible) or re.fullmatch(
            r"(?:</style>|<style id=['\"]\d+['\"]>)+", value
        ):
            return marker
        return match[0]

    return _WRAPPED_MARKER.sub(replace, candidate)


_REFERENCE_ZH = re.compile(
    rf"(^|[\s，。；：、(（,;:如见在于从由据按与和及或对看将]|参照)"
    rf"(图|表格?)(\s*)({MARKER_PATTERN.pattern})"
)


def _restore_reference_kind(candidate: str, source: str, markers: dict[str, str]) -> str:
    """Bind an explicit table or figure label to its own numbered slot."""
    if not ("图" in candidate or "表" in candidate) or not _REFERENCE_EN.search(source):
        return candidate
    labels: dict[str, tuple[str, str]] = {}
    kinds: dict[str, set[str]] = {}
    for kind, token in _REFERENCE_EN.findall(source):
        number = RICH_TAG_PATTERN.sub("", markers.get(token, "")).strip()
        if re.fullmatch(r"[1-9][0-9]{0,3}", number):
            label = "表" if kind == "Table" else "图"
            labels[token] = label, number
            kinds.setdefault(number, set()).add(label)

    def corrected(match: re.Match[str]) -> str:
        prefix, actual, gap, token = match.groups()
        if token not in labels:
            return match[0]
        label, number = labels[token]
        # With both Figure N and Table N, interchanged markers are also
        # possible. Do not guess which link or occurrence was intended.
        if actual.startswith(label) or len(kinds[number]) != 1:
            return match[0]
        return prefix + label + gap + token

    return _REFERENCE_ZH.sub(corrected, candidate)


def factor_comparison(source: str, candidate: str, markers: dict[str, str]) -> str:
    """Move a shared comparator before the list, preserving each measured gain."""
    clauses = shared_gain_clauses(source, candidate, markers)
    if not clauses:
        return candidate
    end = clauses[0].start()
    pieces = [candidate[:end], f"与 {clauses[0]['baseline']} 相比，"]
    for clause in clauses:
        context = clause[0].split("比", 1)[0].rstrip()
        metric = f"的 {clause['metric']} " if clause["metric"] else ""
        gain = clause["gain"].rstrip()
        if metric and clause["bound"]:
            gain = f"优势{clause['bound']} {clause['value']}{clause['suffix']}"
        pieces.extend((candidate[end : clause.start()], context, metric, gain))
        end = clause.end()
    return "".join(pieces) + candidate[end:]


def _close_markers(candidate: str, source: str, markers: dict[str, str]) -> str:
    """Repair a final bracket only when every complete ID is accounted for."""
    gaps = list(UNCLOSED_MARKER.finditer(candidate))
    if not gaps or UNCLOSED_MARKER.search(source):
        return candidate
    # The model can drop the last bracket or localize just that character.
    # Consume a localized bracket only if the damaged slots explain the
    # entire surplus. Preserve balanced prose like 【编号：[[V1]】.
    following = Counter(candidate[m.end() : m.end() + 1] for m in gaps)
    consume = {
        right
        for left, right in ("【】", "［］")
        if following[right]
        and right not in source
        and candidate.count(right) - candidate.count(left) == following[right]
    }
    parts = []
    pos = 0
    for gap in gaps:
        parts.append(candidate[pos : gap.end()] + "]")
        pos = gap.end() + (candidate[gap.end() : gap.end() + 1] in consume)
    closed = "".join(parts) + candidate[pos:]
    return (
        closed if Counter(MARKER_PATTERN.findall(closed)) == Counter(markers.keys()) else candidate
    )


def normalize_marker_context(candidate: str, source: str, markers: dict[str, str]) -> str:
    candidate = _close_markers(candidate, source, markers)
    candidate = _restore_reference_kind(candidate, source, markers)
    # Move only complete, plain slots. Never edit a word or numeral, move a
    # style boundary or infer the identity of a missing/duplicated marker.
    for match in misplaced_results(source, candidate, markers):
        if Counter(MARKER_PATTERN.findall(candidate)) != Counter(markers.keys()):
            break
        a, b = match.span("quantity")
        c, d = match.span("context")
        candidate = candidate[:a] + candidate[c:d] + candidate[b:c] + candidate[a:b] + candidate[d:]
    return _space_glued_markers(candidate, source, markers)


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


def _printed_symbol(
    candidate: str,
    source: str,
    token: str,
    markers: dict[str, str],
    formulas: dict[str, str],
) -> str | None:
    """Reattach a unique printed variable to its PDF glyph."""
    slot = RICH_TAG_PATTERN.sub("", markers[token]).strip()
    glyph = formulas.get(slot, "")
    if not ENGINE_PLACEHOLDER_PATTERN.fullmatch(slot) or len(glyph) != 1 or not glyph.isalpha():
        return None
    enclosed = re.search(r"\(\s*" + re.escape(token) + r"\s*\)", source)
    if not enclosed:
        # A bare Latin letter could be ordinary prose. For a free Greek
        # symbol require independent boundaries in both languages.
        if not unicodedata.name(glyph, "").startswith("GREEK ") or not re.search(
            rf"(?<!\S){re.escape(token)}(?=[.,;:?!]?(?:\s|$))", source
        ):
            return None
    # Never borrow a symbol from another occurrence, formula, or literal.
    if glyph in MARKER_PATTERN.sub("", source):
        return None
    for other, raw in markers.items():
        if other != token:
            visible = RICH_TAG_PATTERN.sub("", raw)
            if glyph in ENGINE_PLACEHOLDER_PATTERN.sub(lambda m: formulas.get(m[0], ""), visible):
                return None
    plain = MARKER_PATTERN.sub("", candidate)
    if plain.count(glyph) != 1:
        return None
    if enclosed:
        match = re.search(r"[（(]\s*(" + re.escape(glyph) + r")\s*[）)]", candidate)
    else:
        match = re.search(
            rf"(?:^|[\s\u3400-\u9fff，、。：；])({glyph})(?=$|[\s\u3400-\u9fff，、。：；！？])",
            candidate,
        )
    if not match:
        return None
    return candidate[: match.start(1)] + token + candidate[match.end(1) :]


def _printed_list_label(candidate, source, token, markers, formulas):
    """A copied list prefix is layout only at the same, proven line boundary."""
    if not source.startswith(token):
        return None
    # Use the very same printed cue as the prompt, including any styled
    # identifier. Never infer a number from item order or from prose.
    label = readings({token: markers[token]}, formulas).get(token, "")
    if not re.fullmatch(r"[•◦▪‣●](?:[A-Za-z0-9][A-Za-z0-9.-]{0,31})?", label):
        return None
    if not candidate.startswith(label) or candidate.count(label) != 1:
        return None
    rest, tail = source[len(token) :], candidate[len(label) :]
    if len(label) == 1:
        if not (rest[:1].isspace() and tail[:1].isspace()):
            return None
    elif not (rest.startswith(":") and tail.startswith((":", "："))):
        return None
    return token + tail


def _plain_identifier(word: str) -> bool:
    return bool(
        ACRONYM.fullmatch(word)
        and not word.endswith("-")
        or IDENTIFIER_WITH_DIGIT_PATTERN.fullmatch(word)
        or INTEGER_CALL.fullmatch(word)
    )


def restore_spelled_identifiers(
    candidate: str,
    source: str,
    missing: dict[str, str],
    markers: dict[str, str],
    *,
    formulas: dict[str, str] | None = None,
) -> str | None:
    """Rebind exact source spellings in place without changing visible content."""
    # A short styled heading can spell the same acronym as the body. Its
    # position before the original period and style switch disambiguates
    # the two copies. Do not use location alone to recover a missing value.
    lead = re.match(rf"({MARKER_PATTERN.pattern})\.\s*({MARKER_PATTERN.pattern})", source)
    if lead and lead[1] in missing and lead[2] in candidate:
        heading, switch = lead.groups()
        title = re.fullmatch(r"<style id=['\"]\d+['\"]>([A-Z]{2,})", missing[heading])
        if title and re.fullmatch(r"</style><style id=['\"]\d+['\"]>", markers.get(switch, "")):
            name = title[1]
            if re.match(rf"{name}[.。]\s*{re.escape(switch)}", candidate):
                remaining = {k: v for k, v in missing.items() if k != heading}
                rebound = heading + candidate[len(name) :]
                if not remaining:
                    return rebound
                if all(v == name for v in remaining.values()):
                    candidate = rebound
                    missing = remaining
                    markers = {k: v for k, v in markers.items() if k != heading}
    # A model can spell several different kinds of values in one row.
    # Resolve independent glyphs first, keeping all original readings for
    # ambiguity checks. Return nothing if even one slot remains unproven.
    if formulas:
        rest = {}
        for token, raw in missing.items():
            bound = None
            if ENGINE_PLACEHOLDER_PATTERN.search(raw):
                bound = _printed_list_label(
                    candidate, source, token, markers, formulas
                ) or _printed_symbol(candidate, source, token, markers, formulas)
            if bound:
                candidate = bound
            else:
                rest[token] = raw
        missing = rest
    if len(missing) == 1:
        token, raw = next(iter(missing.items()))
        if word := specimen(token[2:].partition("_")[0], raw):
            # A model may print the specimen itself. Reattach the source
            # typography only to an exact and uniquely attributable copy.
            if word in MARKER_PATTERN.sub(" ", source) or any(
                word in RICH_TAG_PATTERN.sub("", value)
                for k, value in markers.items()
                if k != token
            ):
                return None
            spans = list(re.finditer(rf"(?<![\w-]){re.escape(word)}(?![\w-])", candidate))
            if len(spans) != 1:
                return None
            return candidate[: spans[0].start()] + token + candidate[spans[0].end() :]
    # Resolve a complete compound before looking for its stand-alone
    # components. Each shorter name must still have its own exact copies.
    for word in sorted(dict.fromkeys(missing.values()), key=len, reverse=True):
        if word in source:
            return None
        if not _plain_identifier(word):
            # A section index is anchored on the same leading edge, with
            # the same separator. Never infer the role of a prose number.
            if len(missing) != 1 or not re.fullmatch(r"\d+(?:\.\d+)+", word):
                return None
            token = next(iter(missing))
            if source.startswith(token + ". ") and candidate.startswith(word + ". "):
                return token + candidate[len(word) :]
            return None
        # Identical plain slots are interchangeable. A tagged copy or an
        # acronym embedded inside a different value is not. Restore only
        # an exact bijection, keeping the positions of existing markers.
        tokens = [token for token, value in missing.items() if value == word]
        if any(
            word in v and v != word and not (_plain_identifier(v) and token in candidate)
            for token, v in markers.items()
        ):
            return None
        if any(t not in missing and t not in candidate for t, v in markers.items() if v == word):
            return None
        pattern = rf"(?<![A-Za-z0-9_\[-]){re.escape(word)}(?![A-Za-z0-9_\]])"
        found = list(re.finditer(pattern, candidate))
        if len(found) != len(tokens):
            return None
        # A hyphenated continuation outside the marker must be exactly
        # the suffix printed in this position in the source.
        for hit, token in zip(found, tokens, strict=True):
            tail = re.match(r"-[\w-]+", candidate[hit.end() :])
            if tail and not re.search(re.escape(token + tail[0]) + r"(?![\w-])", source):
                return None
        sequence = iter(tokens)
        candidate = re.sub(pattern, lambda _, sequence=sequence: next(sequence), candidate)
    return candidate


_NAME_ANCHOR = re.compile(r"(?<![A-Za-z0-9_-])[A-Z][A-Za-z]{3,}(?![A-Za-z0-9_-])")


def _named_phrases(text: str, markers: dict[str, str]):
    # Hide the brackets of the control syntax without changing offsets.
    visible = MARKER_PATTERN.sub(lambda m: " " * len(m[0]), text)
    for region in enclosed_phrases(visible):
        names = list(_NAME_ANCHOR.finditer(region[1]))
        if len(names) != 1:
            continue
        slots = MARKER_PATTERN.findall(text, *region.span(1))
        # Style tags can cross their sibling formula in the new word
        # order. Only the formula itself identifies the phrase.
        values = [s for s in slots if not RICH_TAG_PATTERN.fullmatch(markers[s])]
        if len(values) == 1 and ENGINE_PLACEHOLDER_PATTERN.fullmatch(
            RICH_TAG_PATTERN.sub("", markers[values[0]])
        ):
            yield (
                (region[0][0], names[0][0], values[0]),
                (region.start(), region.start(1) + names[0].start()),
            )


def _preceding_style(prefix: str, markers: dict[str, str]) -> str | None:
    tags = MARKER_PATTERN.findall(prefix)
    if tags and re.search(r"""<style id=['"]\d+['"]>$""", markers[tags[-1]]):
        run = prefix.rpartition(tags[-1])[2].strip()
        if re.fullmatch(r"[^。！？；，,;.?!()\[\]（）]+", run):
            return tags[-1]
    return None


def _named_styles(candidate, source, missing, markers) -> str | None:
    """Project layout edges at a shared name and its enclosing printed boundary."""
    if (
        not 1 <= len(missing) <= 2
        or not all(RICH_TAG_PATTERN.fullmatch(tag) for tag in missing.values())
        or Counter(MARKER_PATTERN.findall(source)) != Counter(markers.keys())
        or Counter(MARKER_PATTERN.findall(candidate)) != Counter(markers.keys() - missing.keys())
    ):
        return None
    spans = dict(_named_phrases(candidate, markers))
    for key, (fence, word) in _named_phrases(source, markers):
        if key not in spans:
            continue
        target_fence, target_word = spans[key]
        insertions = {}
        for token, tag in missing.items():
            if tag == "</style>" and source.endswith(token, 0, fence):
                # The preceding run must still end at this same aside.
                left = _preceding_style(source[: fence - len(token)], markers)
                if not left or left != _preceding_style(candidate[:target_fence], markers):
                    return None
                insertions[target_fence] = token
            elif tag.startswith("<style ") and source.endswith(token, 0, word):
                insertions[target_word] = token
        if len(insertions) == len(missing):
            for cut, token in sorted(insertions.items(), reverse=True):
                candidate = candidate[:cut] + token + candidate[cut:]
            return candidate
    return None


def restore_boundary_styles(
    candidate: str, source: str, missing: dict[str, str], markers: dict[str, str]
) -> str | None:
    """Reattach pure layout only at independently anchored edges."""
    if not candidate.strip():
        return None
    if fixed := _named_styles(candidate, source, missing, markers):
        return fixed
    switch = ""
    for token, tag in missing.items():
        if (
            source.startswith(token)
            and tag.startswith("<style ")
            and RICH_TAG_PATTERN.fullmatch(tag)
        ):
            candidate = token + candidate
        elif source.endswith(token) and tag == "</style>":
            candidate += token
        elif not switch and re.fullmatch(r"""</style>(?:<style id=['"]\d+['"]>)?""", tag):
            switch = token
        else:
            return None
    if not switch:
        return candidate

    # The style must end a complete heading before the first value
    # in the body. Never guess where emphasis within a sentence ends.
    start = MARKER_PATTERN.match(source)
    if (
        not start
        or not candidate.startswith(start[0])
        or not re.fullmatch(r"""<style id=['"]\d+['"]>[A-Z0-9-]*""", markers.get(start[0], ""))
    ):
        return None
    heading, _, body = source[start.end() :].partition(switch)
    if not re.fullmatch(r"[^.!?\[\]]{1,100}\.\s*", heading) or not re.match(r"\s*[A-Z]", body):
        return None
    anchor = MARKER_PATTERN.search(body)
    translated = MARKER_PATTERN.search(candidate, start.end())
    if not anchor or not translated or translated[0] != anchor[0]:
        return None
    if re.search(r"[.!?]", body[: anchor.start()]):
        return None
    # A merged or split sentence, abbreviation, decimal or unanchored
    # translation leaves no unique place for the switch.
    prefix = candidate[start.end() : translated.start()]
    seam = re.fullmatch(
        r"([^。！？.!?]{1,100}(?:。|(?<![A-Za-z0-9])\.(?![A-Za-z0-9])))\s*([^。！？.!?]+)",
        prefix,
    )
    if not seam or not all(re.search(r"[\u3400-\u9fff]", part) for part in seam.groups()):
        return None
    cut = start.end() + seam.end(1)
    return candidate[:cut] + switch + candidate[cut:]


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
