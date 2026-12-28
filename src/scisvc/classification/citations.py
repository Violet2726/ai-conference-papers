"""Recognize author, title and publisher evidence in split citations."""

import re

from scisvc.classification.signatures import (
    _VOLUME_ISSUE_PAGES,
    _VOLUME_ISSUE_PAGES_SKELETON,
    _VOLUME_PAGES,
    _is_author_list,
    _is_author_list_year_reference,
    _is_author_title_venue_reference,
)
from scisvc.classification.surface import TITLE_LABELS, plain_text
from scisvc.text_shape import ENGINE_PLACEHOLDER_PATTERN, RICH_TAG_PATTERN


def _is_author_title_year_reference(plain: str) -> bool:
    """Recognize ``Authors. Title, YEAR.`` (plain natbib bibliography).

    Neither the author-year shape (year after the authors) nor the
    author-title-venue shape (``In VENUE, YEAR``) matches an entry
    that ends with a bare comma-year. Unrecognized, the model
    translates the title, keeps the author names, and may complete
    the entry from memory with an identifier the source never
    contained, which the identifier gate then rightly rejects. The
    year may hide behind a protection marker, leaving ``Title, .``
    or ``Title, a.`` after marker stripping; both tails count only
    behind an exclusively name-shaped author segment, and a tail
    that opens like a body sentence ("We study ...") is prose.
    """
    # Author initials contain periods, so every ". " boundary is a
    # candidate author/title split, not just the first.
    for boundary in re.finditer(r"\.\s+", plain):
        authors = plain[: boundary.start()]
        if not 3 <= len(authors) <= 700:
            continue
        if "," not in authors and " and " not in authors:
            continue
        if not _is_author_list(authors):
            continue
        tail = re.match(
            r"^(.+?),\s*(?:(?:18|19|20)\d{2}[a-z]?|[a-z])?\.?$",
            plain[boundary.end() :],
        )
        if tail is None:
            continue
        title = tail.group(1)
        title_words = re.findall(r"[^\W\d_]+", title, flags=re.UNICODE)
        if len(title_words) < 2:
            continue
        if title_words[0].casefold() in {"we", "our", "this", "these", "it", "they"}:
            continue
        # A second sentence boundary makes the tail body prose, not a
        # title; a colon is ordinary title punctuation.
        if re.search(r"[.!?]\s", re.sub(r"\b[A-Z]\.", "", title)):
            continue
        return True
    return False


def _is_author_title_publication_reference(plain: str) -> bool:
    """Recognize ``Authors. Title. <publication tail>`` entries.

    The venue shape above requires the entry to end ``In VENUE,
    YEAR.``; entries that continue with pages, a DOI, a URL, or an
    arXiv identifier (``... Networks. arXiv:2011.14522 [cond-mat]
    May 2021. URL ...``, ``... need. In Proceedings of ..., pp.
    6000-6010, 2017.``, ``... learning. CoRR, abs/1709.00103,
    2017.``) reached the model, which translated the title, kept the
    names, and could write a protected identifier literally beside
    its marker, failing the identifier gate. The evidence is the
    conjunction: an exclusively name-shaped author segment, a title
    segment that does not open like a body sentence, and a tail
    that opens with or contains publication apparatus (proceedings,
    pages, DOI, URL, arXiv). Body prose after an author mention
    ("... Lee. Translation quality improves. In this paper ...")
    has no such apparatus and stays translatable.
    """
    for boundary in re.finditer(r"\.\s+", plain):
        authors = plain[: boundary.start()]
        if not 3 <= len(authors) <= 700:
            continue
        if "," not in authors and " and " not in authors:
            continue
        if not _is_author_list(authors):
            continue
        rest = plain[boundary.end() :]
        title_end = re.search(r"\.\s+", rest)
        if title_end is None:
            continue
        title, tail = rest[: title_end.start()], rest[title_end.end() :]
        title_words = re.findall(r"[^\W\d_]+", title, flags=re.UNICODE)
        if len(title_words) < 2:
            continue
        if title_words[0].casefold() in {"we", "our", "this", "these", "it", "they"}:
            continue
        if re.search(r"[.!?]\s", re.sub(r"\b[A-Z]\.", "", title)):
            continue
        if re.match(
            r"(?:arXiv\b|CoRR\b|pp\.|URL\b|doi:|Full\s*version\s*available\s*at\b)",
            tail,
        ):
            return True
        if (
            _VOLUME_ISSUE_PAGES.search(tail)
            or _VOLUME_ISSUE_PAGES_SKELETON.search(tail)
            or re.search(
                r"\bpp\.|\bdoi:\s*10\.|https?://|\barXiv:|\bproceedings of\b|"
                r"\bconference on\b|\bjournal (?:of|on)\b|\bvolume\b",
                tail,
                re.IGNORECASE,
            )
        ):
            return True
        if re.match(r"In\s+(?:the\s+)?(?:\d{4}\s+)?[A-Z]", tail) and re.search(
            r"proceedings|conference|journal|workshop|symposium|association|"
            r"lecture notes|\bpp\.|\bvolume\b|\bieee\b|\bacm\b|"
            r"\b(?:18|19|20)\d{2}\b",
            tail,
            re.IGNORECASE,
        ):
            return True
    return False


