"""Decompose long and marker-dense paragraphs into balanced repair candidates."""

import re
from bisect import bisect_left
from collections import Counter

from scisvc.errors import ServiceError
from scisvc.protection import restore
from scisvc.quality.rich_text import _rich_tags_balanced
from scisvc.text_shape import MARKER_PATTERN, RICH_TAG_PATTERN, source_sentences

_MAX_SENTENCE_PIECES = 12


def _split_sentences(protected_source: str) -> list[str]:
    """Split a protected paragraph into sentence pieces for decomposition repair.

    Protected values are already markers, so decimals and citations cannot
    create false boundaries. Known abbreviations are rejoined, short
    fragments merge into their neighbour, and the piece count is bounded so
    one paragraph can never fan out into unbounded model requests.
    """
    merged: list[str] = []
    for piece in source_sentences(protected_source):
        if merged and len(re.findall(r"[A-Za-z]{2,}", piece)) < 2:
            merged[-1] = f"{merged[-1]} {piece}"
        else:
            merged.append(piece)
    # A short heading at the start has no previous neighbour. Do not
    # discard every sentence boundary and fall back to splitting lists.
    if len(merged) > 1 and len(re.findall(r"[A-Za-z]{2,}", merged[0])) < 2:
        merged[:2] = [" ".join(merged[:2])]
    if len(merged) > _MAX_SENTENCE_PIECES:
        merged = merged[: _MAX_SENTENCE_PIECES - 1] + [" ".join(merged[_MAX_SENTENCE_PIECES - 1 :])]
    if len(merged) < 2 or any(len(re.findall(r"[A-Za-z]{2,}", piece)) < 2 for piece in merged):
        return []
    return merged


# A piece is dense when one request must place many protected values at
# once; that density, not paragraph length alone, is what makes repair
# output drop or glue markers (a 509-character hyperparameter paragraph
# with 26 markers split by sentences into a 475-character, 15-marker
# piece that failed the same way as the whole).
_MAX_PIECE_MARKERS = 8


_MAX_PIECE_CHARACTERS = 320


_MAX_DECOMPOSITION_PIECES = 16


_PAIRS = {"(": ")", "[": "]", "{": "}", "“": "”", '"': '"'}
_PUNCTUATION = re.compile(r'[][(){}“”"]|(?<=[;:,])\s+')


def _clause_cuts(text: str, *, balance_slots: bool) -> list[int]:
    """Rank top-level cuts by slot load, then by word count.

    A comma inside a parenthetical or quoted example is not a clause
    boundary. Mask marker names at their original offsets: each counts
    once for length and never as translatable prose.
    """
    slots = [m.start() for m in MARKER_PATTERN.finditer(text)] if balance_slots else []
    plain = MARKER_PATTERN.sub(lambda m: "0".ljust(len(m[0])), text)
    prose = [m.start() for m in re.finditer(r"[A-Za-z]{2,}", plain)]
    if len(prose) < 4:
        return []
    words = [m.start() for m in re.finditer(r"\w+", plain)]
    closing = []
    ranked = []
    for match in _PUNCTUATION.finditer(plain):
        token = match[0]
        if closing and token == closing[-1]:
            closing.pop()
        elif token in _PAIRS:
            closing.append(_PAIRS[token])
        elif not closing and token.isspace() and prose[1] < match.end() <= prose[-2]:
            cut = match.end()
            ranked.append(
                (
                    abs(len(slots) - 2 * bisect_left(slots, cut)),
                    abs(len(words) - 2 * bisect_left(words, cut)),
                    cut,
                )
            )
    return [cut for _, _, cut in sorted(ranked)]


def _piece_is_dense(piece: str) -> bool:
    return (
        len(MARKER_PATTERN.findall(piece)) > _MAX_PIECE_MARKERS
        or len(piece) > _MAX_PIECE_CHARACTERS
    )


def _split_dense_piece(piece: str) -> list[str]:
    """Split one dense piece at clause boundaries, balancing marker load.

    Hyperparameter lists, tables flattened into paragraphs, and reference
    entries often have no sentence boundary at all, so sentence-only
    decomposition leaves them whole. Splitting at the clause boundary
    nearest the marker midpoint keeps every resulting request within a
    bounded marker density without inventing structure the source does
    not have; pieces that cannot split further stay whole and still
    fail closed downstream.
    """
    if not _piece_is_dense(piece):
        return [piece]
    boundaries = _clause_cuts(piece, balance_slots=True)
    if not boundaries:
        return [piece]
    boundary = boundaries[0]
    return _split_dense_piece(piece[:boundary].strip()) + _split_dense_piece(
        piece[boundary:].strip()
    )


