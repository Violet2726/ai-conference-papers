"""Produce test-only input with the pinned SDK. Never copy fixtures into the app."""
import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import ROOT, compile_store

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("sdk", type=Path)
parser.add_argument("--extended", action="store_true", help="sample live records across every edition")
args = parser.parse_args()
sdk = args.sdk.resolve()
sys.path.insert(0, str(sdk))
from confpapers import Catalog, Query, CatalogError
from confpapers.snapshot import Store
from tools.compile import build_release, fixture

out = ROOT / ".builds"
out.mkdir(exist_ok=True)
with TemporaryDirectory() as tmp:
    path = Path(tmp) / "corpus"
    pin = build_release(path, *fixture(), "fixture-1", example=True)
    compile_store(Store(path, pin["snapshot"]), out / "Fixture.sqlite")
(out / "vectors.json").write_bytes((sdk / "contracts/vectors.json").read_bytes())

cases = [
    {}, {"q": "retrieval"}, {"q": "retrieval augmented generation"},
    {"q": '"retrieval augmented generation"', "editions": ["acl/2023"]},
    {"q": "retrieval augmented generation", "editions": ["acl/2023"]},
    {"q": "ScanNet++", "venues": ["ICCV"]}, {"author": "Bernhard Scholkopf"},
    {"author": "LeCun Yann"}, {"q": "DPO", "expand": True},
    {"q": "How can retrieval help question answering?", "explore": True, "venues": ["ACL"]},
    {"q": "video transformers for multimodal agents", "explore": True, "expand": True},
    {"q": "title:retrieval OR abstract:reasoning -survey", "years": [2025, 2026]},
    {"q": 'title:"graph neural networks"', "sort": "oldest"},
    {"q": 'title:"language model"', "sort": "title", "with_abstract": True},
    {"q": "https://aclanthology.org/2023.acl-short.133.pdf"},
    {"q": "https://openreview.net/forum?id=r90KYcuB7JS"},
    {"q": "ACL-2023-short.133"}, {"q": "10.1609/aaai.v37i1.25070"},
    {"q": "Back to the Future: Toward a Hybrid Architecture for Ad Hoc Teamwork"},
    {"q": "transform*"}, {"q": "contrastiv*"}, {"q": "A*"}, {"q": "C++ OR C#"},
    {"q": "alpha β"}, {"q": "domain adaptation", "sort": "year", "venues": ["ACM MM"]},
    {"q": "-diffusion", "editions": ["iclr/2023"]},
    {"q": "the"}, {"q": "the the"}, {"q": "the the the the the"},
    {"q": "title:vision abstract:learning -author:smith", "tracks": ["Main"]},
    {"q": "rlhf OR dpo", "expand": True}, {"q": "reinforcement learning", "presentations": ["Poster"]},
    {"q": "https://doi.org/10.1609%2Faaai.v37i1.25070"},
    {"q": "https://arxiv.org/pdf/2310.00001.pdf"},
    {"q": "https://unsafe.example/path/../record"},
    {"q": "https://openreview.net/forum?id=r90KYcuB7JS&x=1"},
    {"q": "https://doi.org/10.1609/aaai.v37i1.25070", "years": [2026]},
    {"q": "retrieval", "years": [2023], "venues": ["ACL"], "tracks": ["Short"]},
    {"q": "diffusion", "venues": ["ICLR", "NeurIPS"], "presentations": ["Poster"]},
    {"q": "model", "editions": ["acl/2023"], "topics": ["__unknown__"]},
    {"q": "rlhf", "expand": True, "years": [2024, 2025], "with_abstract": True},
]
checks = [(q, 50, q in cases[-4:] or not q) for q in cases]
store = Store(sdk / "confpapers/data", json.loads((ROOT / "Catalog.json").read_bytes())["snapshot"])
if args.extended:
    from sample import sampled_queries
    checks.extend((q, 18, i % 31 == 0) for i, q in enumerate(sampled_queries(store)))
results = []
with Catalog(store) as db:
    for query, limit, counts in checks:
        try:
            axes = ["venues", "years", "tracks", "topics", "presentations"] if counts else []
            page = db.search(Query(**query), limit=limit, fields=["id", "match"], facets=axes, max_bytes=1_000_000)
            row = dict(query=query, limit=limit, total=page.total, ids=[x.id for x in page.items],
                       matches=[x["match"] for x in page.items])
            if counts:
                row["counts"] = page.facets
            results.append(row)
        except CatalogError as err:
            results.append(dict(query=query, error=err.code))
(out / "real.json").write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
print(f"{len(results)} real catalog cases, {sum(len(r.get('ids', [])) for r in results)} results")
