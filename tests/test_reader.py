"""Cross-check the wire reader against independent Python/gzip decoding."""

from collections import defaultdict
from random import Random

import pytest

from confpapers import Catalog, CatalogError, Query
from paperdata.codec import SHARDS, digest


def test_topic_alternative_requires_an_explicit_search_and_keeps_scope():
    query = Query(
        "long document summarization factual consistency",
        venues=["ACL"],
        years=[2023],
        sort="year",
        with_abstract=True,
    )
    alternative = query.topic_alternative()
    assert alternative is not None
    assert alternative.json() == {**query.json(), "explore": True}
    assert not query.explore and alternative.topic_alternative() is None
    with Catalog.open() as db:
        page = db.search(alternative)
        assert page.total and page.terms
        assert db.search(query).total < page.total


def test_topic_alternative_never_reinterprets_search_operators_or_identifiers():
    for text in (
        "",
        "graph",
        "Graph graph",
        "2023 2024",
        "the and",
        "title:graph model",
        '"graph models"',
        "graph OR network",
        "graph -models",
        "graph model*",
        "10.5555/example title",
        "acl-2023-short.44 paper",
        " ".join(f"topic{i}" for i in range(49)),
    ):
        assert Query(text).topic_alternative() is None, text
    assert Query("graph networks", author="name " * 25).topic_alternative() is None


def test_transport_covers_every_original_block_exactly_once():
    with Catalog.open() as db:
        for role in SHARDS:
            entries = db._reader.call("directory", role=role)
            expected = db._store.directory(role)
            assert len(entries) == len(expected)
            positions = defaultdict(int)
            for part, ref in zip(entries, expected, strict=True):
                pack = part.pop("pack")
                assert part == ref
                assert pack["offset"] == positions[pack["path"]]
                positions[pack["path"]] += part["bytes"]
                assert positions[pack["path"]] <= pack["bytes"] <= 1 << 20
            assert all(
                e["pack"]["bytes"] == positions[e["pack"]["path"]]
                for e in db._reader.call("directory", role=role)
            )


@pytest.mark.parametrize("fields", [["title"], ["title", "match"]])
def test_follow_up_reads_use_verified_identities_only_in_the_open_snapshot(monkeypatch, fields):
    with Catalog.open() as db:
        requests = []
        read = db._store.raw

        def observe(block):
            if block["role"] == "identifiers":
                requests.append(block["path"])
            return read(block)

        monkeypatch.setattr(db._store, "raw", observe)
        page = db.search(Query("retrieval augmented generation"), fields=fields, limit=10)
        ids = [item.id for item in page.items]
        assert len(ids) == 10
        requests.clear()
        # Mutable SDK return values cannot teach the shared reader other IDs.
        page.items[0]["id"] = "acl-2025-other"
        selection = [ids[4], ids[1], ids[4], ids[0]]
        batch = db.get_many(selection, fields=["title", "authors"])
        assert [item.record.id for item in batch.items] == selection
        assert not requests
        assert db.get(ids[0], fields=["title"]).id == ids[0]
        assert not requests
        # A second, independently indexed route and a miss must not
        # displace any known entry, even if it repeats across the gap.
        other = "acl-2023-short.133"
        routes = db._reader.call(
            "lookup",
            keys=[
                "id:" + ids[0],
                "doi:10.18653/v1/2023.acl-short.133",
                "id:acl-2023-no-such-paper",
                "id:" + ids[0],
                "id:" + other,
            ],
        )
        assert requests and routes[2] == []
        assert routes[0] == routes[3] and routes[1] == routes[4]
        records = db._reader.call("records", role="cards", ordinals=[routes[0][0], routes[1][0]])
        assert [row["id"] for row in records] == [ids[0], other]
        db.close()
        requests.clear()
        assert db.get(ids[0], fields=["title"]).id == ids[0]
        assert requests


