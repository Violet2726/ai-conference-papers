"""Track reference sections and prove row membership across pages and selections."""

import re
from collections.abc import Sequence
from statistics import median_low

from scisvc.classification.decision import classify_row
from scisvc.classification.surface import TITLE_LABELS, plain_text

_BIBLIOGRAPHY_HEADING = re.compile(
    r"(?:\d+(?:\.\d+)*\s+)?(?:references|bibliography)", re.IGNORECASE
)


# Small-caps headings extract with the initial letter split off
# ("R EFERENCES"); the squashed form is the same heading.
_BIBLIOGRAPHY_HEADING_SQUASHED = re.compile(
    r"(?:\d+(?:\.\d+)*)?(?:references|bibliography)", re.IGNORECASE
)


_SECTION_HEADING_WORDS = re.compile(
    r"^(?:appendix|acknowledg|ethics|limitations|broader impact|supplement)",
    re.IGNORECASE,
)


_SECTION_HEADING_NUMBERED = re.compile(
    r"^(?:[A-Z](?:\.\d+)+\.?|\d+(?:\.\d+)*\.?|[A-Z]\.?)\s+[A-Z][A-Za-z]"
)


def is_bibliography_heading(text: str) -> bool:
    plain = plain_text(text)
    return bool(
        _BIBLIOGRAPHY_HEADING.fullmatch(plain)
        or _BIBLIOGRAPHY_HEADING_SQUASHED.fullmatch(re.sub(r"\s+", "", plain))
    )


def is_section_heading_row(text: str, layout_label: str = "") -> bool:
    """A section heading by text shape, whatever its layout label.

    The layout engine does not always label an appendix or ethics
    heading as a title; when it does not, a bibliography region
    that closes only on title labels swallows the appendix and
    the coverage gate excuses its untranslated prose. Heading
    shape is the independent evidence: short, no sentence-final
    period, opening with a section word or a lettered/numbered
    section prefix. Reference fragments are excluded by the
    year, author-comma, and retention-evidence guards -- an
    author initial ("J. Smith") or a numbered entry must never
    close the region. A wrong close is fail-closed (later
    reference rows lose region evidence and face the gate);
    a missed close is the silent failure this exists to prevent.
    """
    plain = plain_text(text)
    words = plain.split()
    # A proceedings entry may begin with a section word on a wrapped
    # line. Exclude continuing clauses and year-bearing venue lists
    # before accepting either a lexical or a numbered heading.
    if (
        not words
        or len(plain) > 90
        or len(words) > 12
        or plain.endswith((".", ",", ";"))
        or (plain.count(",") >= 2 and re.search(r"\b(?:19|20)\d{2}\b", plain))
    ):
        return False
    squashed = re.sub(r"\s+", "", plain)
    if _SECTION_HEADING_WORDS.match(plain) or _SECTION_HEADING_WORDS.match(squashed):
        return True
    # Back-matter headings that are whole phrases, not prefixes: a
    # reference title merely starting with the word must not close.
    if plain.casefold() in {"author contributions", "contributions", "funding"}:
        return True
    if not _SECTION_HEADING_NUMBERED.match(plain):
        return False
    # A bare letter prefix needs a real heading behind it: at
    # least three words, or a subsection number ("A.1. Datasets").
    if len(words) < 3 and not re.match(r"^(?:[A-Z]|\d+)(?:\.\d+)+", plain):
        return False
    if re.search(r"\b(?:19|20)\d{2}\b", plain) or plain.count(",") >= 2:
        return False
    # A citation bracket marks a table row or reference fragment,
    # never a heading ("37.52 StyleGAN [28]" is an appendix table
    # row on a real paper, read as a numbered heading).
    if re.search(r"\[\d+\]", plain):
        return False
    # Section numbers are small ordinals. A dotted prefix whose
    # components run large is a decimal table value that happens
    # to precede a capitalized cell, not a subsection number.
    prefix = words[0].rstrip(".")
    if re.fullmatch(r"\d+(?:\.\d+)+", prefix) and any(int(part) > 20 for part in prefix.split(".")):
        return False
    return classify_row(text, layout_label).evidence != "reference"


