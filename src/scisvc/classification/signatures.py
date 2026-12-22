"""Identify author lists and publication markers in bibliographic records."""

import re

_NAME_PARTICLES = frozenset(
    {"van", "von", "de", "der", "den", "ter", "le", "di", "du", "la", "bin", "ibn"}
)


# Volume(issue):pages apparatus, shared by every bibliography
# shape that reads it instead of three drifting copies. The issue
# may be a range ("13(5-6):69-117") or a word ("(suppl)"), and
# when every number hides behind a protection marker only the
# punctuation skeleton remains -- with the issue-range dash still
# visible ("( - ): –"). Those are the same evidence in the
# structured row and in pdf_unicode; separate copies drifted
# until an entry whose issue was a range matched neither. The
# parenthesised issue is required where the conjunction is only
# author segment + title, because a bare "12:30" is a time or a
# ratio in body prose; shapes that also require a year may read
# the bare volume:pages form.
_VOLUME_ISSUE_PAGES = re.compile(
    r"\b\d{1,3}\s*"
    r"\(\s*(?:\d{1,3}(?:\s*[-–]\s*\d{1,3})?|\w+)\s*\)"
    r"\s*:\s*\d+(?:\s*[-–]\s*\d+)?"
)


_VOLUME_PAGES = re.compile(
    r"\b\d{1,3}\s*"
    r"(?:\(\s*(?:\d{1,3}(?:\s*[-–]\s*\d{1,3})?|\w+)\s*\))?"
    r"\s*:\s*\d+(?:\s*[-–]\s*\d+)?"
)


_VOLUME_ISSUE_PAGES_SKELETON = re.compile(
    r"\(\s*[-–]?\s*\)\s*:\s*[–-]"
    # Without an issue, the hidden volume:pages leaves only the
    # comma-colon-dash skeleton ("J. Mach. Learn. Res., : – ,July .").
    r"|,\s*:\s*[–-]\s*,"
)


def _is_author_list_year_reference(plain: str) -> bool:
    """Recognize ``First Last, First Last, and First Last. Year. Title. Venue``.

    This is the dominant ACL/NAACL/NeurIPS bibliography shape. It carries
    no ``Surname, I.`` initials, so the surname-initial pattern below
    misses it entirely: in a full-paper run 33 of 34 reference entries
    reached the model, were correctly kept in English, then failed the
    Han completeness gate, paragraph repair, and sentence decomposition
    in turn -- the author list itself is the echoed first piece. A row
    is a reference only when the segment before the year is exclusively
    name-shaped tokens and the tail carries publication evidence, so
    body prose that merely mentions authors and a year still translates.
    """
    match = re.match(r"^(.{3,700}?)\.\s+((?:18|19|20)\d{2}[a-z]?)\.\s+(.+)$", plain)
    if match is None:
        return False
    authors, tail = match.group(1), match.group(3)
    if not _is_author_list(authors):
        return False
    publication = re.search(
        r"proceedings|journal|conference|workshop|symposium|transactions|"
        r"arxiv|technical report|preprint|thesis|press|association|"
        r"advances in|lecture notes|springer|\bpages?\b|\bvolume\b|"
        r"\bvol\.|\bpp\.|\bacm\b|\bieee\b|\bnist\b",
        tail,
        re.IGNORECASE,
    )
    venue_acronym = re.search(r"\bIn\s+(?:the\s+)?[A-Z][\w-]{1,30}\b", tail)
    numbered = _VOLUME_PAGES.search(tail)
    return bool(publication or venue_acronym or numbered)


def _is_author_title_venue_reference(plain: str) -> bool:
    """Recognize ``Authors. Title. In VENUE, YEAR.`` (ICLR bibliography).

    The year closes the entry instead of following the authors, so the
    author-year shape above misses it: in a full-paper run four such
    entries on one bibliography page reached the model while their
    neighbours were retained, their titles were translated and author
    names kept, and the final unchanged-English check then rejected
    the author-name run. Venue and year often arrive hidden behind
    protection markers, leaving ``In , .`` / ``arXiv preprint , b.``
    after marker stripping; both forms are publication evidence only
    behind an exclusively name-shaped author segment.
    """
    match = re.match(r"^(.{3,700}?)\.\s+(.+)$", plain)
    if match is None:
        return False
    authors, tail = match.group(1), match.group(2)
    if "," not in authors and " and " not in authors:
        return False
    if not _is_author_list(authors):
        return False
    return bool(
        re.search(
            # Question-mark titles ("... Going Beyond Kernels? In
            # NeurIPS, 2019.") end the title segment just as a
            # period does.
            r"[.?!]\s+In\s*(?:[A-Z][\w&'’.-]*(?:\s+[\w&'’.-]+){0,8})?\s*,\s*"
            r"(?:(?:18|19|20)\d{2}[a-z]?)?"
            r"(?:\s*\.\s+Full\s*version\s*available\s*at\b.*|\s*\.?)$",
            tail,
        )
        or re.search(
            r"\.\s+arXiv\s+(?:preprint\s+)?(?:arXiv:\s*[\d.]+)?\s*,\s*"
            r"(?:(?:18|19|20)\d{2})?[a-z]?\s*\.?$",
            tail,
            re.IGNORECASE,
        )
    )


