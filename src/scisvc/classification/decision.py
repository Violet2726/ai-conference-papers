"""Decide once whether a row needs translation, may be retained or must be preserved."""

import json
import re
import unicodedata
from dataclasses import dataclass

from scisvc.classification.annotations import (
    _has_inline_annotation,
    _has_residual_word_joined_to_identifier,
    _is_figure_annotation,
    _is_legal_notice,
    _is_proceedings_masthead,
    _is_pseudocode_block,
    _is_pseudocode_instruction_line,
    _is_split_residual_fragment,
    _is_venue_line,
    is_code_fragment,
)
from scisvc.classification.citations import _is_bibliographic_reference
from scisvc.classification.math import (
    _FORMULA_PROSE_CONNECTORS,
    _has_prose_context_around_negative_value,
    _has_prose_context_around_unicode_minus,
    _is_math_only_fragment,
    _quoted_negative_code_assignment,
)
from scisvc.classification.people import (
    _EMAIL_LIKE,
    _ORGANIZATION_WORDS,
    _PROSE_MARKERS,
    _SINGLE_EMAIL,
    _fold_word,
    _is_author_affiliation_row,
    _is_author_name_fragment,
    _is_parenthetical_unit_label,
    has_readable_prose,
    is_affiliation_line,
    is_author_line,
)
from scisvc.classification.signatures import (
    _NAME_PARTICLES,
    _is_author_list_fragment,
    _is_capitalized_phrase_list,
)
from scisvc.classification.surface import (
    KEYWORD_LIST_LABEL,
    TITLE_LABELS,
    plain_text,
    rejoin_line_break_hyphens,
)
from scisvc.text_shape import MARKER_PATTERN, is_uppercase_heading, strip_urls
from scisvc.vocabulary import COMMON_HEADINGS, FUNCTION_WORDS, HEADING_WORDS, RESIDUAL_ENGLISH_WORDS

_CITED_METHOD_TABLE_LABEL = re.compile(
    r"\+\s*(?:"
    r"[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*|[-+][A-Za-z0-9]+)+"
    r"|[A-Z]{2,}[A-Za-z0-9]*(?:[-+][A-Za-z0-9]+)*"
    r"|[A-Z][A-Z0-9]{1,}"
    r")\s*\(\s*[A-Z][A-Za-z'’.-]*"
    r"(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z'’.-]*))?"
    r",\s*(?:19|20)\d{2}[a-z]?\s*\)\s*"
)


_HYPHENATED_ACRONYM_LABEL = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z][A-Z0-9]*){1,3}")


def _is_prompt_schema_example(text: str) -> bool:
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return False
    if not isinstance(value, dict) or set(value) != {
        "Search Query",
        "Intent Inference",
        "User Tag",
    }:
        return False
    return (
        isinstance(value["Search Query"], list)
        and all(isinstance(item, str) and item == "xxx" for item in value["Search Query"])
        and value["Intent Inference"] == "xxx"
        and isinstance(value["User Tag"], str)
        and re.fullmatch(r"x{3,}", value["User Tag"]) is not None
    )


