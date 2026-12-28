"""Parsing, normalization and identifier routing are deliberately separate."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, fields
from dataclasses import field as data_field
from itertools import pairwise
from typing import Any
from urllib.parse import unquote

from .errors import InvalidQuery

SEARCH_FIELDS = ("title", "abstract", "topic", "author")
ALL_FIELDS = 0b1111
CONTENT_FIELDS = 0b0111
# Grammatical words are ignored only in topic exploration. Keep them in
# the sequence so a missing preposition never invents a phrase match.
STOP = frozenset(
    "a an and are as at be been being but by can could did do does for from has have had he her "
    "here how i if in into is it its may me my of on or our she should such that the their them "
    "there these they this those to was we were what when where which who why will with would "
    "you your".split()
)
MULTI = ("editions", "venues", "years", "tracks", "topics", "presentations")
SORTS = ("relevance", "year", "oldest", "title")
FORMS = {
    s + "s": s
    for s in "model network agent transformer dataset encoder decoder embedding token graph video image sample".split()
}
GREEK = dict(
    zip(
        "αβγδεζηθικλμνξοπρστυφχψω",
        "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega".split(),
        strict=True,
    )
)
# Keep suffixes in method names (ScanNet++, QuIP#, A*). A combining
# mark after a letter belongs to it, including marks produced by casefold.
TOKEN = re.compile(r"[^\W\d_]\*(?![^\W_])|[^\W_](?:[^\W_]|[\u0300-\u036f])*(?:(?:\+\+|#)(?![^\W_]))?")
LEXEME = re.compile(r'(-?)(?:([A-Za-z]+):)?(?:"([^"]*)"|([^\s"]+))(?=$|\s)')
PAPER_ID = re.compile(r"([a-zA-Z][a-zA-Z0-9]{1,15})-([0-9]{4})-([A-Za-z0-9_-][\w.-]*)", re.ASCII)
ARXIV = re.compile(r"[0-9]{2}(?:0[1-9]|1[0-2])\.[0-9]{4,5}(?:v[1-9][0-9]*)?")
OPENREVIEW = re.compile(r"[-_A-Za-z0-9]{8,14}")
DOI = re.compile(r"10\.[0-9]{4,9}/[^\s<>\x00-\x1f\x7f-\x9f\ufeff]+")
LINK = re.compile(r"(?ai:https?://([a-z0-9.-]+))(/[^?#]*)(?:\?([^#]+))?")
HOSTS = frozenset(
    (
        "papers.example.invalid",
        "openaccess.thecvf.com",
        "cvpr.thecvf.com",
        "aclanthology.org",
        "proceedings.neurips.cc",
        "proceedings.iclr.cc",
        "proceedings.mlr.press",
        "ojs.aaai.org",
        "dl.acm.org",
        "dblp.org",
        "arxiv.org",
        "raw.githubusercontent.com",
    )
)


def _trim(value: str) -> str:
    # Normalize the two whitespace characters on which Python and JS disagree.
    return value.replace("\ufeff", " ").replace("\x85", " ").strip()


def _checked_text(value: str, name: str, limit: int) -> str:
    if (
        not isinstance(value, str)
        or len(value) > limit
        or re.search(r"[\0-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value)
    ):
        raise InvalidQuery("invalid_text", field=name, limit=limit)
    return _trim(value)


@dataclass(frozen=True, slots=True)
class Query:
    q: str = ""
    editions: Iterable[str] = ()
    venues: Iterable[str] = ()
    years: Iterable[int] = ()
    tracks: Iterable[str] = ()
    topics: Iterable[str] = ()
    presentations: Iterable[str] = ()
    author: str = ""
    sort: str = "relevance"
    expand: bool = False
    explore: bool = False
    include_inactive: bool = False
    with_abstract: bool = False

    def __post_init__(self) -> None:
        for name, limit in (("q", 512), ("author", 160)):
            value = getattr(self, name)
            object.__setattr__(self, name, _checked_text(value, name, limit))
        for name in MULTI:
            v = getattr(self, name)
            if not isinstance(v, (tuple, list, set, frozenset)) or len(v) > 128:
                raise InvalidQuery("invalid_filter", field=name)
            if any(
                (type(val) is not int or not 1900 <= val <= 2200)
                if name == "years"
                else (
                    not isinstance(val, str)
                    or not val
                    or len(val) > 512
                    or re.search(r"[\x00-\x1f\ud800-\udfff]", val)
                )
                for val in v
            ):
                raise InvalidQuery("invalid_filter", field=name)
            if name in {"venues", "editions"}:
                # Both the printed acronym (ACM MM) and the catalog slug
                # (acmmm) serialize to the same search and cursor identity.
                v = [val.lower().replace(" ", "") for val in v]
                if "" in v:
                    raise InvalidQuery("invalid_filter", field=name)
            object.__setattr__(self, name, tuple(sorted(set(v))))
        if (
            self.sort not in SORTS
            or type(self.expand) is not bool
            or type(self.explore) is not bool
            or type(self.include_inactive) is not bool
            or type(self.with_abstract) is not bool
        ):
            raise InvalidQuery("invalid_option")

    @classmethod
    def for_title(cls, title: str, **options: Any) -> Query:
        """Find a sequence of title words. A copied title never supplies query operators."""
        if "q" in options or options.get("explore"):
            raise InvalidQuery("exclusive", field="title")
        raw = _checked_text(title, "title", 504)
        # Quotes are word boundaries. Preserve scientific symbols inside
        # the literal, where no part of the title can become an operator.
        literal = re.sub(r'[\s"]+', " ", raw).strip()
        if not words(literal):
            raise InvalidQuery("no_tokens", field="title")
        return cls.parse({"q": f'title:"{literal}"', **options})

    @classmethod
    def parse(cls, value: Any) -> Query:
        if isinstance(value, Query):
            return value
        if not isinstance(value, dict) or set(value) - {f.name for f in fields(cls)}:
            raise InvalidQuery("unknown_field")
        return cls(**value)

    def json(self) -> dict[str, Any]:
        data = asdict(self)
        default = asdict(Query())
        return {
            k: list(v) if k in MULTI else v
            for k, v in data.items()
            if k in ("q", "editions", "sort", "expand") or v != default[k]
        }


def normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _term(word: str) -> str:
    return GREEK.get(word, FORMS.get(word, word))


def words(value: str) -> tuple[str, ...]:
    return tuple(_term(x) for x in TOKEN.findall(normalize(value)))


def title_candidate(query: Query) -> str | None:
    """Only a complete title may disambiguate punctuation in a plain query.

    Keep ordinary keyword conjunctions broad. Explicit fields always use
    the grammar, including partial title phrases.
    """
    value = query.q
    if not value or query.explore:
        return None
    if quoted := re.fullmatch(r'title:"([^"]+)"', value):
        return quoted[1]
    if not re.search(r"\s", value) or re.search(r"(?:^|\s)-?(?:title|abstract|topic|author):", value):
        return None
    if len(value.split()) > 24 or re.search(r'[:()"*]|(?:^|\s)(?:-|(?:OR|[^\w\s]+)(?:\s|$))', value):
        return value
    return None


def title_lookup_key(value: str) -> str:
    return "title:" + " ".join(normalize(value).split())


def title_postings(titles: list[str]) -> dict[str, list[int]]:
    """Map each full spelling to all titles containing its token sequence.

    A single ordinal proves that a phrase is unique. Count longer titles as
    well, even if they differ in punctuation, plurals or capitalization.
    """
    spellings: dict[tuple[str, ...], set[str]] = {}
    for title in titles:
        if tokens := words(title):
            spellings.setdefault(tokens, set()).add(title_lookup_key(title))
    result: dict[str, list[int]] = {}
    for n, title in enumerate(titles):
        tokens = words(title)
        for start in range(len(tokens)):
            for end in range(start + 1, len(tokens) + 1):
                if keys := spellings.get(tokens[start:end]):
                    for key in sorted(keys):
                        hits = result.setdefault(key, [])
                        if not hits or hits[-1] != n:
                            hits.append(n)
    return result


def spans(value: str) -> Iterator[tuple[str, int, int]]:
    """Map the normalized words back to Unicode scalar offsets in the original."""
    normalized = normalize(value)
    if value.isascii():
        for m in TOKEN.finditer(normalized):
            yield _term(m[0]), m.start(), m.end()
        return
    # The source and its NFKC form have the same decomposed length.
    # Use NFKD positions as a common coordinate system across composition
    # (including Hangul) and expansion, then account for case folding.
    original = [index for index, ch in enumerate(value) for _ in unicodedata.normalize("NFKD", ch)]
    offsets: list[tuple[int, int]] = []
    cursor = 0
    for ch in unicodedata.normalize("NFKC", value):
        end = cursor + len(unicodedata.normalize("NFKD", ch))
        offsets.extend([(original[cursor], original[end - 1] + 1)] * len(ch.casefold()))
        cursor = end
    for m in TOKEN.finditer(normalized):
        yield _term(m[0]), offsets[m.start()][0], offsets[m.end() - 1][1]


@dataclass(frozen=True, slots=True)
class Atom:
    terms: tuple[str, ...]
    fields: int = ALL_FIELDS
    prefix: bool = False
    alias: tuple[str, ...] = ()
    inflection: str = ""


@dataclass(slots=True)
class Expression:
    groups: list[list[Atom]]
    excluded: list[Atom]
    author: tuple[str, ...]
    exploration: tuple[str, ...] = ()
    support: dict[Atom, tuple[Atom, ...]] = data_field(default_factory=dict)

    def phrases(self, group: list[Atom]) -> Iterator[tuple[Atom, int]]:
        """Ordered evidence within one field, in quarters of a phrase score."""
        sequence: list[Atom | None]
        if self.exploration:
            lookup = {a.terms[0]: a for a in group}
            # Retain the gaps left by grammatical words.
            sequence = [lookup.get(word) for word in self.exploration]
        else:
            sequence = list(group)
        for left, right in dict.fromkeys(pairwise(sequence)):
            if left and right and not left.prefix and not right.prefix:
                fields = left.fields & right.fields & 3
                if fields and len(left.terms) == len(right.terms) == 1:
                    yield Atom(left.terms + right.terms, fields), 1
        if len(sequence) < 2:
            return
        fields = 3
        terms: list[str] = []
        for atom in sequence:
            if not atom or atom.prefix:
                return
            fields &= atom.fields
            terms.extend(atom.terms)
        if fields:
            yield Atom(tuple(terms), fields), 2


def parse_expression(
    query: Query,
    *,
    identifier: bool = False,
    lexicon: dict | None = None,
    literal: str | None = None,
) -> Expression:
    q = "" if identifier else query.q
    author = tuple(dict.fromkeys(words(query.author)))
    if query.author and (not author or len(author) > 24):
        raise InvalidQuery("invalid_author", field="author")
    if literal:
        return Expression([[Atom(words(literal), 1)]], [], author)
    aliases = lexicon["aliases"] if lexicon and query.expand else {}
    if query.explore and q:
        inflections = lexicon["inflections"] if lexicon else {}
        sequence = words(q)
        terms = tuple(w for w in dict.fromkeys(sequence) if w not in STOP)
        if not terms:
            raise InvalidQuery("no_tokens", field="q")
        if len(terms) > 48:
            raise InvalidQuery("too_many_atoms", limit=48)
        atoms = []
        for w in terms:
            other = inflections.get(w, "")
            expansion = aliases.get(w) or aliases.get(other)
            atoms.append(Atom((w,), CONTENT_FIELDS, alias=tuple(expansion or ()), inflection=other))
        # Related forms support ranking only. Keep them out of the
        # original clauses, their document frequencies and phrase positions.
        support = {}
        if lexicon and len(atoms) > 1:
            for atom in atoms:
                if related := lexicon["related"].get(atom.terms[0]):
                    support[atom] = tuple(
                        Atom((w,), CONTENT_FIELDS, inflection=inflections.get(w, "")) for w in related
                    )
        return Expression([atoms], [], author, sequence, support)
    groups: list[list[Atom]] = [[]]
    excluded: list[Atom] = []
    i = count = 0
    while i < len(q):
        if q[i].isspace():
            i += 1
            continue
        m = LEXEME.match(q, i)
        if not m:
            raise InvalidQuery("syntax", position=i)
        neg, label, phrase, plain = m.groups()
        start = i
        i = m.end()
        if m[0] == "OR":
            if not groups[-1] or len(groups) >= 8:
                raise InvalidQuery("or_group", position=start)
            groups.append([])
            continue
        if label and label not in SEARCH_FIELDS:
            raise InvalidQuery("field", position=start)
        field = SEARCH_FIELDS.index(label) if label else None
        text = plain if plain is not None else phrase
        if plain is not None and any(x in text for x in "():"):
            raise InvalidQuery("unsupported_syntax", position=start)
        terms = words(text)
        prefix = plain is not None and text.count("*") > sum(t.endswith("*") for t in terms)
        if not terms:
            raise InvalidQuery("no_tokens", position=start)
        if prefix and (
            text.count("*") != 1 or not text.endswith("*") or len(terms) != 1 or len(terms[0]) < 3
        ):
            raise InvalidQuery("prefix", position=start)
        count += 1
        if count > 24:
            raise InvalidQuery("too_many_atoms", limit=24)
        alias = (
            aliases.get(terms[0], [])
            if len(terms) == 1 and not (neg or prefix or phrase is not None or field == 3)
            else []
        )
        atom = Atom(terms, ALL_FIELDS if field is None else 1 << field, prefix, tuple(alias))
        target = excluded if neg else groups[-1]
        target.append(atom)
    if len(groups) > 1 and not groups[-1]:
        raise InvalidQuery("or_group", position=len(q))
    if excluded and not groups[0] and not (query.venues or query.years or query.editions):
        raise InvalidQuery("exclusion_needs_scope")
    return Expression(groups, excluded, author)


def identifier(text: str) -> tuple[str, bool] | None:
    """Key and whether a miss may fall back to lexical search (bare forum tokens only)."""
    text = _trim(text)
    if m := PAPER_ID.fullmatch(text):
        return ("id:" + m[1].lower() + "-" + m[2] + "-" + m[3], False)
    if re.match(r"^[a-zA-Z][a-zA-Z0-9]{1,15}-[0-9]{4}-", text):
        raise InvalidQuery("invalid_identifier")
    if re.match(r"^(?:(?ai:doi)\s*:|10\.[0-9]{4,})", text):
        doi = re.sub(r"^(?ai:doi)\s*:\s*", "", text)
        if DOI.fullmatch(doi):
            return ("doi:" + doi.lower(), False)
        raise InvalidQuery("invalid_doi")
    if re.match(r"^arxiv:", text, re.I | re.ASCII):
        value = text.split(":", 1)[1].strip()
        if not ARXIV.fullmatch(value):
            raise InvalidQuery("invalid_identifier")
        return ("arxiv:" + value, False)
    if re.match(r"^openreview:", text, re.I | re.ASCII):
        value = text.split(":", 1)[1].strip()
        if not OPENREVIEW.fullmatch(value):
            raise InvalidQuery("invalid_identifier")
        return ("or:" + value, False)
    if re.match(
        r"^(?:[a-z]+://|(?:dx\.)?doi\.org/|openreview\.net/|arxiv\.org/)", text, re.I | re.ASCII
    ):
        # Match the supplied publisher path, never a browser-resolved alias.
        # A dot segment could silently select a different paper.
        link = LINK.fullmatch(text if "://" in text else "https://" + text)
        if not link or re.search(r"%(?![a-fA-F0-9]{2})", text):
            raise InvalidQuery("invalid_link")
        host = link[1].lower()
        query = link[3] or ""
        try:
            path = unquote(link[2], errors="strict")
            code = unquote(query[3:], errors="strict") if query.startswith("id=") else ""
        except UnicodeError:
            raise InvalidQuery("invalid_link") from None
        if re.search(r"[\s\\\x00-\x1f\x7f-\x9f\ufeff]", path) or any(
            part in {".", ".."} for part in path.split("/")
        ):
            raise InvalidQuery("invalid_link")
        if host == "openreview.net" and path in ("/forum", "/pdf") and OPENREVIEW.fullmatch(code):
            return ("or:" + code, False)
        if query:
            raise InvalidQuery("invalid_link")
        if host in ("doi.org", "dx.doi.org") and DOI.fullmatch(path[1:]):
            return ("doi:" + path[1:].lower(), False)
        if host == "arxiv.org":
            if match := re.fullmatch(r"/(abs|pdf)/([^/]+)/?", path):
                value = match[2].removesuffix(".pdf") if match[1] == "pdf" else match[2]
                if ARXIV.fullmatch(value):
                    return ("arxiv:" + value, False)
            raise InvalidQuery("invalid_link")
        if host == "dblp.org" and path.startswith("/rec/"):
            path = path.removesuffix(".html")
        if host in HOSTS and path.strip("/"):
            return ("url:" + host + path.rstrip("/"), False)
        raise InvalidQuery("invalid_link")
    if OPENREVIEW.fullmatch(text):
        return ("or:" + text, True)
    return None


def record_keys(row: dict) -> set[str]:
    """Only an attested preprint version and its unversioned record are aliases."""
    keys = set()
    for field in ("id", "url", "pdf_url", "doi"):
        if value := row[field]:
            route = identifier(value)
            if route is None:
                raise ValueError(f"unsupported {field}")
            keys.add(route[0])
    if row["openreview_id"]:
        keys.add("or:" + row["openreview_id"])
    credit = row["evidence"]["abstract"]
    preprint = row["evidence"].get("preprint")
    if credit and credit["provider"] == "arxiv":
        preprint = credit["locator"]
    if preprint:
        route = identifier(preprint)
        if not route or not route[0].startswith("arxiv:"):
            raise ValueError("invalid preprint locator")
        keys.add(route[0])
        keys.add(re.sub(r"v[0-9]+$", "", route[0]))
    return keys
