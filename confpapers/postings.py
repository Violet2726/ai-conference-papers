"""Retrieve positional matches and combine integer scores within one catalog session."""

from __future__ import annotations

import math
from array import array
from bisect import bisect_left
from collections import OrderedDict, deque
from collections.abc import Iterable, Iterator
from dataclasses import replace
from functools import cached_property
from itertools import islice

from .codec import AUTHOR_STRIDE
from .errors import IntegrityError, InvalidQuery
from .query import (
    Atom,
    Expression,
)
from .snapshot import Store
from .verify import positions

_POSITION_BYTES = 16 * 1024**2
_SCORE_BYTES = 12 * 1024**2


class Hits:
    """A zero score means no hit. A single spelling family fits in 16 bits.

    For at most two million records the largest IDF is below 15. BM25
    saturates below 3, so thousandths fit. Use 32 bits for the sum.
    """

    __slots__ = ("ids", "scores", "idf", "unmatched")

    def __init__(self, size: int, *, combined: bool = False):
        self.ids = array("I")
        self.scores = array("I" if combined else "H", [0]) * size
        self.idf = 0
        self.unmatched: tuple[str, ...] = ()

    def __len__(self) -> int:
        return len(self.ids)

    @property
    def bytes(self) -> int:
        return self.ids.itemsize * len(self.ids) + self.scores.itemsize * len(self.scores)