_REFERENCE_APPARATUS = re.compile(
    r"\bpp\.\s*[–,-]"
    r"|\bpp\.\s*\d"
    r"|\bIn Proceedings of\b"
    r"|\barXiv preprint\s*,"
    # An arXiv identifier, a DOI, or a URL tail is publication
    # apparatus body prose does not carry as a row tail; entries
    # split before their author segment leave exactly this behind
    # ("insic Dimensionality ... arXiv:2012.13255 [cs], December
    # 2020. URL http://arxiv.org/abs/2012.13255.").
    r"|\barXiv:\s*\d{4}\.\d{4,5}\b"
    r"|\bURL\s+https?://"
    r"|\bdoi:\s*10\.\d+/"
    r"|\b(?:cs|stat|math|cond-mat)\s+"
    r"(?:January|February|March|April|May|June|July|August|"
    r"September|October|November|December)\b"
    r"|\bJournal (?:on|of)\b[^.]*,\s*\(\s*[-–]?\s*\)\s*:\s*[–-]"
    # Hidden volume:pages skeleton ("Res., : – ,July .").
    r"|,\s*:\s*[–-]\s*,"
    r"|\bIn [A-Z][A-Za-z&' ]{2,40},\s*[–-]\s*,"
)


_BODY_SEGMENT_OPENERS = {
    "we",
    "our",
    "this",
    "these",
    "it",
    "they",
    "however",
    "therefore",
    "finally",
    "first",
    "second",
}


def _is_reference_continuation_fragment(plain: str, layout_label: str = "") -> bool:
    """Bibliography entry cut across rows, leaving its publication tail.

    Extraction splits reference entries at arbitrary points, so a row
    can begin mid-surname or mid-title (``achini. The webnlg
    challenge: ...``, ``aining of Deep Bidirectional Transformers
    ... cs May b. : .``, ``cond-mat May . : .``) with no author
    segment for the whole-entry shapes above to recognize. Sent to
    the model, such a fragment invites completion from memory -- an
    arXiv identifier the source never contained -- which the
    identifier gate then rightly rejects, and repair and sentence
    decomposition fail the same way, failing coverage for the whole
    document. The evidence is a conjunction, not any single cue:
    publication apparatus that body prose does not carry as a row
    tail (hidden page ranges ``pp. –``, ``In Proceedings of``,
    ``arXiv preprint ,``, an arXiv category-and-month tail, a journal
    volume/pages shell, ``In <Venue> , – ,``), a row that starts as a
    continuation (lowercase fragment) or with an author segment, no
    body-prose segment opener, and entry-fragment length. A body row
    that merely cites a proceedings volume opens like prose and
    stays translatable, as do headings and captions.
    """
    if layout_label in TITLE_LABELS or layout_label.endswith("_caption"):
        return False
    if not 15 <= len(plain) <= 480 or "?" in plain:
        return False
    if _REFERENCE_APPARATUS.search(plain) is None:
        return False
    if re.search(r"\b(?:we|our)\b", plain, re.IGNORECASE):
        return False
    segments = [segment.strip() for segment in re.split(r"\.\s+", plain) if segment.strip()]
    for segment in segments:
        first = re.match(r"[^A-Za-z]*([A-Za-z]+)", segment)
        if first and first.group(1).casefold() in _BODY_SEGMENT_OPENERS:
            return False
        if re.match(r"In (?:this|the following|Section)\b", segment):
            return False
    if plain[:1].islower():
        return True
    boundary = plain.find(". ")
    return boundary > 0 and _is_author_list(plain[:boundary])