@pytest.mark.parametrize("role", ["cards", "details"])
def test_only_requested_rows_cross_the_binding_in_order(role):
    with Catalog.open() as db:
        n = db.describe()["records"]
        ids = [n - 1, 0, 31, 32, 63, 0, n - 1, *Random(15).sample(range(n), 79)]
        rows = db._reader.call("records", role=role, ordinals=ids)
        assert rows == [db._store.record(i, role == "details") for i in ids]
        rows[0]["authors"].clear()
        assert db._reader.call("records", role=role, ordinals=[ids[0]]) == [rows[6]]
        for bad in ([n], [0] * 201, [-1]):
            with pytest.raises(CatalogError) as e:
                db._reader.call("records", role=role, ordinals=bad)
            assert e.value.code == "INVALID_ARGUMENT"
        assert db._reader.call("records", role=role, ordinals=[]) == []


def test_verified_directory_and_payload_must_agree(monkeypatch):
    with Catalog.open() as db:
        (block,) = db._reader.call("blocks", role="details", pages=[0])
        read = db._store.raw
        raw = read(block)
        assert digest(raw) == block["sha256"]
        broken = bytes([raw[0] ^ 1]) + raw[1:]
        monkeypatch.setattr(db._store, "raw", lambda _: broken)
        with pytest.raises(CatalogError) as e:
            db._reader.call("records", role="details", ordinals=[0])
        assert e.value.code == "INTEGRITY_FAILED"
        monkeypatch.setattr(db._store, "raw", read)
        assert db._reader.call("records", role="details", ordinals=[0]) == [db._store.record(0, True)]


def test_hits_are_bound_to_the_verified_record_and_unicode_offsets():
    with Catalog.open() as db:
        query = {"q": "abstract:learning"}
        ordinals = db._reader.call("rank", query=query, limit=30)["order"]
        assert len(ordinals) == 30
        ids = [*reversed(ordinals), ordinals[0], ordinals[-1]]
        options = dict(query=query, role="details", ordinals=ids, marks=True)
        with pytest.raises(CatalogError) as e:
            db._reader.call("hits", b'[{"abstract":"not the source"}]', **options)
        assert e.value.code == "INVALID_ARGUMENT"
        rows = db._reader.call("hits", **options)
        for row, ordinal in zip(rows, ids, strict=True):
            paper = db._store.record(ordinal, True)
            assert row["paper"] == paper
            assert row["hasAbstract"] and row["matches"]
            assert row["matches"][0] == row["abstractHits"][0]
            for hit in row["abstractHits"]:
                assert paper["abstract"][hit["start"] : hit["end"]] == hit["text"]
                assert hit["term"] == "learning"

        exact = db._reader.call(
            "hits", role="cards", query={"q": rows[0]["paper"]["id"]}, ordinals=ids[:2]
        )
        assert exact[0]["matches"] == [{"field": "identifier", "term": rows[0]["paper"]["id"]}]
        assert exact[1]["matches"] == []