class PositionalIndex:
    """Separate budgets for decoded positions and document scores, released on close."""

    def __init__(self, store: Store):
        self.store = store
        self._terms: OrderedDict[str, array] = OrderedDict()
        self._term_bytes = 0
        self._scored: OrderedDict[Atom, Hits] = OrderedDict()
        self._scored_size = 0
        # Retain the two most recent combinations, including candidates
        # outside the current scope. Switching modes then refining a filter
        # need not rediscover a result that was just on screen.
        self._recent: deque[tuple[Expression, Hits]] = deque(maxlen=2)

    @cached_property
    def lexicon(self) -> dict:
        return self.store.read(self.store.files["lexicon"])

    @cached_property
    def facets(self) -> dict:
        return self.store.read(self.store.files["facets"], cache=False)

    @cached_property
    def norms(self) -> tuple[list[float], list[float]]:
        """Length normalization by field. The table is indexed by length, not ordinal."""

        def factors(name: str, weight: float, b: float) -> list[float]:
            lengths = self.facets["columns"][name]
            if len(lengths) != self.store.size or any(
                type(n) is not int or not 0 <= n <= 16384 for n in lengths
            ):
                raise IntegrityError(name)
            mean = sum(lengths) / self.store.size or 1
            return [weight / (1 - b + b * length / mean) for length in range(max(lengths) + 1)]

        return factors("title_words", 4, 0.3), factors("abstract_words", 1, 0.7)

    def blocks(self, word: str, prefix: bool = False) -> Iterator[dict]:
        for entry in self.store.directory("postings"):
            if entry["last"] < word:
                continue
            if entry["first"] > word and not (prefix and entry["first"].startswith(word)):
                break
            yield self.store.read(entry)

    def term(self, word: str) -> array:
        if word in self._terms:
            self._terms.move_to_end(word)
            return self._terms[word]
        postings = array("Q")
        for block in self.blocks(word):
            if word in block:
                for p in positions(block[word], self.store.size):
                    if postings and p <= postings[-1]:
                        raise IntegrityError("postings")
                    postings.append(p)
        amount = postings.itemsize * len(postings)
        if amount <= _POSITION_BYTES:
            while self._terms and (
                self._term_bytes + amount > _POSITION_BYTES or len(self._terms) >= 512
            ):
                removed = self._terms.popitem(last=False)[1]
                self._term_bytes -= removed.itemsize * len(removed)
            self._terms[word] = postings
            self._term_bytes += amount
        return postings

    def variants(
        self, atom: Atom, support: tuple[Atom, ...] = ()
    ) -> Iterator[tuple[tuple[str, ...], bool]]:
        if atom.prefix:
            prefix = atom.terms[0]
            seen = set()
            for block in self.blocks(prefix, True):
                for k in block:
                    if k.startswith(prefix) and k not in seen:
                        seen.add(k)
                        if len(seen) > 32:
                            raise InvalidQuery("too_many_prefix_terms", limit=32)
                        yield (k,), True
        else:
            yield atom.terms, True
            if atom.inflection:
                yield (atom.inflection,), False
            if atom.alias:
                yield atom.alias, False
            for source in support:
                for terms, _ in self.variants(source):
                    yield terms, False

    def phrase(self, terms: tuple[str, ...], fields: int) -> Iterator[tuple[int, int, int, int]]:
        """Group sorted starts into title TF, abstract TF and metadata flags."""
        previous = -1
        title = abstract = flags = 0
        width = len(terms)
        for start in self._starts(terms):
            local = start & 65535
            f = local >> 14
            if not (fields & (1 << f)):
                continue
            if width > 1 and (
                (local & 16383) + width > 16384
                or f == 3
                and local % AUTHOR_STRIDE + width > AUTHOR_STRIDE
            ):
                continue
            n = start >> 16
            if n != previous:
                if previous >= 0:
                    yield previous, title, abstract, flags
                previous = n
                title = abstract = flags = 0
            if f == 0:
                title += 1
            elif f == 1:
                abstract += 1
            else:
                flags |= 1 << f
        if previous >= 0:
            yield previous, title, abstract, flags

    def _starts(self, terms: tuple[str, ...]) -> Iterable[int]:
        """Intersect shifted positions without materializing sets of common words."""
        if len(terms) == 1:
            return self.term(terms[0])
        seq = [self.term(t) for t in terms]
        anchor, *offsets = sorted(range(len(seq)), key=lambda i: len(seq[i]))
        matches = seq[anchor]
        for offset in offsets:
            if not matches:
                break
            other = seq[offset]
            shift = offset - anchor
            aligned = array("Q")
            if len(matches) * 10 < len(other):
                for p in matches:
                    at = bisect_left(other, p + shift)
                    if at < len(other) and other[at] == p + shift:
                        aligned.append(p)
            else:
                # Linear merge for lists of comparable density. Keep only
                # the surviving anchors, packed in native unsigned integers.
                values = iter(other)
                current = next(values, -1)
                for p in matches:
                    target = p + shift
                    while current >= 0 and current < target:
                        current = next(values, -1)
                    if current < 0:
                        break
                    if current == target:
                        aligned.append(p)
            matches = aligned
        return (p - anchor for p in matches)

    def _idf(self, count: int) -> int:
        return max(1, int(1000 * math.log((self.store.size + 1) / (count + 0.5)) + 0.5))

    def atom(self, atom: Atom) -> Hits:
        if atom in self._scored:
            self._scored.move_to_end(atom)
            return self._scored[atom]
        if atom.alias:
            # A paper that explicitly names both the acronym and its long
            # form provides two signals, but covers only one query clause.
            scored = Hits(self.store.size, combined=True)
            for form in (replace(atom, alias=()), Atom(atom.alias, atom.fields)):
                part = self.atom(form)
                for n in part.ids:
                    if not scored.scores[n]:
                        scored.ids.append(n)
                    scored.scores[n] += part.scores[n]
            if scored.ids:
                scored.idf = self._idf(len(scored))
        else:
            scored = self._score(atom)
        if scored.bytes <= _SCORE_BYTES:
            while self._scored and (
                self._scored_size + scored.bytes > _SCORE_BYTES or len(self._scored) >= 256
            ):
                # Reclaim the cheapest to rebuild among older scores. Sparse
                # phrases use a full score vector, just like common terms.
                older = islice(self._scored, max(1, len(self._scored) // 2))
                victim = min(older, key=lambda key: len(self._scored[key]))
                self._scored_size -= self._scored.pop(victim).bytes
            self._scored[atom] = scored
            self._scored_size += scored.bytes
        return scored

    def _score(self, atom: Atom) -> Hits:
        scored = Hits(self.store.size)
        scores = scored.scores
        title_norm, abstract_norm = self.norms
        title_length = self.facets["columns"]["title_words"]
        abstract_length = self.facets["columns"]["abstract_words"]
        for variant, original in self.variants(atom):
            scale = 3000 if original else 2550
            for n, title, abstract, flags in self.phrase(variant, atom.fields):
                if scores[n] == 0:
                    scored.ids.append(n)
                # Combine fields before saturation. An author list or topic
                # label contributes at most once, regardless of repetitions.
                frequency = (
                    title * title_norm[title_length[n]]
                    + abstract * abstract_norm[abstract_length[n]]
                    + flags.bit_count()
                )
                value = max(1, int(scale * frequency / (frequency + 2) + 0.5))
                if value > scores[n]:
                    scores[n] = value
        if scored.ids:
            # All variants share one document frequency. A rare prefix
            # completion cannot outrank a useful literal just by being rare.
            scored.idf = self._idf(len(scored))
            for n in scored.ids:
                scores[n] = max(1, (scores[n] * scored.idf + 500) // 1000)
        return scored

    def spellings(self, word: str) -> tuple[str, ...]:
        return (word, *self.lexicon["author_spellings"].get(word, ()))

    def author(self, terms: tuple[str, ...]) -> Hits:
        """Intersect by person, then keep each paper's best spelling match.

        The two preference bits describe spelling and the start of the
        byline. Neither depends on the order in which the name was entered.
        """
        people: dict[int, int] | None = None
        for term in terms:
            matches: dict[int, int] = {}
            for spelling in self.spellings(term):
                literal = 2 if spelling == term else 0
                for p in self.term(spelling):
                    if (p & 65535) < 49152:
                        continue
                    person = p // AUTHOR_STRIDE
                    quality = literal | int(p % AUTHOR_STRIDE < len(terms))
                    if people is None or person in people:
                        matches[person] = max(matches.get(person, -1), quality)
            if people is not None:
                for person in matches:
                    matches[person] &= people[person]
            people = matches
            if not matches:
                break
        result = Hits(self.store.size)
        for person, quality in (people or {}).items():
            n = person // (65536 // AUTHOR_STRIDE)
            if not result.scores[n]:
                result.ids.append(n)
            result.scores[n] = max(result.scores[n], 1 + quality)
        return result

    def whole_titles(self, expr: Expression, order: list[int], lengths: list[int]) -> set[int]:
        """Prioritize complete literal titles without fetching any display cards."""
        if expr.exploration or len(expr.groups) != 1 or expr.excluded:
            return set()
        group = expr.groups[0]
        if any(a.prefix or not a.fields & 1 for a in group):
            return set()
        terms = [word for a in group for word in a.terms]
        if not terms:
            return set()
        candidates = [n for n in order if lengths[n] == len(terms)]
        if not candidates:
            return set()
        # Reuse the exact positions read for the query. Each term has a
        # unique position in the desired title, including repeated terms.
        for offset, word in enumerate(terms):
            positions = self.term(word)
            candidates = [
                n
                for n in candidates
                if (at := bisect_left(positions, n * 65536 + offset)) < len(positions)
                and positions[at] == n * 65536 + offset
            ]
            if not candidates:
                break
        return set(candidates)

    def lexical(self, expr: Expression) -> Hits | None:
        if not expr.groups[0]:
            return None
        if not expr.exploration and len(expr.groups) == 1 and len(expr.groups[0]) == 1:
            return self.atom(expr.groups[0][0])
        for previous, hits in self._recent:
            if expr == previous:
                return hits
        result = Hits(self.store.size, combined=True)
        scores = result.scores
        for group in expr.groups:
            parts = {a: self.atom(a) for a in dict.fromkeys(group)}
            # An OR group contributes as a unit. Never combine scores
            # or adjacent pairs from separate branches.
            branch = result if len(expr.groups) == 1 else Hits(self.store.size, combined=True)
            if expr.exploration:
                branch.unmatched = tuple(a.terms[0] for a, h in parts.items() if not h.ids)
                self._explore(branch, parts.values())
            else:
                self._require_all(branch, parts.values())
            # Support and phrase evidence can rank hits but never admit
            # new ones. A sole match outside an OR needs no tie-breaking.
            if not branch.ids or (branch is result and len(branch) == 1):
                continue
            for atom, relatives in expr.support.items():
                self._support(branch, parts[atom], relatives)
            for phrase, quarters in expr.phrases(group):
                evidence = self.atom(phrase)
                for n in evidence.ids:
                    if branch.scores[n]:
                        branch.scores[n] += (quarters * evidence.scores[n] + 2) // 4
            if branch is not result:
                for n in branch.ids:
                    if not scores[n]:
                        result.ids.append(n)
                    if branch.scores[n] > scores[n]:
                        scores[n] = branch.scores[n]
        if result.bytes <= _SCORE_BYTES // 2:
            self._recent.append((expr, result))
        return result

    def _support(self, branch: Hits, direct: Hits, relatives: tuple[Atom, ...]) -> None:
        """Use the best attested form per clause, only for papers already admitted.

        Transfer 65% of its normalized term frequency at the original
        clause's IDF. Unusual spellings must not earn a rarity bonus.
        """
        if not direct.idf:
            return
        scores = branch.scores
        best = direct.scores[:]
        factor = 13 * direct.idf
        for relative in relatives:
            alt = self.atom(relative)
            if not alt.ids:
                continue
            div = 20 * alt.idf
            half = div // 2
            raw = alt.scores
            candidates = alt.ids if len(alt) < len(branch) else branch.ids
            for n in candidates:
                if scores[n] and raw[n]:
                    value = (raw[n] * factor + half) // div
                    if value > best[n]:
                        scores[n] += value - best[n]
                        best[n] = value

    @staticmethod
    def _require_all(branch: Hits, parts: Iterable[Hits]) -> None:
        first, *rest = sorted(parts, key=len)
        rows = [r.scores for r in rest]
        for n in first.ids:
            value = first.scores[n]
            for row in rows:
                if not row[n]:
                    break
                value += row[n]
            else:
                branch.ids.append(n)
                branch.scores[n] = value

    @staticmethod
    def _explore(branch: Hits, parts: Iterable[Hits]) -> None:
        """Cover at least a fifth of the available information in the query."""
        scores = branch.scores
        mass = array("I", [0]) * len(scores)
        total = 0
        for part in parts:
            total += part.idf
            for n in part.ids:
                mass[n] += part.idf
                scores[n] += part.scores[n]
        if not total:
            return
        for n, weight in enumerate(mass):
            if weight * 5 >= total:
                if weight == total:
                    scores[n] += total
                branch.ids.append(n)
            else:
                scores[n] = 0