def _retention_evidence(text: str, layout_label: str = "") -> str | None:
    """Positive evidence that a row may legitimately stay in the source language.

    Classification decides how a row is translated, never whether prose
    is accountable: author, affiliation, and venue rows are sent to the
    model like any other row, and an unchanged or empty result is
    accepted only when this evidence is present. A heading or prose row
    misread as an author row (a table-of-contents entry, say) has no
    such evidence, so its echo is repaired or fails coverage visibly
    instead of being silently retained and excluded from the gate by
    the same classifier that skipped it.
    """
    if layout_label == KEYWORD_LIST_LABEL:
        return None
    if _is_bibliographic_reference(text, layout_label):
        return "reference"
    if _quoted_negative_code_assignment(plain_text(text)):
        return "code"
    # A prose assignment such as "temperature = −3 °C" also matches the
    # generic identifier-assignment code pattern. Resolve the explicit
    # natural-language negative-value context before that broader rule.
    if _has_prose_context_around_negative_value(plain_text(text)):
        return None
    if is_code_fragment(text) or _is_pseudocode_block(text):
        return "code"
    if (
        layout_label not in TITLE_LABELS
        and not layout_label.endswith("_caption")
        and _is_author_name_fragment(plain_text(text))
    ):
        # A wrapped bibliography author list extracted as a fallback
        # line ("iyarov, aaronrmm, F. Milo, Daniel, D. King, ... ,",
        # DPO; the same shape in SAC's references): name segments
        # with initials, trailing comma, no sentence apparatus. It
        # was sent as required prose, the model echoed the names,
        # and the repair chain burned requests on a row that is
        # retained by the same policy as the reference it came from.
        return "author_fragment"
    if _is_figure_annotation(text):
        return "annotation"
    if layout_label == "fallback_line" and _HYPHENATED_ACRONYM_LABEL.fullmatch(plain_text(text)):
        return "no_prose"
    # Plot legends contain labels, not sentence fragments.
    if _is_prompt_schema_example(plain_text(text)):
        return "no_prose"
    if layout_label == "fallback_line" and re.fullmatch(
        r"\[[A-Z][A-Z0-9]+(?:,\s*[A-Z][A-Z0-9]+)+\]"
        r"|\([a-z]\)\s+[A-Z][A-Za-z0-9]+(?:-[a-z0-9]+)+\s*&\s*[A-Z][A-Z0-9]+"
        r"|(?:\([a-z]\)\s*)?(?:ogbn-(?:arxiv|products|papers)|reddit|"
        r"amazon-ratings|roman-empire|minesweeper|tolokers|questions|flickr|yelp)"
        r"(?:\s*&(?:\s*[A-Z][A-Z0-9]*)?)?",
        plain_text(text),
        re.IGNORECASE,
    ):
        return "no_prose"
    if layout_label == "fallback_line" and _CITED_METHOD_TABLE_LABEL.fullmatch(plain_text(text)):
        # Results-table method labels such as `+ Freq-Exponential
        # (Gu et al., 2020)` have no translatable sentence. BabelDOC
        # extracts these cells as fallback lines; sending them to the
        # model produced empty output and failed whole-paper coverage.
        return "no_prose"
    if _has_inline_annotation(text) or _is_pseudocode_instruction_line(text):
        # The annotation/instruction is prose attached to notation;
        # it must not be screened as a math-only fragment. Evidence
        # stays short_fragment so an unchanged result is judged by
        # the annotation validation, not retained silently.
        return "short_fragment"
    if layout_label not in {
        "abandon",
        "author",
        "authors",
    } and _is_parenthetical_unit_label(text):
        # A unit/metric parenthetical is structural evidence the
        # row is a translatable label, decided before the
        # math-only, marked-name, and short-fragment shapes below
        # can retain it by spelling. Layout-abandon and author
        # rows keep their structural verdict instead.
        return None
    if _is_math_only_fragment(text):
        return "no_prose"
    if _has_residual_word_joined_to_identifier(text):
        return "short_fragment"
    if (
        not has_readable_prose(text)
        and not is_uppercase_heading(text)
        and not _is_split_residual_fragment(text)
    ):
        return "no_prose"
    if _is_venue_line(text):
        return "venue"
    if _is_proceedings_masthead(text):
        return "proceedings_masthead"
    if re.match(r"^[A-Z][a-z]+(?:[- ][A-Z][a-z]+){1,2}\s+CSIRO[’']s?\s+Data61\b", plain_text(text)):
        return "affiliation"
    if _is_legal_notice(text):
        # Copyright and license blocks are publication metadata, like
        # references; they may stay in the source language.
        return "legal"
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


_PRESERVE_EVIDENCE = frozenset(
    {
        "reference",
        "code",
        "no_prose",
        "annotation",
        "proceedings_masthead",
        "author_fragment",
    }
)


_UNSET = object()  # evidence=None is a real classification, not "not computed"


def _preserve_source_content(text: str, layout_label: str = "", evidence=_UNSET) -> bool:
    """Rows withheld from the model entirely, by policy or by content.

    Only objective non-prose, code, and bibliographic references are
    withheld. Everything else reaches the model; whether an unchanged
    result is acceptable is decided afterwards by retention evidence,
    so a classification error can no longer skip prose silently.
    """
    if evidence is _UNSET:
        evidence = _retention_evidence(text, layout_label)
    return evidence in _PRESERVE_EVIDENCE


_HEADING_CONNECTORS = frozenset({"and", "of", "the", "for", "in", "on", "with", "via", "to"})


def _is_section_heading(plain: str) -> bool:
    """Recognize numbered or vocabulary-based section headings.

    Title-case headings such as "3 Model Architecture" contain no lowercase
    prose word, so a prose-only rule classified them as untranslatable and
    accepted the model echoing them unchanged.
    """
    text = re.sub(r"\s+", " ", plain).strip()
    numbered = re.match(r"^(?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?\s+(.+)$", text)
    candidate = numbered.group(1) if numbered else text
    words = re.findall(r"[A-Za-z][A-Za-z-]*", candidate)
    if not 1 <= len(words) <= 8 or len(candidate) > 80:
        return False
    if re.search(r"[.!?;:]", candidate):
        return False
    content_words = [word for word in words if word.casefold() not in _HEADING_CONNECTORS]
    if not content_words:
        return False
    if numbered:
        return all(
            word.istitle() or word.isupper() or word.casefold() in _HEADING_CONNECTORS
            for word in words
        )
    return all(word.casefold() in HEADING_WORDS for word in content_words)


