"""Cross-check the wire reader against independent Python/gzip decoding."""

from collections import defaultdict
from random import Random

import pytest

from confpapers import Catalog, CatalogError
from confpapers.codec import SHARDS, digest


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