def _is_reference_title_fragment(text: str, layout_label: str = "") -> bool:
    """Bibliography row truncated inside the title, before any tail.

    The continuation-fragment shapes above need publication
    apparatus; a row cut earlier (``Zeyuan Allen-Zhu and Yuanzhi
    Li. Backwa``, ``Adina Williams, Nikita Nangia, and Samuel
    Bowman. A b``, ``-efficient fine-tuning for transformer-based
    masked language-models, .``) carries only an author segment and
    a title stump, or a title stump ending in the hidden-year
    ``, .`` / ``, a.`` shell. The model echoes such stumps as names,
    repair echoes again, and one stump fails coverage for the whole
    document. Evidence stays conjunctive: entry-fragment length, no
    body-prose opener, and either an exclusively name-shaped author
    segment followed by a short title stump that does not open like
    a body sentence, or a lowercase/hyphen continuation ending in
    the hidden-year shell. A complete body sentence after an author
    mention is longer, opens like prose, or ends in real punctuation
    and stays translatable.
    """
    if layout_label in TITLE_LABELS or layout_label.endswith("_caption"):
        return False
    # Same numbered-entry label the caller strips: pdf_unicode keeps
    # "[1]" literal where the structured input hides it behind a
    # placeholder, and the author segment must read identically.
    plain = re.sub(r"^\[\d{1,4}\]\s+", "", plain_text(text))
    if not 20 <= len(plain) <= 110 or "?" in plain:
        return False
    if re.search(r"\b(?:we|our)\b", plain, re.IGNORECASE):
        return False
    first_word = re.match(r"[^A-Za-z]*([A-Za-z]+)", plain)
    if first_word and first_word.group(1).casefold() in _BODY_SEGMENT_OPENERS | {"where", "see"}:
        return False
    # Title stump with the year hidden behind a marker: ", ." / ", a."
    if (plain[:1].islower() or plain.startswith("-")) and re.search(r",\s*(?:[a-z]\s*)?\.$", plain):
        # Stripping engine placeholders can create the same `, .` shell
        # as a hidden bibliography year. Trust that shell only when the
        # source contains no placeholders, or exactly one trailing value;
        # interior formula placeholders make this weak reference cue
        # ambiguous and the row must remain accountable as prose.
        source_without_style = RICH_TAG_PATTERN.sub(" ", text)
        placeholders = list(ENGINE_PLACEHOLDER_PATTERN.finditer(source_without_style))
        if not placeholders:
            return True
        if len(placeholders) == 1 and re.search(
            r",\s*\{[vf]\d+\}\s*\.$", source_without_style, re.IGNORECASE
        ):
            return True
    for boundary in re.finditer(r"\.\s+", plain):
        authors = plain[: boundary.start()]
        title = plain[boundary.end() :]
        if not 3 <= len(authors) <= 120 or len(title) > 80:
            continue
        # A longer stump must be visibly truncated (no terminal
        # punctuation, lowercase tail word: "... online learning
        # and stochastic"); a complete short body sentence after an
        # author mention ends properly and stays translatable.
        if len(title) > 60 and (
            title.rstrip()[-1:] in ".!?" or not re.search(r"[a-zà-ÿ]$", title.rstrip())
        ):
            continue
        if "," not in authors and " and " not in authors:
            # A single-author stump ("William B. Dolan and Ch" cut
            # at the initial) needs the title itself visibly
            # truncated, or a body sentence after one name would
            # qualify.
            stump_words = re.findall(r"[A-Za-z]+", title)
            if not (
                1 <= len(stump_words) <= 3
                and (
                    title.rstrip().endswith("-")
                    or (len(stump_words[-1]) <= 3 and stump_words[-1][:1].isupper())
                )
            ):
                continue
        # A surname stump before "and <Name>" is extraction debris,
        # as in the author-list fragment shape.
        author_candidate = re.sub(r"^[a-z]{1,3}\s+and\s+", "", authors)
        if not _is_author_list(author_candidate):
            continue
        title_words = re.findall(r"[^\W\d_]+", title, flags=re.UNICODE)
        if not 1 <= len(title_words) <= 8:
            continue
        if title_words[0].casefold() in _BODY_SEGMENT_OPENERS:
            continue
        # A title stump is truncated or title-cased; a lowercase
        # verb phrase after the names is body prose.
        if title[:1].isupper() or title_words[0].casefold() in {"a", "an", "the"}:
            return True
    return False


def is_acm_citation(text: str) -> bool:
    """ACM may set the citation heading separately and wrap the DOI."""
    return bool(
        re.fullmatch(
            r"(?:ACM Reference Format: .+?|[A-Z][\w.-]+ [\w∗*.-]+, .+?, and [^:]+?)"
            r"\b(?:19|20)\d{2}\. .+?\bIn Proceedings of .+?"
            r"\d+ pages\. https?:\s*//doi\.org/10\.1145/\d+\.\s*\d+",
            " ".join(text.split()),
        )
    )