def _should_translate(source: str, layout_label: str = "", evidence=_UNSET) -> bool:
    if layout_label == KEYWORD_LIST_LABEL:
        return True
    if evidence is _UNSET:
        evidence = _retention_evidence(source, layout_label)
    if evidence in _PRESERVE_EVIDENCE:
        return False
    if evidence in {"marked_name", "contact", "affiliation", "venue", "legal"}:
        # Strong bibliographic evidence (author name, affiliation,
        # contact, venue, legal notice) outranks the layout label:
        # BabelDOC labels single author names "title" on some first
        # pages, and requiring translation there rejected the model's
        # correct echo of the name as untranslated prose (real96/97
        # Attention). The row still reaches the model in the batch;
        # evidence only decides that an unchanged result may stand.
        # Weaker shape evidence (short_fragment, name_sequence) does
        # not outrank a heading reading: "3 Model Architecture" and
        # all-caps section headings remain required below.
        return False
    if evidence == "layout_abandon":
        # The layout engine already discarded this region (figure
        # interior, running head): its rows are legends and labels,
        # not prose the paper stands on. A capitalized legend
        # ("TL;DR Summarization Win Rate vs Reference") must not
        # outrank that structural evidence via the phrase-list
        # heuristic below and fail the whole paper when the model
        # returns it empty. The row still reaches the model; a valid
        # translation is used, an empty or echoed one retains source.
        return False
    if layout_label not in {
        "abandon",
        "author",
        "authors",
    } and _is_parenthetical_unit_label(source):
        # The unit/metric parenthetical makes the label required
        # prose: an echoed header ("Distortion (RMSE {v1})") is
        # repaired or fails coverage visibly, like any other
        # untranslated row, instead of standing as a name.
        return True
    plain = plain_text(source)
    if _is_author_list_fragment(plain) or _is_capitalized_phrase_list(plain):
        return True
    if layout_label in {"abstract", "summary"}:
        return True
    if _has_prose_context_around_negative_value(plain_text(source)):
        return True
    if any(
        word.casefold() in _PROSE_MARKERS
        for word in re.findall(r"[A-Za-zΑ-ωϐ-ϖ]+", plain_text(source))
    ):
        return True
    if evidence == "short_fragment":
        if _has_inline_annotation(source) or _is_pseudocode_instruction_line(source):
            return True
        if _is_split_residual_fragment(source):
            return True
        if _has_residual_word_joined_to_identifier(source):
            return True
        words = re.findall(r"[A-Za-z]{2,}", plain_text(source))
        if len(words) == 1 and words[0].casefold() in RESIDUAL_ENGLISH_WORDS:
            return True
    if (
        evidence is None
        and re.search(r"\{\s*v\s*\d+\s*\}", source)
        and _FORMULA_PROSE_CONNECTORS.search(plain_text(source))
    ):
        # Formula-only rows were already screened as no_prose. An
        # ambiguous placeholder beside a prose connector stays required
        # even when that formula leaves only one visible English word.
        return True
    if layout_label in TITLE_LABELS:
        return True
    if is_uppercase_heading(source):
        return True
    heading = re.sub(r"^[\s\d.()]+|[\s\d.()]+$", "", plain).casefold()
    if heading in COMMON_HEADINGS:
        return True
    if _is_section_heading(plain):
        return True
    if evidence:
        return False
    if _has_prose_context_around_unicode_minus(plain):
        return True
    words = re.findall(r"[A-Za-z]{2,}", plain)
    return len(words) >= 2 and (
        any(word.islower() for word in words) or bool(re.search(r"[.!?;:]", plain))
    )


@dataclass(frozen=True, slots=True)
class RowClassification:
    """The one classification of a row, computed a single time.

    Routing, validation, and the coverage gate each used to call the
    evidence, preserve, and should-translate checks separately --
    each re-running the full pattern suite, and each free to disagree
    when handed a different label or text form. Consumers now share
    this value.
    """

    evidence: str | None
    preserve: bool
    should_translate: bool


def classify_row(text: str, layout_label: str = "") -> RowClassification:
    evidence = _retention_evidence(text, layout_label)
    should_translate = _should_translate(text, layout_label, evidence=evidence)
    if evidence == "name_sequence":
        # This weak shape can describe either author names or a
        # title-cased concept list. Keep it translatable unless a
        # caller has separately established structural bibliography
        # membership (those rows are routed before classification).
        should_translate = True
    return RowClassification(
        evidence=evidence,
        preserve=evidence in _PRESERVE_EVIDENCE,
        should_translate=should_translate,
    )
