"""Compare the bounded byte counter to serialized pages at every boundary."""

from collections.abc import Iterator

import pytest

from confpapers import Catalog, CatalogError, Query
from confpapers.codec import CONTRACT, encode
from confpapers.pagination import Record, _cursor, fit_page


def test_complete_page_fits_when_nonfinal_cursor_is_larger():
    with Catalog.open() as db:
        q = Query('"retrieval augmented generation"', editions=["acl/2023"])
        assert db.search(q).total == 2
        whole = db.search(q, limit=2, fields=["id"])
        prefix = db.search(q, limit=1, fields=["id"])
        size = len(encode(whole.as_dict()))
        assert size < len(encode(prefix.as_dict()))
        returned = db.search(q, limit=2, max_bytes=size, fields=["id"])
        assert [r.id for r in returned.items] == ["acl-2023-short.133", "acl-2023-long.467"]
        assert returned.next_cursor is None
        with pytest.raises(CatalogError) as e:
            db.search(q, limit=2, max_bytes=size - 1, fields=["id"])
        assert e.value.details["minimum"] == size


@pytest.mark.parametrize("partial_at", [None, 1, 4, 10, 12])
@pytest.mark.parametrize("limit", [1, 9, 12])
def test_all_utf8_boundaries_match_the_actual_longest_response(partial_at, limit):
    records = [
        Record(
            id=f"paper-{i}",
            status="bad" if i == partial_at else "ok",
            title='漢字, []\n"\\' * (i % 4),
            evidence={"text": "café 🧪"},
        )
        for i in range(1, 13)
    ]
    total = len(records) + 7
    meta = dict(ok=True, total=total, snapshot="a" * 64, contract=CONTRACT, warnings=["β"])
    binding = "z" * 64

    def key(i: int):
        return (i, i % 2, "α" * min(i % 7, 5))

    envelopes = []
    for n in range(1, limit + 1):
        cursor = _cursor(binding, n + 7, key(n + 6)) if n + 7 < total else None
        data = dict(**meta, returned=n, items=records[:n], next_cursor=cursor)
        if partial_at is not None and n >= partial_at:
            data.update(ok=False, error=CatalogError("PARTIAL_LOOKUP").as_dict())
        envelopes.append(encode(data))
    sizes = {len(b) for b in envelopes}
    for budget in sorted(sizes | {i - 1 for i in sizes}):
        eligible = [b for b in envelopes if len(b) <= budget]
        try:
            result = fit_page(
                meta,
                iter(records),
                budget=budget,
                limit=limit,
                start=7,
                key=key,
                binding=binding,
                batch=True,
            )
        except CatalogError as err:
            assert not eligible
            assert err.code == "OUTPUT_TOO_SMALL" and err.details["minimum"] == min(sizes)
        else:
            assert encode(result.as_dict()) == eligible[-1]


def test_later_record_is_not_read_after_budget_rules_it_out():
    def rows() -> Iterator[Record]:
        yield Record(id="x")
        yield Record(id="y", abstract="的" * 10000)
        raise AssertionError("Unexpected read")

    result = fit_page(
        dict(ok=True, total=3),
        rows(),
        budget=400,
        limit=3,
        start=0,
        key=lambda i: (i,),
        binding="f" * 64,
    )
    assert result.returned == 1
