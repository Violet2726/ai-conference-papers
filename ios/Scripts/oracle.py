"""Produce iPhone test input from this checkout and its pinned publication. Never copy fixtures into the app."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from confpapers import Catalog, CatalogError, Query
from paperdata.snapshot import BUNDLED, PIN, Store
from tools.handoff import build_example, cases

from .sample import sampled_queries

ROOT = Path(__file__).resolve().parents[1]

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--extended", action="store_true", help="sample live records across every edition")
args = parser.parse_args()
out = ROOT / ".builds"
out.mkdir(exist_ok=True)
with TemporaryDirectory(dir=out) as tmp:
    path = Path(tmp) / "corpus"
    build_example(path)
    final = out / "Fixture"
    if final.exists():
        final.rename(Path(tmp) / "previous")
    path.rename(final)

# Repeat all shared adapter cases at the native page size. Independent
# grammar vectors and edition-stratified live queries exercise both extremes.
checks = [(q, 50, not q.get("q") or "editions" in q or "tracks" in q) for q in cases("full")]
store = Store(BUNDLED, PIN["snapshot"])
coverage = {}
for row in store.records():
    observed = coverage.setdefault(row["evidence"]["source"], {"papers": 0, "abstracts": 0})
    observed["papers"] += 1
    observed["abstracts"] += bool(row.get("abstract"))
(out / "coverage.json").write_text(json.dumps(coverage), encoding="utf-8")
if args.extended:
    checks.extend((q, 18, i % 31 == 0) for i, q in enumerate(sampled_queries(store)))
results = []
with Catalog(store) as db:
    # A genuine public review in selection order, deliberately different from relevance order.
    review_query = Query(q="retrieval", editions=["acl/2023"], with_abstract=True)
    sample = db.search(review_query, limit=23, fields=["id"])
    subset = [sample.items[i].id for i in (17, 2, 22, 4)]
    with TemporaryDirectory(dir=out) as tmp:
        source = Path(tmp) / "sdk.review.json"
        db.export(review_query, source, "review", selected_ids=subset, reason="独立复核")
        source.replace(out / source.name)
    (out / "sdk-link.json").write_text(json.dumps({
        "ids": subset, "total": sample.total,
        "link": db.review_link(review_query, paper=subset[0], base="https://ai-conference-papers-web.vercel.app"),
    }))
    for query, limit, counts in checks:
        try:
            axes = ["venues", "years", "tracks", "topics", "presentations"] if counts else []
            page = db.search(Query(**query), limit=limit, fields=["id", "match"], facets=axes, max_bytes=1_000_000)
            row = dict(query=query, limit=limit, total=page.total, ids=[x.id for x in page.items],
                       matches=[x["match"] for x in page.items], terms=page.terms,
                       unmatched=page.unmatched, expansions=page.expansions)
            if counts:
                row["counts"] = page.facets
            results.append(row)
        except CatalogError as err:
            results.append(dict(query=query, error=err.code))
(out / "real.json").write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
print(f"{len(results)} real catalog cases, {sum(len(r.get('ids', [])) for r in results)} results")