def _author_segment_ok(segment: str, *, leading_fragment: bool = False) -> bool:
    """One comma/and-joined segment of exclusively name-shaped tokens.

    Shared by whole author lists and bibliography fragments cut
    mid-name; the two differ only in which lowercase debris is
    tolerated. A name split by a style/formula placeholder
    ("Lo{v3}ıc Barrault") leaves a short lowercase tail fragment
    after a short token; a fragment row additionally may *start*
    with surname debris ("eet Singh"). Any other lowercase prose
    token disqualifies the segment.
    """
    tokens = segment.split()
    if not 1 <= len(tokens) <= 5:
        return False
    for index, token in enumerate(tokens):
        base = token.strip(".'’")
        if not base:
            return False
        if base.islower() and (
            (leading_fragment and (index == 0 or len(base) <= 4))
            or (
                index
                and (
                    (len(tokens[index - 1].strip(".'’")) <= 3 and len(base) <= 4)
                    or len(base) <= 3
                    or re.fullmatch(r"[A-Z]", tokens[index - 1].strip(".'’"))
                )
            )
        ):
            continue
        if base.casefold() in _NAME_PARTICLES or base.casefold() in {"et", "al"}:
            continue
        if re.fullmatch(r"[A-Z](?:\.-[A-Z])?", base):
            continue
        if re.fullmatch(r"(?:[A-Z]\.)+(?:-[A-Z]\.)*", token):
            continue
        # Capitalized, hyphenated-capitalized, or glued/mixed-case
        # names (McCann, LeCun, DokookChoe, Loıc).
        if re.fullmatch(r"[^\W\d_][\w'’`]*(?:-[^\W\d_][\w'’`]*)*-?", base) and base[:1].isupper():
            continue
        return False
    return True


def _is_author_list(authors: str) -> bool:
    """Exclusively name-shaped tokens: an author segment, not prose."""
    if re.search(r"[.!?;:]", re.sub(r"\b[A-Z]\.", "", authors)):
        return False
    names = re.split(r",\s*(?:and\s+)?|\s+and\s+", authors)
    if not names or len(names) > 30:
        return False

    # Extraction can cut an entry mid-surname, leaving short debris
    # as the first segment ("ta, and Kaiming He. Non-local neural
    # networks. In CVPR, 2018."). The marker-hidden form of the same
    # entry was retained as a title fragment while the visible
    # venue/year form reached the model and was translated over the
    # retained neighbours, so both serializations must agree: a
    # leading segment that starts with a short lowercase fragment
    # gets the same tolerance _is_author_list_fragment already
    # applies. Every caller still requires publication apparatus or
    # a title stump after the segment.
    def segment_ok(index: int, name: str) -> bool:
        first = name.split()[:1]
        leading = bool(
            index == 0 and first and first[0].islower() and len(first[0].strip(".'’")) <= 4
        )
        return _author_segment_ok(name, leading_fragment=leading)

    if not all(segment_ok(index, name) for index, name in enumerate(names)):
        return False
    # A glued name ("ZeyuanAllen-Zhu", "YuanzhiLi") is several name
    # words with their spaces lost to extraction; its internal
    # capital transitions are the multi-token evidence.
    if any(len(name.split()) >= 2 or re.search(r"[a-z][A-Z]", name) for name in names):
        return True
    # Inverted bibliography names ("Povey, Daniel, Zhang, Xiaohui,
    # and Khudanpur, Sanjeev") split into single-token surname/given
    # pairs, so no segment is multi-token; the even pairing behind
    # commas is the evidence. An odd single-word list ("Precision,
    # Recall, and Accuracy") is a concept list, not authors. Every
    # caller still requires publication apparatus or a title stump
    # after the segment, so a paired concept list in body prose
    # does not become a reference on this evidence alone.
    return "," in authors and len(names) >= 2 and len(names) % 2 == 0


def _is_author_list_fragment(plain: str) -> bool:
    """Author-shaped list fragment cut from a row by extraction.

    BabelDOC can split a reference entry across rows at arbitrary
    points, leaving a row that is only author names, truncated at an
    edge ("Jacob Devlin, Ming-Wei Chang, Kenton Lee, and K", "eet
    Singh, Julian Michael, Felix Hill, Ome"). This shape is not
    bibliography evidence: a capitalized concept list can have the
    same form. Callers use it to require translation unless a separate
    document-structure check proves the row belongs to References.
    """
    if re.search(r"\d", plain):
        return False
    if re.search(r"[.!?;:]", re.sub(r"\b[A-Z]\.", "", plain)):
        return False
    segments = re.split(r",\s*(?:and\s+)?|\s+and\s+", plain.strip().rstrip(","))
    if len(segments) < 3:
        return False
    if not all(
        _author_segment_ok(segment, leading_fragment=index == 0)
        for index, segment in enumerate(segments)
    ):
        return False
    return sum(len(segment.split()) >= 2 for segment in segments) >= 2


def _is_capitalized_phrase_list(plain: str) -> bool:
    """A comma/and-separated title-case list is prose absent provenance.

    Personal names and descriptive phrases share this surface form;
    neither reading is safe as retention evidence. When structural
    bibliography membership is unavailable, send the list for
    translation instead of guessing from its vocabulary.
    """
    cleaned = re.sub(r"\b[A-Z]\.", " ", plain)
    if re.search(r"[.!?;:]", cleaned):
        return False
    segments = re.split(r",\s*(?:and\s+)?|\s+and\s+", plain.strip().rstrip(","))
    if len(segments) < 2:
        return False
    for segment in segments:
        words = re.findall(r"[^\W\d_]+", segment, flags=re.UNICODE)
        if not words or not all(word.istitle() or word.isupper() for word in words):
            return False
    return True
