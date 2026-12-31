"""SDK session reuse. Algorithm-level differential tests live with the core."""

from confpapers import Catalog, Query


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
