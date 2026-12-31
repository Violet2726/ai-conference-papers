"""Produce test-only input with the pinned SDK. Never copy fixtures into the app."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import ROOT, compile_store

sdk = Path(sys.argv[1]).resolve()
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
results = []
with Catalog.open() as db:
    for query in cases:
        try:
            counts = query in cases[-4:] or not query
            axes = ["venues", "years", "tracks", "topics", "presentations"] if counts else []
            page = db.search(Query(**query), limit=50, fields=["id", "match"], facets=axes, max_bytes=1_000_000)
            row = dict(query=query, total=page.total, ids=[x.id for x in page.items],
                       matches=[x["match"] for x in page.items])
            if counts:
                row["counts"] = page.facets
            results.append(row)
        except CatalogError as err:
            results.append(dict(query=query, error=err.code))
(out / "real.json").write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