_BARE_SECTION_PREFIX = re.compile(r"(?:[A-Z]|\d+(?:\.\d+)*)\.?")


def bibliography_close_at(lines: Sequence[tuple[int, str, float]], index: int) -> int:
    """Lines consumed by a section heading at ``index``, else 0.

    Extraction can split a lettered appendix heading into a bare
    prefix line and a title line at the same font size ("A" /
    "Mathematical Derivations", both 12pt on a real paper whose
    References heading is also 12pt); neither line alone is
    heading-shaped, so the region never closed and swallowed the
    appendix. The pair, read as one heading, is.
    """
    _page, text, size = lines[index]
    if is_section_heading_row(text):
        return 1
    if not _BARE_SECTION_PREFIX.fullmatch(plain_text(text)):
        return 0
    if index + 1 >= len(lines):
        return 0
    next_page, next_text, next_size = lines[index + 1]
    if next_page != _page or abs(next_size - size) > 1.0:
        return 0
    combined = f"{plain_text(text)} {plain_text(next_text)}"
    # An appendix may have just one word and no subsections. Require a
    # return to body-sized prose between the small references and the
    # larger heading. Initials or names set in the entry face cannot do it.
    if (
        index > 0
        and index + 2 < len(lines)
        and re.fullmatch("[A-Z]", plain_text(text))
        and re.fullmatch("[A-Z][A-Za-z-]{2,}", plain_text(next_text))
        and _is_peer_heading_line(combined)
    ):
        page, body, body_size = lines[index + 2]
        if (
            page == _page
            and lines[index - 1][2] + 0.5 < body_size < min(size, next_size) - 0.5
            and len(re.findall(r"[A-Za-z]{2,}", body)) >= 4
            and classify_row(body).should_translate
        ):
            return 2
    # The section letter and a single all-caps word can occupy separate
    # extraction lines. A following subsection confirms the same hierarchy,
    # so a name or initials at reference size cannot end the bibliography.
    if (
        re.fullmatch("[A-Z]", plain_text(text))
        and re.fullmatch("[A-Z]{3,}", plain_text(next_text))
        and index + 2 < len(lines)
        and lines[index + 2][0] == _page
        and re.match(re.escape(plain_text(text)) + r"\.\d+\b", plain_text(lines[index + 2][1]))
    ):
        return 2
    return 2 if is_section_heading_row(combined) else 0


def bibliography_region(
    rows: Sequence[tuple[str, str]], *, initial_inside: bool = False
) -> list[bool]:
    """Mark rows inside a bibliography region, in document order.

    ``rows`` are (text, layout_label) pairs in reading order. A
    region opens after a References/Bibliography heading row and
    closes at the next section heading -- title-labelled, or
    heading-shaped when the layout engine mislabels it (appendix,
    ethics statement, acknowledgements); a second bibliography
    reopens it. The heading row itself, title rows, and captions
    are never members: headings and captions are prose wherever
    they sit.

    Membership is structural evidence independent of any row's text
    shape. It exists because extraction cuts reference entries at
    arbitrary points, and no per-row pattern can recognize every
    fragment without also matching body prose; the region can.
    ``initial_inside`` carries the region state into a row
    sequence that starts inside the bibliography -- a page
    selection whose heading sits on an earlier, unselected page,
    established by the worker from the full document -- so the
    selection is not judged as if its reference rows were body
    prose. Without it, rows before any heading are unmarked and
    per-row evidence remains their only authority.
    """
    region: list[bool] = []
    inside = initial_inside
    for text, layout_label in rows:
        if is_bibliography_heading(text):
            inside = True
            region.append(False)
            continue
        if inside and (layout_label in TITLE_LABELS or is_section_heading_row(text, layout_label)):
            inside = False
        region.append(
            inside and layout_label not in TITLE_LABELS and not layout_label.endswith("_caption")
        )
    return region