def _split_pieces(protected_source: str) -> list[str]:
    """Decomposition pieces bounded by marker density, not just sentences."""
    sentences = _split_sentences(protected_source)
    base = sentences if sentences else [protected_source.strip()]
    pieces: list[str] = []
    for piece in base:
        pieces.extend(_split_dense_piece(piece))
    if len(pieces) < 2 or len(pieces) > _MAX_DECOMPOSITION_PIECES:
        return []
    if any(len(re.findall(r"[A-Za-z]{2,}", piece)) < 2 for piece in pieces):
        return []
    return pieces


def _piece_tags_balanced(piece: str, markers: dict[str, str]) -> bool:
    restored = restore(
        piece, {marker: original for marker, original in markers.items() if marker in piece}
    )
    return _rich_tags_balanced(restored)


def _merge_tag_unbalanced_pieces(pieces: list[str], markers: dict[str, str]) -> list[str]:
    """Merge decomposition pieces until each carries balanced rich tags.

    A caption's style run can end right after its label ("<style>Table
    4. </style>Percent accuracy ..."), so the sentence split separates
    the opening tag from its close. Each resulting piece then fails
    tag validation no matter what the model returns -- the piece
    source itself is unbalanced -- and decomposition, the final
    repair stage, is deterministically useless for exactly the rows
    that reach it. Pieces are only decomposition units if each one
    is independently validatable.
    """
    merged: list[str] = []
    current = ""
    for piece in pieces:
        current = f"{current} {piece}" if current else piece
        if _piece_tags_balanced(current, markers):
            merged.append(current)
            current = ""
    if current:
        if merged:
            merged[-1] = f"{merged[-1]} {current}"
        else:
            merged.append(current)
    return merged


def sentence_frames(source: str, markers: dict[str, str]) -> list[tuple[str, str, str]]:
    """Keep the active PDF run across a cut only for local validation.

    No inferred tags go to the model or the output. A tag owned by a
    sentence remains in that sentence. Non-PDF markup is never split.
    """
    pieces = _split_pieces(source)
    merged = _merge_tag_unbalanced_pieces(pieces, markers)
    if len(merged) >= 2:
        return [("", piece, "") for piece in merged]
    if len(pieces) > 1:
        frames = _style_frames(pieces, markers)
        if frames:
            return frames
    if len(source) > 80:
        return [("", piece, "") for piece in _clause_pieces(source.strip(), markers)]
    return []


def intact_sentences(
    frames: list[tuple[str, str, str]], source: str, markers: dict[str, str], draft: str
) -> dict[int, str]:
    """Identify complete sentences in a draft with local omissions.

    A clause cut, a moved slot or a different sentence count leaves the
    correspondence uncertain. Formatting alone never identifies a sentence.
    Every retained draft still needs independent content validation.
    """
    if not draft or [piece for _, piece, _ in frames] != list(source_sentences(source)):
        return {}
    parts = re.split(r"(?<=[。！？])", draft.strip(), maxsplit=len(frames) - 1)
    if len(parts) != len(frames):
        return {}
    # A final run can close after the full stop. Another sentence, even
    # one without terminal punctuation, invalidates the correspondence.
    if end := re.search("[。！？]", parts[-1]):
        tail = parts[-1][end.end() :]
        if MARKER_PATTERN.sub(lambda m: markers.get(m[0], "?"), tail).strip() not in {
            "",
            "</style>",
        }:
            return {}
    intact = {}
    omitted = False
    for index, ((_, piece, _), part) in enumerate(zip(frames, parts, strict=True)):
        expected = Counter(MARKER_PATTERN.findall(piece))
        actual = Counter(MARKER_PATTERN.findall(part))
        if actual - expected:
            return {}
        anchored = any(RICH_TAG_PATTERN.sub("", markers[key]).strip() for key in actual)
        if actual != expected:
            if not anchored:
                return {}
            omitted = True
        elif anchored:
            intact[index] = part
    return intact if omitted else {}


