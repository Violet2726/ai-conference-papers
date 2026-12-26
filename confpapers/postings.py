"""Retrieve positional matches and combine integer scores within one catalog session."""

from __future__ import annotations

from array import array
from bisect import bisect_left
from collections import OrderedDict
from collections.abc import Iterable, Iterator

from .codec import AUTHOR_STRIDE
from .errors import IntegrityError, InvalidQuery
from .query import (
    WEIGHTS,
    Atom,
    Expression,
)
from .snapshot import Store
from .verify import positions

_POSITION_BYTES = 16 * 1024**2
_SCORE_BYTES = 12 * 1024**2
SCORES = tuple(
    100 * sum(w for i, w in enumerate(WEIGHTS) if x & 2**i) + 5 * (x // 16) for x in range(32)
)


class Hits:
    """Iterate matching ordinals and probe any document score in constant time.

    Zero means no hit. At most 24 atoms can contribute up to 1115
    points each, so the sum fits in an unsigned 16-bit slot.
    """

    __slots__ = ("ids", "scores")

    def __init__(self, size: int):
        self.ids = array("I")
        self.scores = array("H", [0]) * size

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

    def variants(self, atom: Atom) -> Iterator[tuple[tuple[str, ...], bool]]:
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
            if atom.alias:
                yield atom.alias, False

    def phrase(self, terms: tuple[str, ...], field: int | None) -> Iterator[tuple[int, int]]:
        # Positions are sorted. Fold matching fields into the current
        # document until the ordinal changes, without a document map.
        aligned = self._starts(terms)
        previous = -1
        mask = 0
        width = len(terms)
        for start in aligned:
            local = start & 65535
            f = local >> 14
            if field is not None and field != f:
                continue
            if width > 1 and (
                (local & 16383) + width > 16384
                or f == 3
                and local % AUTHOR_STRIDE + width > AUTHOR_STRIDE
            ):
                continue
            n = start >> 16
            if n != previous:
                if mask:
                    yield previous, mask
                previous = n
                mask = 0
            mask |= (1 << f) | (16 if local == 0 else 0)
        if mask:
            yield previous, mask

    def _starts(self, terms: tuple[str, ...]) -> Iterable[int]:
        """Narrow the rarest term by shifted positions, keeping at most one set.

        When only a few candidates remain, binary search the packed
        positions directly instead of expanding a common term to a set.
        """
        if len(terms) == 1:
            return self.term(terms[0])
        seq = [self.term(t) for t in terms]
        anchor, *offsets = sorted(range(len(seq)), key=lambda i: len(seq[i]))
        narrowed = [p - anchor for p in seq[anchor]]
        for offset in offsets:
            if not narrowed:
                break
            other = seq[offset]
            if len(narrowed) * 10 < len(other):
                narrowed = [
                    start
                    for start in narrowed
                    if (at := bisect_left(other, start + offset)) < len(other)
                    and other[at] == start + offset
                ]
            else:
                allowed = set(other)
                narrowed = [start for start in narrowed if start + offset in allowed]
                del allowed
        return narrowed

    def atom(self, atom: Atom) -> Hits:
        if atom in self._scored:
            self._scored.move_to_end(atom)
            return self._scored[atom]
        scored = Hits(self.store.size)
        scores = scored.scores
        for variant, original in self.variants(atom):
            for n, mask in self.phrase(variant, atom.field):
                if scores[n] == 0:
                    scored.ids.append(n)
                value = SCORES[mask] + (10 if original else 0)
                if value > scores[n]:
                    scores[n] = value
        if scored.bytes <= _SCORE_BYTES:
            while self._scored and (
                self._scored_size + scored.bytes > _SCORE_BYTES or len(self._scored) >= 256
            ):
                self._scored_size -= self._scored.popitem(last=False)[1].bytes
            self._scored[atom] = scored
            self._scored_size += scored.bytes
        return scored

    def author(self, terms: tuple[str, ...]) -> set[int]:
        authors: set[int] | None = None
        for term in terms:
            matches = {p // AUTHOR_STRIDE for p in self.term(term) if p % 65536 >= 49152}
            authors = matches if authors is None else authors & matches
        return {k // (65536 // AUTHOR_STRIDE) for k in authors or ()}

    def whole_titles(self, expr: Expression, order: list[int], lengths: list[int]) -> set[int]:
        """Prioritize complete literal titles without fetching any display cards."""
        if len(expr.groups) != 1 or expr.excluded:
            return set()
        group = expr.groups[0]
        if any(a.prefix or a.field not in (None, 0) for a in group):
            return set()
        terms = [word for a in group for word in a.terms]
        if len(terms) < 2:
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
        if len(expr.groups) == 1 and len(expr.groups[0]) == 1:
            return self.atom(expr.groups[0][0])
        result = Hits(self.store.size)
        scores = result.scores
        for group in expr.groups:
            first, *rest = sorted((self.atom(atom) for atom in group), key=len)
            rows = [r.scores for r in rest]
            for n in first.ids:
                value = first.scores[n]
                for row in rows:
                    if not row[n]:
                        break
                    value += row[n]
                else:
                    if not scores[n]:
                        result.ids.append(n)
                    if value > scores[n]:
                        scores[n] = value
        return result
