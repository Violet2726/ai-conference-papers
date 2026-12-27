"""Independent comparisons of position intersections, score packing and bounded reuse."""

from array import array
from collections import defaultdict
from random import Random
from types import SimpleNamespace

from confpapers import Catalog, Query
from confpapers.codec import encode
from confpapers.postings import Hits, PositionalIndex
from confpapers.query import Atom, Expression, parse_expression


def test_individual_and_combined_scores_do_not_overflow(monkeypatch):
    index = PositionalIndex(SimpleNamespace(size=2))
    expr = parse_expression(Query(" ".join(f"word{i}" for i in range(48)), explore=True))

    def hit(atom):
        match = Hits(2)
        match.scores[0] = 45000
        match.scores[1] = 1
        match.idf = 15000
        match.ids.extend([0, 1])
        return match

    monkeypatch.setattr(index, "atom", hit)
    result = index.lexical(expr)
    assert result is not None and list(result.ids) == [0, 1]
    assert result.scores[0] == (45000 + 15000) * 48 + 47 * 11250 + 22500
    assert result.scores.itemsize == 4
    assert Hits(1).scores.itemsize == 2


def test_evidence_support_is_discounted_once_without_adding_any_candidates(monkeypatch):
    index = PositionalIndex(SimpleNamespace(size=5))
    lex = {"inflections": {}, "related": {"retrieve": ["retrieval", "retrieving"]}}

    def part(idf, *scores):
        h = Hits(5)
        h.idf = idf
        for i, score in enumerate(scores):
            if score:
                h.scores[i] = score
                h.ids.append(i)
        return h

    table = {
        ("retrieve",): part(1000, 0, 0, 720, 0, 1000),
        ("evidence",): part(1000, 0, 900, 0, 900, 0),
        ("retrieval",): part(2000, 2500, 2000, 2000, 0, 0),
        ("retrieving",): part(4000, 0, 5000, 0, 0, 0),
    }
    monkeypatch.setattr(index, "atom", lambda a: table.get(a.terms, part(0)))
    expr = parse_expression(Query("retrieve evidence", explore=True), lexicon=lex)
    assert list(index.lexical(expr).scores) == [0, 1713, 720, 900, 1000]
    assert list(index.lexical(expr).scores) == [0, 1713, 720, 900, 1000]
    assert not parse_expression(Query("retrieve", explore=True), lexicon=lex).support
    assert not parse_expression(Query('"retrieve evidence"'), lexicon=lex).support
    assert list(table["retrieve",].scores) == [0, 0, 720, 0, 1000]


def test_phrase_counts_match_a_field_and_author_scanner(monkeypatch):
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
        requested = rng.choice([1, 2, 3, 4, 7, 8, 15])
        expected = defaultdict(lambda: [0, 0, 0])
        for number, field, words in fields:
            if not requested & (1 << field):
                continue
            for start in range(len(words) - len(terms) + 1):
                if words[start : start + len(terms)] == terms:
                    if field < 2:
                        expected[number][field] += 1
                    else:
                        expected[number][2] |= 1 << field
        assert list(index.phrase(terms, requested)) == sorted(
            (n, *value) for n, value in expected.items()
        )


def test_adjacent_slots_from_distinct_records_or_fields_do_not_match(monkeypatch):
    index = PositionalIndex(SimpleNamespace(size=3))
    positions = {
        "a": array("Q", [16383, 32767, 49151, 49183, 65535]),
        "b": array("Q", [16384, 32768, 49152, 49184, 65536]),
    }
    monkeypatch.setattr(index, "term", lambda term: positions[term])
    assert not list(index.phrase(("a", "b"), 15))


def test_refinements_reuse_candidates_and_restore_filtered_out_records():
    with Catalog.open() as db, Catalog.open() as fresh:
        for query in [
            Query("graph neural networks", years=[2025]),
            Query("graph neural networks", venues=["ICML"], sort="year"),
            Query("graph neural networks"),
            Query("graph neural networks", explore=True),
            Query("graph neural networks", explore=True, years=[2024]),
            Query("graph neural networks", author="Jure Leskovec"),
        ]:
            result = db.search(query, fields=["id", "match"], facets=["years"])
            assert (
                result.as_dict()
                == fresh.search(query, fields=["id", "match"], facets=["years"]).as_dict()
            )
            fresh.close()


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
    single = Atom(("x",), 1)
    pair = Atom(("y",), 2)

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