def bibliography_line_regions(
    lines: Sequence[tuple[int, str, float]],
) -> list[bool]:
    """Per-line bibliography membership from full-document lines.

    The one line-level region judgment: page spans and reference
    provenance both derive from it, so their evidence cannot
    diverge. A region opens after a References/Bibliography
    heading and closes at the next section heading sitting at a
    font size comparable to that heading -- the size guard is
    what keeps reference-entry fragments that merely look
    heading-shaped ("P. Benchmarking deep reinforcement
    learning..." at entry size on a real paper) and appendix
    table values from closing the region early. Heading lines
    themselves are never members.
    """
    regions: list[bool] = []
    opened_size: float | None = None
    index = 0
    while index < len(lines):
        _page, text, size = lines[index]
        if is_bibliography_heading(text):
            opened_size = size
            regions.append(False)
            index += 1
            continue
        if opened_size is not None:
            # A short heading-shaped line set at the References
            # heading's own size is a peer section heading
            # whatever its words ("Extra information" opening a
            # supplement before the lettered appendix, at the
            # same 12pt as References on a real NeurIPS paper):
            # word-shape rules alone never closed the region
            # there, and the supplement's first paragraph was
            # retained untranslated by provenance. Entry lines
            # sit below heading size; the year, comma, and
            # citation-bracket guards keep a numbered entry that
            # extraction set large from closing the region.
            if size >= opened_size - 0.5 and _is_peer_heading_line(text):
                opened_size = None
                regions.append(False)
                index += 1
                continue
            consumed = bibliography_close_at(lines, index)
            # A strong heading shape (section word, dotted
            # subsection number) closes at any size -- some
            # venues set appendix headings below the References
            # heading. A weak shape (single letter or integer
            # prefix, indistinguishable from an author initial
            # or a numbered entry) and a split heading pair need
            # heading size as corroboration.
            if consumed and (
                size >= opened_size - 1.0 or (consumed == 1 and _is_strong_section_heading(text))
            ):
                opened_size = None
                regions.extend([False] * consumed)
                index += consumed
                continue
        regions.append(opened_size is not None)
        index += 1
    # A supplement may start with a paragraph *before* the next heading.
    # Reclaim a continuous return to the body face only when the preceding
    # reference entries were set smaller. Equal-size evidence is ambiguous.
    if any(regions) and not all(regions):
        body = median_low(
            size for (_, _, size), inside in zip(lines, regions, strict=True) if not inside
        )
        start = 0
        for end, inside in enumerate(regions):
            if inside:
                continue
            if end > start and median_low(h for _, _, h in lines[start:end]) < body - 0.5:
                first = end
                while first > start and abs(lines[first - 1][2] - body) < 0.5:
                    first -= 1
                if end - first >= 2:
                    text = " ".join(s for _, s, _ in lines[first:end])
                    if not re.match(r"\s*\[\d+\]", text) and classify_row(text).should_translate:
                        regions[first:end] = [False] * (end - first)
            start = end + 1
    return regions


def _is_peer_heading_line(text: str) -> bool:
    plain = plain_text(text)
    words = plain.split()
    if not 2 <= len(words) <= 12 or len(plain) > 90 or plain.endswith("."):
        return False
    if not plain[0].isupper():
        return False
    if re.search(r"\[\d+\]|\b(?:19|20)\d{2}\b", plain) or "," in plain:
        return False
    return classify_row(text).evidence != "reference"


def _is_strong_section_heading(text: str) -> bool:
    plain = plain_text(text)
    squashed = re.sub(r"\s+", "", plain)
    if _SECTION_HEADING_WORDS.match(plain) or _SECTION_HEADING_WORDS.match(squashed):
        return True
    return bool(re.match(r"^(?:[A-Z]\.\d|\d+\.\d)", plain))


def bibliography_prefix(lines: Sequence[tuple[int, str, float]], first: int, last: int) -> int:
    """Count selected lines belonging to a bibliography opened before the selection."""
    count = 0
    for (page, _, _), member in zip(lines, bibliography_line_regions(lines), strict=True):
        if page < first:
            continue
        if page > last or not member:
            break
        count += 1
    return count
