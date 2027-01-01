"""Recognize bylines and affiliations without losing short prose or quantitative labels."""

import re
import unicodedata

from scisvc.classification.signatures import _author_segment_ok
from scisvc.protection import protect
from scisvc.text_shape import (
    CODE_PATTERN,
    LAYOUT_TOKEN_PATTERN,
    MARKER_PATTERN,
    RICH_TAG_PATTERN,
    strip_urls,
)
from scisvc.vocabulary import FUNCTION_WORDS, HEADING_WORDS, NAME_PARTICLES

_ORGANIZATION_WORDS = frozenset(
    {
        "university",
        "institute",
        "department",
        "school",
        "laboratory",
        "laboratories",
        "lab",
        "research",
        "center",
        "centre",
        "college",
        "faculty",
        "hospital",
        "academy",
        # Affiliations keep their source language; accented letters
        # arrive hidden in markers, so these are the stripped forms
        # ("Université" -> "Universite", "Département" ->
        # "Departement") alongside the unaccented spellings.
        "universite",
        "departement",
        "institut",
        "ecole",
        "laboratoire",
        "faculte",
        "universidad",
        "departamento",
        "instituto",
        "universitat",
    }
)


def _fold_word(word: str) -> str:
    """Casefold with diacritics stripped, for vocabulary matching.

    The same affiliation row reaches classification in two forms:
    the structured model row, where accented letters hide in markers
    ("Departement", "Universite"), and the flattened PDF text the
    output inspection reads, where they are present ("Département",
    "Université"). Vocabulary checks must answer the same for both.
    """
    decomposed = unicodedata.normalize("NFKD", word.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


_EMAIL_LIKE = re.compile(r"(?:\{[^}]*\}|[\w.+-]+(?:\s*,\s*[\w.+-]+)+)\s*@[\w.-]+")


_SINGLE_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")


# English sentence apparatus: a row carrying any of these is prose,
# however bibliographic its other words look. Affiliation noun phrases
# ("Department of Computer Science", "Departement d'informatique et
# de recherche operationnelle, Universite de Montreal") contain none.
_PROSE_MARKERS = frozenset(
    {
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "has",
        "have",
        "had",
        "can",
        "could",
        "will",
        "would",
        "we",
        "our",
        "temperature",
        "temperatures",
        "this",
        "that",
        "these",
        "those",
        "with",
        "from",
        "using",
        "based",
        "show",
        "shows",
        "shown",
        "propose",
        "proposes",
        "present",
        "presents",
        "improve",
        "improves",
        "achieve",
        "achieves",
        "compute",
        "use",
        "uses",
    }
)


# Row-shape predicates shared by routing, the coverage gate, and
# glossary filtering. They live with the rest of classification so
# "is this an author/affiliation/code row" has one answer; the
# glossary filter previously used copies in translation_quality whose
# organization vocabulary had already drifted from the routing one
# (accented and academy/hospital affiliations were recognized for
# retention but accepted as glossary terms).


def is_author_line(text: str, *, allow_single: bool = False) -> bool:
    if re.search(
        r"\bcorrespondence\s+to\s*:\s*[^@\r\n]{2,96}?"
        r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b",
        text,
        re.IGNORECASE,
    ):
        return True
    plain = RICH_TAG_PATTERN.sub(" ", text)
    plain = MARKER_PATTERN.sub(" ", plain)
    # TeX can draw a spacing accent between two letters of a name.
    # Ignore it for classification only. The byline stays in the PDF
    # with the original ink, spelling, superscripts and line breaks.
    if not plain.isascii():
        plain = "".join(
            c
            for i, c in enumerate(plain)
            if not (
                unicodedata.category(c) in {"Lm", "Sk", "Mn"}
                and 0 < i < len(plain) - 1
                and plain[i - 1].isalpha()
                and plain[i + 1].isalpha()
            )
        )
        # A superscript can also be the second affiliation in “¹,²”.
        # Split it like a printed digit without changing the source ink.
        plain = unicodedata.normalize("NFKC", plain)
    # BabelDOC placeholders ({v1} for a superscript affiliation marker,
    # {f1} for a formula) are not name words; a {vN} placeholder counts
    # as the affiliation marker it stands for.
    placeholder_markers = len(re.findall(r"\{v\d+\}", plain))
    plain = re.sub(r"\{[vf]\d+\}", " ", plain)
    if any(char in plain for char in "!?"):
        return False
    plain = _EMAIL_LIKE.sub(" ", plain)
    plain = _SINGLE_EMAIL.sub(" ", plain)
    plain = strip_urls(plain)
    plain = plain.replace("\ufffd", " ")
    # A leading section number ("3 Model Architecture") is not an
    # affiliation marker attached to a personal name.
    plain = re.sub(r"^\s*(?:[A-Z]\.)?\d+(?:\.\d+)*[.)]?\s+", " ", plain)
    plain = re.sub(r"\b([A-Z])\.", r"\1", plain)
    groups = [
        group.strip()
        for group in re.split(r"\d+|[,;|∗*†‡§¶]|\band\b|&", plain, flags=re.IGNORECASE)
        if group.strip()
    ]
    name_groups = []
    for group in groups:
        words = re.findall(r"[^\W\d_]+", group, flags=re.UNICODE)
        if words:
            name_groups.append(words)
    valid_groups = [
        words
        for words in name_groups
        if 2 <= len(words) <= 4 and all(word.istitle() or word.isupper() for word in words)
    ]
    if len(valid_groups) >= 2 and len(valid_groups) == len(name_groups):
        return True
    words = [word for group in name_groups for word in group]
    if (
        len(name_groups) >= 3
        and all(2 <= len(group) <= 4 for group in name_groups)
        and sum(word.istitle() or word.isupper() for word in words) >= len(words) - 1
    ):
        return True
    affiliation_markers = placeholder_markers + sum(
        char.isdigit() or char in "∗*†‡§¶" for char in plain
    )
    if (
        len(name_groups) == 1
        and 2 <= len(words) <= 4
        and affiliation_markers >= 1
        and all(word.istitle() or word.isupper() for word in words)
    ):
        return True
    if (
        allow_single
        and len(name_groups) == 1
        and 2 <= len(words) <= 4
        and all(word.istitle() or word.isupper() for word in words)
    ):
        return True
    # A capital-typeset title ("AN IMAGE IS WORTH ...: TRANSFORMERS
    # FOR ...") is a sequence of uppercase words just like an author
    # row, but function words and a subtitle colon never occur in a
    # list of personal names.
    title_like = ":" in plain or any(word.casefold() in FUNCTION_WORDS for word in words)
    if (
        len(words) >= 6
        and affiliation_markers >= 2
        and not title_like
        and all(word.istitle() or word.isupper() for word in words)
    ):
        return True
    # A bare sequence of personal names (no affiliation markers, commas, or
    # prose connectors) is an author line even when the layout label is only
    # "plain text". Headings and prose contain lowercase connectors or common
    # heading vocabulary, which a name sequence does not. The sequence must
    # be mostly title-case: an all-capitals sequence with no markers or
    # commas is a typeset title far more often than an author row.
    return (
        len(words) >= 6
        and not title_like
        and sum(word.istitle() for word in words) * 2 >= len(words)
        and all(
            word.istitle() or word.isupper() or (word[:1].isupper() and word.isalpha())
            for word in words
        )
        and not any(word.casefold() in HEADING_WORDS for word in words)
    )


def _contact_parts(text: str) -> tuple[set[str], str]:
    # Read complete addresses before lists sharing a domain. Otherwise
    # the domain of the first in "a@x.edu, b@y.edu" becomes a username.
    singles = _SINGLE_EMAIL.findall(text)
    rest = _SINGLE_EMAIL.sub(" ", text)
    groups = _EMAIL_LIKE.findall(rest)
    return {v.casefold() for v in (*singles, *groups)}, _EMAIL_LIKE.sub(" ", rest)


def address_line(text: str) -> set[str]:
    if "@" not in text:
        return set()
    addresses, other = _contact_parts(text)
    # A short field label can precede an address list. Any prose after
    # it must still be translated, even on the first page.
    if not other.strip(" ,;") or re.fullmatch(
        r"\s*[A-Za-z-]+(?:\s+[A-Za-z-]+)?\s*:\s*[,;\s]*", other
    ):
        return addresses
    return set()


def is_contact_block(plain: str, labels: set[str]) -> bool:
    """Retain names and addresses together only with independent PDF address lines."""
    addresses, names = _contact_parts(plain)
    if not addresses or not addresses.issubset(labels):
        return False
    if re.search(r"[!?;:@]|\.\s+[a-z]", names):
        return False
    words = re.findall(r"[^\W\d_]+", names)
    return sum(w[:1].isupper() for w in words) >= 3 and all(
        not w.islower() or w in NAME_PARTICLES or w in {"of", "the", "and", "for", "at", "in"}
        for w in words
    )


def is_affiliation_line(text: str) -> bool:
    plain = MARKER_PATTERN.sub(" ", RICH_TAG_PATTERN.sub(" ", text))
    # Author blocks combine name, affiliation, and email in one row, with
    # BabelDOC placeholders for superscript markers. Emails and
    # placeholders are not prose and must not disqualify the row.
    plain = _EMAIL_LIKE.sub(" ", plain)
    plain = _SINGLE_EMAIL.sub(" ", plain)
    plain = re.sub(r"\{[vf]\d+\}", " ", plain)
    plain = plain.strip().removesuffix(".").rstrip()
    return _institution(plain)


def _institution(plain: str, *, indexed: bool = False) -> bool:
    plain = re.sub(r"\b([A-Z])\.", r"\1", plain)
    if re.search(r"[.!?;:]|@|https?://", plain):
        return False
    words = re.findall(r"[^\W\d_]+", plain, flags=re.UNICODE)
    if not 2 <= len(words) <= 18 or not any(
        _fold_word(word) in _ORGANIZATION_WORDS for word in words
    ):
        return False
    if indexed:
        # Linked names may contain a descriptive phrase between two
        # institutions. Both ends must still read as proper names.
        return (
            words[0][0].isupper()
            and words[-1][0].isupper()
            and _fold_word(words[0]) not in _PROSE_MARKERS
        )
    connectors = {"of", "the", "and", "for", "at", "in", "de", "von"}
    return all(word.istitle() or word.isupper() or word.casefold() in connectors for word in words)


def indexed_affiliations(authors: str, text: str) -> bool:
    """A wrapped institution list must account for the preceding byline's labels."""
    indices = set(re.findall(r"\d+", unicodedata.normalize("NFKC", authors)))
    if len(indices) < 2:
        return False
    parts = re.split(r"(\d+)", unicodedata.normalize("NFKC", text))
    if parts[0].strip() or sorted(parts[1::2]) != sorted(indices):
        return False
    return all(_institution(entry, indexed=True) for entry in parts[2::2])


def has_readable_prose(text: str) -> bool:
    protected, _ = protect(text)
    plain = MARKER_PATTERN.sub(" ", protected)
    plain = CODE_PATTERN.sub(" ", plain)
    plain = LAYOUT_TOKEN_PATTERN.sub(" ", plain)
    return bool(re.search(r"[A-Za-z]{2,}|[\u3400-\u9fff]{2,}", plain))


def _is_author_affiliation_row(plain: str) -> bool:
    """Author list glued to its affiliation in one extracted row.

    First pages often extract as a single row: comma-joined names,
    then the affiliation noun phrase with no separator. When the
    affiliation is not English, its lowercase words trip the prose
    gate below and the row is forced through translation, which
    renders the institution in Chinese with accent fragments while
    keeping the names -- the opposite of the retention policy for
    author and affiliation rows. The conjunction is what carries
    the evidence: name-shaped segments before the first organization
    word, no sentence punctuation, and no English sentence apparatus
    anywhere in the row. A contribution footnote ("X is visiting
    Universite de Montreal from Ecole Polytechnique.") carries the
    apparatus and stays translatable, as does a concept list
    ("Precision, Recall, and Accuracy, Department of ..."), whose
    segments are single tokens rather than names.
    """
    if len(plain) > 400:
        return False
    # The flattened PDF text spells accents as combining marks after
    # a space ("D ́epartement", "Universit ́e") and glues affiliation
    # symbols to names ("Pouget-Abadie∗"); strip both so this form
    # and the marker form reach the same words.
    plain = unicodedata.normalize("NFKD", plain)
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    plain = re.sub(r"[∗*†‡§¶]", " ", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    # Accented letters hidden in markers split affiliation words
    # into a single-letter fragment and the rest ("D epartement",
    # "Universit e de Montr eal"); squash those fragments back for
    # this check only, so prose word counts elsewhere are untouched.
    plain = re.sub(r"\b([A-ZÀ-Þ]) (?=[a-zà-ÿ]{2,})", r"\1", plain)
    plain = re.sub(r"(?<=[^\W\d_]{2}) ([a-zà-ÿ])(?=[\s,]|$)", r"\1", plain)
    if re.search(r"[.!?;:]", re.sub(r"\b[A-Z]\.", "", plain)):
        return False
    words = list(re.finditer(r"[^\W\d_]+", plain, flags=re.UNICODE))
    folded = [_fold_word(match.group()) for match in words]
    if any(word in _PROSE_MARKERS for word in folded):
        return False
    org_index = next(
        (index for index, word in enumerate(folded) if word in _ORGANIZATION_WORDS),
        None,
    )
    if org_index is None:
        # An organization acronym after the byline is ambiguous on its own.
        # Require a comma-delimited postal address and no trailing prose.
        address = plain.rsplit(",", 2)
        if len(address) != 3 or not all(
            part.strip() and all(word[0].isupper() for word in part.split()) for part in address[1:]
        ):
            return False
        org_index = next(
            (
                i
                for i, match in enumerate(words)
                if match.group().isupper() and len(match.group()) > 1
            ),
            None,
        )
        if org_index is None or not all(
            match.group()[0].isupper()
            or (match.group() == "s" and plain[match.start() - 1] in "'’")
            for match in words[org_index:]
        ):
            return False
    if len(words) - org_index > 25:
        return False
    prefix = plain[: words[org_index].start()]
    segments = []
    for segment in prefix.split(","):
        segment = re.sub(r"^\s*and\s+", "", segment)
        # Affiliation superscripts extract as standalone digits or
        # symbols between names; they are apparatus, not name tokens.
        segment = " ".join(
            token for token in segment.split() if not re.fullmatch(r"[\d∗*†‡§¶]+", token)
        )
        if segment:
            segments.append(segment)
    if not segments or not all(_author_segment_ok(segment) for segment in segments):
        return False
    if any(word.casefold() in HEADING_WORDS for segment in segments for word in segment.split()):
        return False
    multi_token = sum(len(segment.split()) >= 2 for segment in segments)
    if len(segments) >= 2:
        return multi_token >= 2
    # One author, then the affiliation: the name is two to four
    # tokens and the tail is a noun phrase in its own language,
    # which is exactly the shape the lowercase gate misreads.
    return multi_token == 1 and len(segments[0].split()) <= 4


def _is_author_name_fragment(plain: str) -> bool:
    """A wrapped author list: comma-joined name segments, trailing comma.

    Several segments of one or two name tokens, at least two of them
    carrying an initial ("F. Milo", "D. King"), and no function
    words or digits anywhere. A concept list ("Precision, Recall,
    and Accuracy,") has no initials and carries the conjunction, so
    it stays translatable prose.
    """
    # Surname-initial author list cut before its title ("Schulman,
    # J., Wolski, F., Dhariwal, P., Radford, A., and", SAC
    # references as a plain-text row): the whole row is author
    # segments, so it is retained like the reference it came from.
    if re.fullmatch(
        r"(?:[A-Z][A-Za-z'’-]+,\s*(?:[A-Z]\.\s*){1,3},\s*){2,}"
        r"(?:and\s*)?(?:[A-Z][A-Za-z'’-]+,\s*(?:[A-Z]\.\s*){1,3},?\s*)?(?:and)?",
        plain.strip(),
    ):
        return True
    if not plain.rstrip().endswith(","):
        return False
    segments = [segment.strip() for segment in plain.rstrip().rstrip(",").split(",")]
    if len(segments) < 5:
        return False
    initials = 0
    for segment in segments:
        tokens = segment.split()
        if not 1 <= len(tokens) <= 2:
            return False
        for token in tokens:
            if re.fullmatch(r"[A-Z]\.", token):
                initials += 1
            elif not re.fullmatch(r"[A-Za-z][A-Za-z'’-]*", token):
                return False
            elif token.casefold() in FUNCTION_WORDS:
                return False
    return initials >= 2


def _is_parenthetical_unit_label(text: str) -> bool:
    """A short label whose parenthetical carries its unit or metric.

    Table and axis headers extract as fallback lines shaped as a
    name plus a parenthesised unit ("Rate (bits/dim)",
    "Distortion (RMSE {v1})", "Accuracy (%)"). Word shape alone
    misread the second as a marked author name -- the formula
    placeholder inside the parentheses is not an affiliation
    superscript -- and the third as an untranslatable short
    fragment, so one table's column headers were translated or
    retained by spelling accident. The parenthetical is the
    structural evidence: a unit, symbol, slash-unit, lowercase
    unit phrase, or formula placeholder there makes the label
    translatable prose whose echo must not stand.

    The ambiguous forms -- a bare acronym or short unit symbol,
    which an author row can also carry as an institution
    ("John Smith (MIT)", "Peak Memory (GB)") -- additionally
    require the label itself to not be name-shaped: a single word
    ("Distortion (RMSE)", "Memory (GB)") or a label with a
    lowercase content word ("mean accuracy (AUC)"). Organization
    words never qualify, whatever the parenthetical holds.
    """
    plain = RICH_TAG_PATTERN.sub(" ", text)
    plain = MARKER_PATTERN.sub(" ", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    match = re.fullmatch(
        r"([A-Za-z][A-Za-z'’-]*(?: [A-Za-z][A-Za-z'’-]*)*) \(([^()]*)\)\.?",
        plain,
    )
    if match is None:
        return False
    label, unit = match.group(1), match.group(2).strip()
    words = label.split()
    if len(words) > 5 or not unit:
        return False
    if any(_fold_word(word) in _ORGANIZATION_WORDS for word in words):
        return False
    if is_affiliation_line(plain):
        return False
    # Distinctive unit forms an author or institution row does not
    # carry: a formula placeholder alone, a percent/degree symbol,
    # a slash unit of lowercase or single-letter parts ("bits/dim",
    # "m/s", "tokens/s", "%/year" -- not "MIT/Stanford"), a
    # lowercase unit phrase ("seconds", "bits per dimension"), or
    # a mixed-case frequency/decibel symbol.
    if re.fullmatch(r"\{[vf]\d+\}", unit, flags=re.IGNORECASE):
        return True
    if re.fullmatch(r"[%‰°][A-Za-z]?", unit):
        return True
    if re.fullmatch(r"\d+\s*/\s*\d+", unit):
        return len(words) > 1 and any(re.search(r"[a-z]{2}", word) for word in words)
    if "/" in unit:
        return all(re.fullmatch(r"[a-z]+(?:\^\d)?|%", part.strip()) for part in unit.split("/"))
    if re.fullmatch(r"[a-z]+(?: [a-z]+)*", unit):
        return True
    if re.fullmatch(r"[kMG]Hz|dB", unit):
        return True
    # Ambiguous forms: a bare acronym or short symbol, optionally
    # with the formula placeholder the metric was extracted with
    # ("RMSE {v1}"). Name-shaped labels stay retainable.
    if re.fullmatch(r"(?:[A-Z][A-Z0-9]{0,9}|[A-Za-z]{1,3})(?: \{[vf]\d+\})?", unit):
        name_shaped = (
            len(words) >= 2
            and all(word[:1].isupper() for word in words)
            and not any(word.islower() and word.casefold() not in FUNCTION_WORDS for word in words)
        )
        return not name_shaped
    return False
