"""Produce data-only comparison vectors for independent readers, with no test bridge in the app."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from confpapers import Catalog, CatalogError, Query
from confpapers.codec import encode
from confpapers.export import cite_key


def cases(name: str):
    common = [
        dict(q="retrieval augmented generation"),
        dict(q='"retrieval augmented generation"'),
        dict(q="C++"),
        dict(q="C#"),
        dict(q="RAG"),
        dict(q="RAG", expand=True),
        dict(q="title:RAG OR title:retrieval -survey"),
        dict(q="agent", author="Wei Li"),
        dict(q="", author="Li Wei"),
        dict(q='author:"Wei Li"'),
        dict(q="title:retrieval", sort="title"),
        dict(q="retrieval", sort="oldest"),
        dict(q="retrieval", sort="year"),
        dict(q="unmatchedtermzephyr"),
        dict(q=""),
        dict(q="retriev*"),
        dict(q="title:retrieval", presentations=["__unknown__"]),
        dict(q="iclr-2025-missing"),
        dict(q="x*"),
        dict(q='"oops'),
        dict(q="invalid:field"),
        dict(q="RAG", editions=["iccv/2024"]),
        dict(q="(one OR two)"),
        dict(q="foo*bar"),
    ]
    if name != "example":
        common.extend(
            [
                dict(q="acl-2023-short.133"),
                dict(q="https://aclanthology.org/2023.acl-short.133/"),
                dict(q="https://doi.org/10.18653/v1/2023.acl-short.133"),
                dict(q="retrieval", editions=["acl/2023"], tracks=["Long"]),
                dict(q="language", years=[2023], tracks=["Long", "Short"]),
                dict(q='title:retrieval OR "question answering" -dialogue'),
                dict(q="agent", sort="title"),
                dict(q="abstract:retrieval"),
                dict(q="retrieval", author="Wei Li"),
                dict(q="RAG", editions=["acl/2023"], expand=True),
            ]
        )
    else:
        common.extend(
            [
                dict(q="iclr-2025-a"),
                dict(q="author:Li"),
                dict(q="β-VAE"),
                dict(q='"Ming Wei"'),
                dict(q="RAG -survey"),
            ]
        )
    if name == "full":
        common.extend(
            [
                dict(q='"high dimensional spheres"', editions=["iclr/2023"]),
                dict(q="iclr-2023-r90KYcuB7JS"),
                dict(q="ICLR-2023-r90KYcuB7JS"),
                dict(q="https://openreview.net/forum?id=r90KYcuB7JS"),
                dict(q="r90KYcuB7JS"),
                dict(q="iclr-2023-r90kycub7js"),
                dict(q="iclr-2023-r90KYcuB7JS", venues=["acl"]),
                dict(q="diffusion"),
                dict(q="diffusion", venues=["icml", "iclr"], years=[2024, 2026]),
                dict(q='title:agent safety OR "model evaluation" -survey'),
                dict(q="graph neural network", years=[2024], venues=["icml"], presentations=["Poster"]),
                dict(q="large language models"),
                dict(q="language", years=[2026], venues=["icml"], sort="title"),
                dict(q="β-VAE"),
                dict(q="\\alpha"),
                dict(q="café"),
                dict(q="Cafe\u0301"),
                dict(q="α"),
                dict(q="RＡＧ"),
                dict(q="diffus*"),
                dict(q="the*"),
                dict(q="agent", venues=["acl", "icml"], years=[2023, 2024], tracks=["Long", "Main"]),
                dict(q="-survey", editions=["acl/2023"]),
                dict(q="title:transformers", expand=True),
                dict(q="Vision", topics=["__unknown__"]),
                dict(q="RAG", years=[2026], sort="oldest"),
            ]
        )
    return common


def generate(name: str, folder: Path) -> dict:
    pin = json.loads((folder / (name + ".json")).read_bytes())["snapshot"]
    results = []
    with Catalog.open(pin, folder / name) as db:
        for spec in cases(name):
            try:
                query = Query(**spec)
                page = db.search(
                    query,
                    limit=20,
                    fields=["title", "match"],
                    facets=["years", "venues", "tracks", "topics", "presentations"],
                    max_bytes=8388608,
                )
                ids = [r.id for r in page.items]
                item = dict(
                    input=spec,
                    query=page.query,
                    total=page.total,
                    scope=page.scope,
                    warnings=page.warnings,
                    facets=page.facets,
                    ids=ids,
                    matches=[r.match for r in page.items[:3]],
                    cite_keys=[cite_key(i) for i in ids[:3]],
                )
                if page.next_cursor:
                    second = db.search(
                        query,
                        limit=5,
                        fields=["title", "match"],
                        facets=["years", "venues", "tracks", "topics", "presentations"],
                        max_bytes=8388608,
                        cursor=page.next_cursor,
                    )
                    item["next_ids"] = [r.id for r in second.items]
                if ids:
                    item["url"] = db.review_link(query, paper=ids[0])
                results.append(item)
            except CatalogError as err:
                results.append(dict(input=spec, error=err.code, details=err.details))
    return dict(snapshot=pin, contract=1, cases=results)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    args = cli.parse_args()
    for name in ("example", "acl", "full"):
        vector = generate(name, args.folder)
        file = args.folder / (name + "-expected.json")
        file.write_bytes(encode(vector) + b"\n")
        print(name, len(vector["cases"]), file.stat().st_size)
