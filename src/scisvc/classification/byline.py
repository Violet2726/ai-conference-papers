"""Classify bylines, affiliation footnotes and short ambiguous fragments."""

import re
import unicodedata

from scisvc.classification.people import (
    _EMAIL_LIKE,
    _ORGANIZATION_WORDS,
    _SINGLE_EMAIL,
    _fold_word,
    _is_author_affiliation_row,
    is_affiliation_line,
    is_author_line,
)
from scisvc.classification.signatures import (
    _NAME_PARTICLES,
)
from scisvc.classification.surface import (
    TITLE_LABELS,
    rejoin_line_break_hyphens,
)
from scisvc.text_shape import MARKER_PATTERN, strip_urls
from scisvc.vocabulary import FUNCTION_WORDS, HEADING_WORDS


def byline_evidence(text: str, layout_label: str) -> str | None:
    """Require explicit evidence for author-like text appearing in a title region."""
    plain = re.sub(r"<[^>]*>", " ", text)
    plain = MARKER_PATTERN.sub(" ", plain)
    affiliation_markers = len(re.findall(r"\{v\d+\}", plain)) + sum(
        char in "∗*†‡§¶" for char in plain
    )
    # An accented letter hidden in a placeholder splits its word into a
    # single capital and a lowercase fragment ("ETH Z</style>{v3}
    # <style>urich" for
    # Zurich); squash it back so the word-shape checks below judge the
    # name/affiliation row that is actually there. The fragment alone
    # reads as lowercase prose and disqualified the row from every
    # retention shape, sending an author block to translation, where
    # the model's correct echo failed coverage for the whole paper.
    plain = re.sub(r"\b([A-ZÀ-Þ])\s*\{[vf]\d+\}\s*(?=[a-zà-ÿ])", r"\1", plain)
    # The flattened pdf_unicode form spells the same accent as a
    # combining mark after a space ("ETH Z \u0308urich"); normalize it
    # away and squash the split word, so routing (structured row)
    # and the coverage gate (pdf_unicode) judge the same row. The
    # two serializations disagreeing is what failed this paper at
    # the gate after routing had already retained the row.
    plain = unicodedata.normalize("NFKD", plain)
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    plain = re.sub(r"\b([A-ZÀ-Þ]) (?=[a-zà-ÿ]{2,})", r"\1", plain)
    if affiliation_markers:
        # BabelDOC uses the same {vN} spelling for formula placeholders
        # and affiliation superscripts in every layout, so a marker is
        # neither evidence for nor against retention by itself: the
        # shared checks below judge the words, exactly as for a row
        # without markers. Protected formulas with prose (for example,
        # "Therefore, H{v1}H{v2}with probability one.") fail the
        # lowercase-prose gate there, while a multi-affiliation
        # footnote whose superscripts and correspondence email arrive
        # as markers reaches the organization check instead of being
        # disqualified for not being an author line.
        if layout_label in TITLE_LABELS and re.match(r"^(?:[A-Z]\.)?\d+(?:\.\d+)*\.?\s+", plain):
            return None
        marker_free_source = re.sub(r"\{[vf]\d+\}", " ", plain)
        if is_affiliation_line(marker_free_source):
            return "affiliation"
    plain = re.sub(r"\{[vf]\d+\}", " ", plain)
    has_email = "@" in plain
    plain = _EMAIL_LIKE.sub(" ", plain)
    plain = _SINGLE_EMAIL.sub(" ", plain)
    plain = rejoin_line_break_hyphens(strip_urls(plain))
    words = re.findall(r"[^\W\d_]+", plain, flags=re.UNICODE)
    if not words:
        return "no_prose"
    if _is_author_affiliation_row(plain):
        return "affiliation"
    lowercase = [word for word in words if word.islower()]
    lowercase_content = [word for word in lowercase if word.casefold() not in FUNCTION_WORDS]
    # Sentence prose must be translated even when it shares a row with
    # an email or affiliation (contribution and availability footnotes).
    # Contact rows whose only lowercase words are connectors ("Department
    # of Statistics ... Correspondence to:") remain retainable. The
    # screen does not apply to non-sentence abandon/author rows: the
    # layout engine's structural verdict is decided below, and
    # returning None here for lowercase-shaped abandon text (a
    # footnote URL fragment split across lines) made that verdict
    # unreachable, so an empty model result failed the whole paper.
    # Sentence prose in an abandon row (lowercase function words:
    # "is visiting ... from ...") stays accountable, and specific
    # evidence below (contact, affiliation, marked name) still wins
    # over the generic abandon verdict.
    sentence_like = any(word.islower() and word.casefold() in FUNCTION_WORDS for word in words)
    if not (layout_label in {"abandon", "author", "authors"} and not sentence_like) and (
        len(lowercase_content) >= 3
        or (len(lowercase) - len(lowercase_content) >= 2 and lowercase_content)
    ):
        return None
    if has_email:
        return "contact"
    if any(_fold_word(word) in _ORGANIZATION_WORDS for word in words):
        return "affiliation"
    if (
        affiliation_markers
        and all(word[:1].isupper() or word.casefold() in _NAME_PARTICLES for word in words)
        and not any(
            word.casefold() in HEADING_WORDS or word.casefold() in FUNCTION_WORDS for word in words
        )
    ):
        # A superscript marker on a name-shaped row is an affiliation
        # marker; the same marker on prose or a heading (a formula
        # placeholder, "Related Work{v1}") is not.
        return "marked_name"
    if (
        MARKER_PATTERN.search(text)
        and 2 <= len(words) <= 4
        and not re.search(r"\d", plain)
        and all(word[:1].isupper() for word in words)
        and not any(
            word.casefold() in HEADING_WORDS or word.casefold() in FUNCTION_WORDS for word in words
        )
    ):
        # An author name whose affiliation superscript arrives as an
        # engine placeholder marker, mislabelled as a title by layout
        # ("Llion Jones[[V1]]"): the marker hides the superscript the
        # affiliation-marker check above looks for, so the model's
        # correct echo of the name was rejected as untranslated prose.
        # Heading-shaped rows stay accountable: heading and function
        # words disqualify, as do digits (section/page numbers).
        return "marked_name"
    # An affiliation number can be attached to one surname and
    # separated from the next. Only accept a repeated final marker.
    if layout_label in TITLE_LABELS:
        plain = re.sub(
            r"([A-Za-z])(\d{1,2})\s+([A-Z][a-z]+\s+[A-Z][a-z]+)\s+\2$",
            r"\1\2 \3\2",
            plain,
        )
    if (
        layout_label in TITLE_LABELS
        and is_author_line(text)
        and re.search(r"[^\W\d_]\d{1,2}(?=$|[\s,;])", plain)
        and not re.search(r"(?:^|\s)\d", plain)
        and ":" not in plain
        and not any(
            word.casefold() in HEADING_WORDS or word.casefold() in FUNCTION_WORDS for word in words
        )
    ):
        # The affiliation superscript flattened into the text itself
        # ("Anonymous Authors1", "John Smith1, Jane Doe2") is the same
        # marker as the {vN}/symbol/slot serializations above, and the
        # author-line reading is the evidence: layout engines label
        # such first-page author rows "title", and requiring
        # translation there rejected the model's correct echo as
        # untranslated prose. Standalone digits disqualify -- a
        # table-of-contents heading ("7 Related Work 39") carries
        # section and page numbers as separate tokens, never glued
        # to a name -- as do heading and function words.
        return "marked_name"
    if layout_label in TITLE_LABELS:
        # A title-labelled row without contact, organization, or marker
        # evidence is a heading ("7 Related Work 39"), not an author row.
        return None
    if layout_label in {"abandon", "author", "authors"}:
        return "layout_abandon"
    if not affiliation_markers and len(words) <= 4 and len(lowercase_content) <= 1:
        # Figure labels and single names ("identity", "Sam McCandlish").
        # A short sentence ("The rate is 3 ms.") has more lowercase
        # content words and stays required prose, as does a short
        # formula fragment whose markers hide the mathematics
        # ("{v1} for every", "where {v1}and {v2}.").
        return "short_fragment"
    digit_tokens = re.findall(r"\d+(?:\.\d+)*", plain)
    if (
        len(words) >= 6
        # Affiliation superscripts are short standalone integers between
        # names; table-of-contents rows carry section numbers, page
        # numbers, or dotted leaders instead.
        and all(len(token) <= 2 and token.isdigit() for token in digit_tokens)
        and not plain.lstrip()[:1].isdigit()
        and ". ." not in plain
        and all(word[:1].isupper() for word in words)
        and not any(word.casefold() in FUNCTION_WORDS for word in words)
    ):
        # An author glued to two affiliations ("Shehzaad Dhuliawala
        # Meta AI & ETH Zurich") is name-shaped like a concept list,
        # but the ampersand joining acronym-bearing organizations
        # after several capitalized name tokens is affiliation
        # evidence, not a heading: requiring translation rejected
        # the model's correct echo and failed the whole paper. A
        # title ("Attention & Transformers in NLP") has too few
        # capitalized tokens before the ampersand to qualify.
        before_ampersand = plain.split("&", 1)[0] if "&" in plain else ""
        if (
            len(re.findall(r"[^\W\d_]+", before_ampersand, flags=re.UNICODE)) >= 3
            and any(word.isupper() and len(word) >= 2 for word in words)
            and not any(word.casefold() in HEADING_WORDS for word in words)
        ):
            return "affiliation"
        return "name_sequence"
    return None