def _is_bibliographic_reference(text: str, layout_label: str = "") -> bool:
    plain = plain_text(text)
    if is_acm_citation(plain):
        return True
    # Extraction glues the author conjunction to its neighbours
    # ("ZhuandYuanzhi", ", andNandodeFreitas"); restore it so the
    # author-segment shapes below see the same entry in the batch
    # input and in the flattened pdf_unicode, whose spacing differs.
    plain = re.sub(r"([a-z])and([A-Z])", r"\1 and \2", plain)
    plain = re.sub(r"(?<=[,\s])and([A-Z])", r"and \1", plain)
    # A numbered entry's "[12]" label is bibliography apparatus, and
    # the two serializations disagree on it: the structured input
    # hides it behind a formula placeholder (stripped above) while
    # pdf_unicode keeps it literal. Without stripping, the same
    # author-list line is a reference in routing and prose at the
    # coverage gate, which then fails the whole paper for the echo
    # routing itself produced. The shapes below still require an
    # exclusively name-shaped segment plus publication evidence, so
    # a bracketed citation opening body prose stays translatable.
    plain = re.sub(r"^\[\d{1,4}\]\s+", "", plain)
    if _is_reference_continuation_fragment(plain, layout_label):
        return True
    if _is_reference_title_fragment(text, layout_label):
        return True
    if len(plain) < 50:
        return False
    # plain_text already rejoined line-break hyphenation.
    dehyphenated = plain
    if _is_author_list_year_reference(dehyphenated):
        return True
    if _is_author_title_venue_reference(dehyphenated):
        return True
    if _is_author_title_year_reference(dehyphenated):
        return True
    if _is_author_title_publication_reference(dehyphenated):
        return True
    # A whole bibliography column can arrive as one row: many entries,
    # each with its own author list, year, and venue. No single-entry
    # pattern matches, so the column reached the model, stayed English
    # (correctly), and then failed the final unchanged-English check
    # because no retained row covered it. Density is the evidence:
    # body prose does not carry four years, four venue mentions, and
    # three ", and <Author>" joins in one paragraph.
    if (
        len(re.findall(r"\b(?:18|19|20)\d{2}[a-z]?\b", dehyphenated)) >= 4
        and len(
            re.findall(
                r"\b(?:proceedings|conference|journal|arxiv|preprint|pages|advances in"
                r"|(?-i:In [A-Z]{2,10}, (?:19|20)\d{2}))\b",
                dehyphenated,
                re.IGNORECASE,
            )
        )
        >= 4
        and len(re.findall(r", and [A-Z]", dehyphenated)) >= 3
    ):
        return True

    surname = r"(?:[A-Za-z][A-Za-z'’.-]*\s+){0,2}[A-Z][A-Za-z'’.-]+"
    author = rf"{surname},\s*(?:[A-Z](?:\.-[A-Z]|-[A-Z])?\.\s*){{1,3}}"
    author_pattern = re.compile(rf"(?<![A-Za-z0-9]){author}")
    authors = author_pattern.match(plain)
    if authors is None:
        for authors in author_pattern.finditer(plain):
            prefix = plain[: authors.start()]
            has_reference_tail = re.search(
                r"\b(?:volume|vol\.?|pp\.?|proceedings|journal|review|pmlr)\b",
                prefix,
                re.IGNORECASE,
            )
            has_year = re.search(r"\b(?:18|19|20)\d{2}[a-z]?\b", prefix)
            if has_reference_tail and has_year:
                return True
        return False
    tail = plain[authors.end() :]
    has_year = bool(re.search(r"\b(?:18|19|20)\d{2}[a-z]?\b", tail))
    if not has_year:
        return bool(
            re.search(
                r"\b(?:in\s+)?proceedings of\b|\bjournal of\b|"
                r"\btransactions on\b|\bconference on\b",
                tail,
                re.IGNORECASE,
            )
        )
    named_publication = re.search(
        r"\b(?:journal|review|proceedings|conference|transactions|press|arxiv|preprint|"
        r"thesis|vol(?:ume)?|science|pp\.)\b",
        tail,
        re.IGNORECASE,
    )
    numbered_publication = _VOLUME_PAGES.search(tail)
    doi_or_url = re.search(r"\bdoi:\s*10\.|https?://", tail, re.IGNORECASE)
    return bool(named_publication or numbered_publication or doi_or_url)
