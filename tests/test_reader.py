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
