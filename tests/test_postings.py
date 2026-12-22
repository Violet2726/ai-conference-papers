"""Independent comparisons of position intersections, score packing and bounded reuse."""

from array import array
from collections import defaultdict
from random import Random
from types import SimpleNamespace

from confpapers import Catalog, Query
from confpapers.codec import encode
from confpapers.postings import SCORES, Hits, PositionalIndex
from confpapers.query import Atom, Expression, parse_expression


def test_compact_scores_hold_the_maximum_query_weight(monkeypatch):
    index = PositionalIndex(SimpleNamespace(size=1))
    expr = parse_expression(Query(" ".join(f"word{i}" for i in range(24))))
    assert len(expr.groups[0]) == 24
    monkeypatch.setattr(index, "phrase", lambda terms, field: iter([(0, 31)]))
    result = index.lexical(expr)
    assert result is not None and list(result.ids) == [0]
    assert result.scores[0] == (max(SCORES) + 10) * 24
    assert result.scores.itemsize == 2


def test_phrase_masks_match_a_field_and_author_scanner(monkeypatch):
    rng = Random(7919)
    index = PositionalIndex(SimpleNamespace(size=75))
    positions = defaultdict(lambda: array("Q"))
    fields = []
    for n in range(75):
        for field, offset in ((0, 0), (1, 0), (2, 0), (3, 0), (3, 32)):
            words = tuple(rng.choices(("a", "b", "c", "d"), weights=(60, 22, 17, 1), k=32))
            fields.append((n, field, words))
            for pos, term in enumerate(words):
                positions[term].append(n * 65536 + field * 16384 + offset + pos)
    monkeypatch.setattr(index, "term", lambda term: positions[term])
    for _ in range(100):
        terms = tuple(rng.choices(("a", "b", "c", "d", "absent"), k=rng.randint(1, 6)))
        requested = rng.choice([None, 0, 1, 2, 3])
        expected = defaultdict(int)
        for number, field, words in fields:
            if requested is not None and field != requested:
                continue
            for start in range(len(words) - len(terms) + 1):
                if words[start : start + len(terms)] == terms:
                    expected[number] |= 1 << field
                    if field == start == 0:
                        expected[number] |= 16
        assert list(index.phrase(terms, requested)) == sorted(expected.items())


def test_adjacent_slots_from_distinct_records_or_fields_do_not_match(monkeypatch):
    index = PositionalIndex(SimpleNamespace(size=3))
    positions = {
        "a": array("Q", [16383, 32767, 49151, 49183, 65535]),
        "b": array("Q", [16384, 32768, 49152, 49184, 65536]),
    }
    monkeypatch.setattr(index, "term", lambda term: positions[term])
    assert not list(index.phrase(("a", "b"), None))


def test_evict_or_skip_oversized_entries_without_changing_the_query(monkeypatch):
    import confpapers.postings as module

    with Catalog.open() as db:
        calls = [
            Query("retrieval augmented generation"),
            Query("C#"),
            Query("RAG", expand=True),
            Query("graph neural network"),
            Query("learning", author="Kaiming He"),
        ]

        def run():
            return [
                encode(db.search(q, fields=["title", "match"], facets=["venues"]).as_dict())
                for q in calls
            ]

        expected = run()
        db.close()
        monkeypatch.setattr(module, "_SCORE_BYTES", 200_000)
        monkeypatch.setattr(module, "_POSITION_BYTES", 8192)
        assert run() == expected
        cache = db._engine.index
        assert cache._scored_size <= 200_000
        assert cache._term_bytes <= 8192
        assert run() == expected


def test_duplicate_paths_take_best_score_once(monkeypatch):
    index = PositionalIndex(SimpleNamespace(size=4))
    single = Atom(("x",), None)
    pair = Atom(("y",), None)

    def score(atom):
        value = Hits(4)
        for n in (1, 3) if atom == single else (0, 1):
            value.ids.append(n)
            value.scores[n] = 70 if atom == single else 25
        return value

    monkeypatch.setattr(index, "atom", score)
    result = index.lexical(Expression([[single], [single, pair], [pair]], [], ()))
    assert sorted(result.ids) == [0, 1, 3]
    assert list(result.scores) == [25, 95, 0, 70]
