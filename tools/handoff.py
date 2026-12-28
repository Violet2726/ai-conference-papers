"""Produce data-only comparison vectors for independent readers, with no test bridge in the app."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from confpapers import Catalog, CatalogError, Query
from confpapers.codec import CONTRACT, compress, encode
from confpapers.export import FORMATS, cite_key
from confpapers.snapshot import PIN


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
        dict(q="xx*"),
        dict(q="How does retrieval improve generation?", explore=True),
        dict(q="C++ extrapolatedterm RAG", explore=True, expand=True),
        dict(q="Wei Li", explore=True),
        dict(q="in the", explore=True),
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
                dict(q='title:"C++ retrieval augmented generation"', author="Wei Li"),
                dict(q='title:"C++ retrieval augmented generation"', author="UnknownName"),
                dict(q="author:Li"),
                dict(q="β-VAE"),
                dict(q='"Ming Wei"'),
                dict(q="RAG -survey"),
            ]
        )
    if name == "full":
        common.extend(
            [
                # Resolve real publisher links without silently rewriting the path.
                dict(q="HTTPS://DOI.ORG/10.18653%2Fv1%2F2023.acl-short.133"),
                dict(q="https://openreview.net/forum?id=r90KYcuB7%4aS"),
                dict(q="https://openreview.net/forum?id=r90KYcuB7JS&"),
                dict(q="https://openreview.net/pdf?id%3Dr90KYcuB7JS"),
                dict(q="https://aclanthology.org/unused/%2e%2E/2023.acl-short.133/"),
                dict(q="https://aclanthology.org/%5C2023.acl-short.133/"),
                dict(q="https://aclanthology.org/%e0%a4"),
                dict(q="https://doi.org/10.1234/%GG"),
                dict(q="https://arxiv.org/pdf/2402.07712v2.pdf"),
                dict(q="https://ndownloader.figshare.com/files/61572697"),
                dict(q="https://www.iztok-jr-fister.eu/static/publications/357.pdf"),
                dict(q="https://repository.example.org/document/123"),
                dict(q="https://docs..example.org/document/123"),
                dict(q="https://doi.org/wrong-format"),
                dict(q="https://openreview.net/forum"),
                dict(q="arXiv:2603.19693v1"),
                dict(q="arXiv:2603.19693v2"),
                dict(q='"Fast Edge Inference"'),
                dict(q="LoRA-E²", editions=["www/2026"]),
                dict(q="10.52202/079017-1490", author="Yunzhen Feng"),
                dict(q='title:"model collapse demystified"', author="Yunzhen Feng"),
                dict(q="iclr-2025-xJDxVDG3x2", author="Liang Wang"),
                dict(q="neurips-2025-jtMDzggo6M", author="Zherui Yang"),
                dict(q="\ufeffdiffusion\u0085OR title:retrieval", sort="oldest"),
                dict(
                    q='abstract:"graph neural" OR title:geometry -survey',
                    sort="year",
                    years=[2023, 2025],
                ),
                dict(q="ﬁne-tuning", author="Li", sort="title"),
                dict(q="𝐑ＡＧ", expand=True, years=[2024]),
                dict(q="title:ΦFlow OR title:physics"),
                dict(q="DOİ:10.18653/v1/2023.acl-short.133"),
                dict(q="unknown:word", years=[1900]),
                dict(q="https://unknown.test/paper", editions=["never/2040"]),
                dict(q="word", topics=["unknown"], years=[2023]),
                dict(q="term", years=[1800], tracks=[""]),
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
                dict(q="Retrieval-Augmented Generation"),
                dict(q="Large Language Diffusion Models"),
                dict(q="Learning Noisy OR Bayesian Networks with Max-Product Belief Propagation"),
                dict(q="Exact k -Center Clustering on Graphs for Small k"),
                dict(q="Back to the Future: Toward a Hybrid Architecture for Ad Hoc Teamwork"),
                dict(
                    q="Back to the Future: Toward a Hybrid Architecture for Ad Hoc Teamwork",
                    years=[2024],
                ),
                dict(q="ACE-2005-PT: Corpus for Event Extraction in Portuguese"),
                dict(q="A Missing Title: Unknown Results"),
                dict(
                    q="RAGTruth: A Hallucination Corpus for Developing Trustworthy Retrieval-Augmented Language Models",
                    author="Cheng Niu",
                ),
                dict(q='title:"Large Language Diffusion Models"'),
                dict(
                    q="Swarical: An Integrated Hierarchical Approach to Localizing Flying Light Specks"
                ),
                dict(q="title:hallucination RAG"),
                dict(q="long-term dialog memory"),
                dict(q="long-term dialog memory", years=[2026]),
                dict(q="abstract:graph", editions=["iclr/2026"]),
                dict(q='abstract:"graph network"', editions=["iclr/2026"]),
                dict(
                    q='title:"RAGTruth: A Hallucination Corpus for Developing Trustworthy Retrieval-Augmented Language Models"'
                ),
                dict(q="title:diffusion -abstract:denoising", sort="title", years=[2023, 2024]),
                dict(q="https://openreview.net/pdf?id=02f3mUtqnM"),
                dict(q='author:"Cheng Niu"', sort="oldest"),
                dict(q="C++ OR C#"),
                dict(q='title:"Segment Anything"'),
                dict(q='title:"Visual Instruction Tuning"'),
                dict(q='title:"Segment Anything"', sort="year"),
                dict(q="Segment Anything"),
                dict(q="vision language", venues=["CVPR", "cvpr"], with_abstract=True),
                dict(q="retrieval", venues=["ACM MM"], editions=["ACM MM/2025"]),
                dict(q="10.1145/3774904.3792600"),
                dict(q="https://dblp.org/rec/conf/www/ZhaoLPYX26.html"),
                dict(q="arXiv:2302.02091"),
                dict(q="https://arxiv.org/pdf/2302.02091v1.pdf"),
                dict(q="https://arxiv.org/abs/2302.02091v99"),
                dict(q="arxiv:2302.02091", venues=["kdd"]),
                dict(q="Large Language Model Unlearning"),
                dict(q="ScanNet++"),
                dict(q="A* search"),
                dict(q="QuIP#"),
                dict(q="LLMs for code generation", explore=True),
                dict(q="RLHF", expand=True),
                dict(q="DPO OR ICL", expand=True),
                dict(q="LLMs for code generation", explore=True, expand=True),
                dict(q="NLP for scientific documents", expand=True, explore=True),
                dict(q="How do retrievers select evidence for factual claims?", explore=True),
                dict(
                    q="calibrating confidence under distribution shift", explore=True, venues=["iclr"]
                ),
                dict(q="acceleration of inference", explore=True, sort="year"),
                dict(q="retrieval retrieve", explore=True),
                dict(q="ASR", expand=True),
                dict(q="topic:RL", expand=True),
                dict(q='"DPO"', expand=True),
                dict(q="large language diffusion", expand=True),
                dict(q="neural machine translation", explore=True),
                dict(q="open vocabulary segmentation"),
                dict(q="graph neural network", explore=True),
                dict(q="RAG for question answering", explore=True, expand=True, venues=["acl"]),
                dict(
                    q="How can a vision transformer detect open-vocabulary objects?",
                    explore=True,
                    years=[2024, 2025],
                ),
                dict(q="Does diffusion improve sampling?", explore=True, sort="oldest"),
                dict(q="Contrastive learning for recommender systems", explore=True, author="Wei Wang"),
                dict(q="", author="Bernhard Scholkopf"),
                dict(q="", author="Devris Isler"),
                dict(q="", author="Günnemann Stephan"),
                dict(q="graph", author="Peter Richtarik"),
                dict(q="retrieval augmented generation", explore=True),
                dict(q="acl-2023-short.133", explore=True),
                dict(q="", editions=["iclr/2026"], with_abstract=True),
                dict(q="vision", with_abstract=True, years=[2024], venues=["cvpr"], sort="title"),
                dict(q="iclr-2026-Bp3I456do5", with_abstract=True),
                dict(q="C++", with_abstract=True),
                dict(q="diffusion", editions=["icml/2023"], years=[2024]),
                dict(q="RAG", expand=True, tracks=["Long", "Short"], venues=["acl"]),
            ]
        )
    return common


def exports(db: Catalog, query: Query, ids: list[str]) -> dict:
    """Hash exact public bytes. Replay the selection in a non-ranking order."""
    with TemporaryDirectory() as tmp:
        order = list(reversed(ids[:3]))
        hashes = {}
        for fmt in FORMATS:
            output = Path(tmp) / fmt
            receipt = db.export(query, output, fmt, selected_ids=order)
            if fmt == "review":
                review = json.loads(output.read_bytes())
                del review["created_at"]
            else:
                hashes[fmt] = receipt["sha256"]
        return {"review": review, "sha256": hashes}


def generate(name: str, folder: Path | None = None) -> dict:
    pin = (
        json.loads((folder / (name + ".json")).read_bytes())["snapshot"] if folder else PIN["snapshot"]
    )
    results = []
    with Catalog.open(pin, folder / name if folder else None) as db:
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
                if "expansions" in page.as_dict():
                    item["expansions"] = page.expansions
                if "terms" in page.as_dict():
                    item["terms"] = page.terms
                    item["unmatched"] = page.as_dict().get("unmatched", [])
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
                    if name == "full" and query.q in {
                        "iclr-2025-xJDxVDG3x2",
                        "10.52202/079017-1490",
                        "C++",
                        "C#",
                        "β-VAE",
                        "retrieval augmented generation",
                        "acl-2023-short.133",
                        "long-term dialog memory",
                        "RAG",
                        "diffusion",
                    }:
                        item["exports"] = exports(db, query, ids)
                results.append(item)
            except CatalogError as err:
                results.append(dict(input=spec, error=err.code, details=err.details))
    return dict(snapshot=pin, contract=CONTRACT, cases=results)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path, nargs="?")
    cli.add_argument(
        "--installed",
        type=Path,
        metavar="FILE.json.gz",
        help="Generate the real browser fixture from the installed SDK",
    )
    args = cli.parse_args()
    if bool(args.folder) == bool(args.installed):
        cli.error("Supply a prepared directory or --installed FILE.json.gz")
    if args.installed:
        vector = generate("full")
        args.installed.write_bytes(compress(encode(vector)))
        print(vector["snapshot"], len(vector["cases"]), "cases")
        raise SystemExit
    for name in ("example", "acl", "full"):
        vector = generate(name, args.folder)
        file = args.folder / (name + "-expected.json")
        file.write_bytes(encode(vector) + b"\n")
        print(name, len(vector["cases"]), file.stat().st_size)