def _style_frames(pieces: list[str], markers: dict[str, str]) -> list[tuple[str, str, str]]:
    frames = []
    current = ""
    for piece in pieces:
        text = restore(piece, {k: v for k, v in markers.items() if k in piece})
        incoming = current
        for tag in RICH_TAG_PATTERN.finditer(text):
            if tag[0] == "</style>":
                current = ""
            elif tag[0].startswith("<style "):
                current = tag[0]
            else:
                return []
        closing = "</style>" if current else ""
        if not _rich_tags_balanced(incoming + text + closing):
            return []
        frames.append((incoming, piece, closing))
    if not current:
        return frames
    return []


def _clause_pieces(protected_source: str, markers: dict[str, str]) -> list[str]:
    """Two tag-balanced clause halves when sentence pieces collapse.

    Merging unbalanced sentence pieces can leave a single piece (the
    caption above is one sentence once its label rejoins). Splitting
    that piece near the midpoint in words and slots, keeping
    both halves tag-balanced, still gives decomposition two
    independently validatable units instead of none.
    """
    for cut in _clause_cuts(protected_source, balance_slots=False):
        left, right = protected_source[:cut].strip(), protected_source[cut:].strip()
        if _piece_tags_balanced(left, markers) and _piece_tags_balanced(right, markers):
            pieces = _split_dense_piece(left) + _split_dense_piece(right)
            return _merge_tag_unbalanced_pieces(pieces, markers)
    return []


def value_feedback(details: dict) -> tuple[list[str], int, int]:
    """Only values introduced in prose may be named. Opaque identifiers are counts."""
    added = sorted(
        set(details.get("unexpected_numeric_tokens") or {})
        | set(details.get("unexpected_identifiers") or {})
    )
    missing = (
        sum((details.get("missing_numeric_tokens") or {}).values())
        + sum((details.get("missing_identifiers") or {}).values())
        + details.get("missing_identifier_count", 0)
    )
    return added, missing, details.get("unexpected_identifier_count", 0)


def quantity_feedback(details: dict) -> str:
    if details.get("missing_reference_count"):
        return (
            " Keep each figure or table label with its own numbered marker. "
            "Do not turn a cross-reference into a count."
        )
    if details.get("part") and details.get("whole"):
        return (
            " A part and its whole were reversed. For a subset out of a total, name the "
            "total first in Chinese, then the subset. Keep any listed members with the subset."
        )
    if details.get("detached_quantity"):
        return (
            " Keep the quantity marker in the clause with the noun it modifies. "
            "Use an appropriate Chinese measure word where necessary. "
            "Never leave a value after the final sentence or infer a count from a list."
        )
    return ""


def _piece_failure_feedback(error: ServiceError) -> str:
    """Name what the deterministic check rejected, for one piece retry.

    Added values are the candidate's own text, so naming them leaks
    nothing behind markers; missing values are named only as counts,
    matching the whole-paragraph repair contract.
    """
    details = error.details or {}
    added, missing, unexpected = value_feedback(details)
    missing += int(details.get("missing_marker_count") or 0) + int(
        details.get("missing_url_count") or 0
    )
    parts = [
        " The previous attempt at this part failed a deterministic "
        "completeness check. Translate the part again from scratch; "
        "never return it empty or unchanged."
    ]
    parts.append(quantity_feedback(details))
    if added:
        parts.append(
            " It added values that are not in the source: "
            + ", ".join(added)
            + ". Remove every added value; translate only what the "
            "protected source contains."
        )
    if unexpected:
        parts.append(
            " It introduced a different identifier. Remove the extra content and use only "
            "the exact protected markers for metric names, cutoffs and template fields."
        )
    if missing:
        parts.append(
            f" It dropped {missing} value(s) from the source; include "
            "every source value exactly once, through its marker where "
            "one is supplied."
        )
    if details.get("duplicated_marker_count") or details.get("unexpected_marker_count"):
        parts.append(
            " It duplicated or invented protected markers; copy each "
            "expected marker exactly once and invent none."
        )
    if details.get("unexpected_url_count"):
        parts.append(
            " It changed or added a URL or DOI; keep every URL exactly "
            "as supplied, through its marker where one is supplied."
        )
    if "source_tag_count" in details:
        parts.append(
            " It damaged paired rich-text tags; keep every tag from the "
            "protected source exactly, balanced and unchanged."
        )
    fragments = sorted(set(details.get("untranslated_english_fragments") or []))
    if fragments:
        parts.append(
            " It left ordinary English prose untranslated: "
            + ", ".join(fragments)
            + ". Translate each fragment in context."
        )
    return "".join(parts)