def test_sparse_results_survive_neighbor_eviction_and_rehydration(monkeypatch):
    with Catalog.open() as db:
        # Hundreds of scattered blocks exceed the compressed and decoded
        # budgets. Their selected rows fit comfortably in the same space.
        ids = Random(92).sample(range(db.describe()["records"] // 32), 640)
        sample = [32 * i + (i % 32) for i in ids]
        read = db._store.raw

        def rows(keys):
            return [
                row
                for start in range(0, len(keys), 80)
                for row in db._reader.call("records", role="details", ordinals=keys[start : start + 80])
            ]

        original = rows(sample)
        assert original[0] == db._store.record(sample[0], True)
        monkeypatch.setattr(db._store, "raw", lambda _: pytest.fail("discarded an active result"))
        assert rows(sample[::-1]) == original[::-1]
        monkeypatch.setattr(db._store, "raw", read)
        neighbors = [n ^ 1 for n in sample[:40]]
        assert rows(neighbors) == [db._store.record(n, True) for n in neighbors]
        assert rows(sample) == original


@pytest.mark.parametrize(
    ("typed", "original", "paper"),
    [
        ("K²VAE", "$K^2$VAE", "icml-2025-71Mm8GDGYd"),
        ("A₂DEPT", "$A_2$DEPT", "icml-2026-IymM8s8Dme"),
        ("P2C2Net", "P$^2$C$^2$Net", "neurips-2024-motImXq3B1"),
        ("3DGS2-TR", "3DGS$^2$-TR", "icml-2026-Kaliw0BQL9"),
        # There is a separate title with "a 3E". Only the actual notation
        # may be used, and replay of that phrase must exclude the other one.
        ("A3E", "A$^3$E", "neurips-2025-OwU0mgfKUi"),
    ],
)
def test_interactive_names_replay_with_published_spelling(typed, original, paper):
    with Catalog.open() as db:
        direct = Query(typed)
        assert db.search(direct).total == 0
        interpreted = db.interpret(direct)
        assert interpreted == Query.for_title(original)
        page = db.search(interpreted, fields=["title", "match"])
        assert page.total == 1 and page.items[0].id == paper
        assert original in page.items[0].title
        assert all(
            hit["field"] == "title" and hit["text"] == page.items[0].title[hit["start"] : hit["end"]]
            for hit in page.items[0].match
        )
        assert db.search(direct).total == 0


def test_interactive_resolution_never_widens_a_saved_scope():
    with Catalog.open() as db:
        q = Query("K2VAE", editions=["icml/2025"], sort="oldest", with_abstract=True)
        assert db.interpret(q) == Query.for_title(
            "$K^2$VAE", editions=["icml/2025"], sort="oldest", with_abstract=True
        )
        for strict in [
            Query("K₂VAE"),
            Query("S2AM³D"),
            Query("K2VAE", editions=["icml/2024"]),
            Query("K2VAE", explore=True),
            Query("C++"),
            Query("L2DGS"),
        ]:
            assert db.interpret(strict) == strict
        title = db.get("acl-2023-short.133").title
        assert db.interpret(Query(title), pasted=True) == Query.for_title(title)
        with pytest.raises(CatalogError):
            db.interpret(q, pasted=1)


def test_article_suggestions_use_whole_titles_and_report_which_source_matched():
    # LI-RAGE, Lin et al. (ACL 2023 short.133, CC BY 4.0).
    # PDFKit splits out the initial letters in Late and Interaction.
    def run(text, x, y, width):
        return dict(text=text, x=x, y=y, width=width, size=14.3, bold=False)

    layout = [
        run("LI-RAGE:", 0.119, 0.089, 0.108),
        run("L", 0.234, 0.089, 0.016),
        run("ate", 0.25, 0.089, 0.03),
        run("I", 0.286, 0.089, 0.009),
        run("nteraction Retrieval Augmented Generation with Explicit", 0.295, 0.089, 0.585),
        run("Signals for Open-Domain Table Question Answering", 0.23, 0.108, 0.54),
    ]
    with Catalog.open() as db:
        key = "acl-2023-short.133"
        title = db.get(key).title
        other = db.get("acl-2023-long.551")
        items = db.suggest_papers(first_page=layout[::-1], metadata_title=title)
        assert [(p.id, p.matched_by) for p in items] == [(key, "printed_title")]
        assert db.suggest_papers(first_page=layout, editions=["acl/2023"]) == items
        assert db.suggest_papers(first_page=layout, editions=["acl/2024"]) == []
        assert db.suggest_papers(first_page=layout[:-1], metadata_title=title + " — Revision") == []
        assert db.suggest_papers(first_page=layout[:-1]) == []
        different = db.suggest_papers(first_page=layout, metadata_title=other.title)
        assert [(p.id, p.matched_by) for p in different] == [
            (key, "printed_title"),
            (other.id, "metadata_title"),
        ]
        # One accidentally fused word changes posting boundaries but not
        # the complete title. A changed word is not the same evidence.
        joined = title.replace("Table Question", "TableQuestion")
        (candidate,) = db.suggest_papers(metadata_title=joined)
        assert candidate.id == key and candidate.matched_by == "metadata_title"
        assert db.suggest_papers(metadata_title=title.replace("Table", "Video")) == []
        with pytest.raises(CatalogError):
            db.suggest_papers(first_page=[dict(layout[0], x=float("nan"))])
        with pytest.raises(CatalogError):
            db.suggest_papers(first_page=[dict(layout[0], unexpected=True)])
        with pytest.raises(CatalogError):
            db.suggest_papers(metadata_title="\ud800")
