"""Produce data-only comparison vectors for independent readers, with no test bridge in the app."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from confpapers import Catalog, CatalogError, Query
from confpapers.export import FORMATS, cite_key
from paperdata.codec import CONTRACT, encode
from paperdata.snapshot import BUNDLED, PIN, Store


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
                dict(q="AC²L-GAD"),
                dict(q="AC2L-GAD"),
                dict(q='title:"Plasticity-Preserving Continual Learning"'),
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
                dict(q="retrieval"),
                dict(q='"retrieval augmented generation"', editions=["acl/2023"]),
                dict(q="retrieval augmented generation", editions=["acl/2023"]),
                dict(q="ScanNet++", venues=["ICCV"]),
                dict(q="", author="LeCun Yann"),
                dict(q="", author="Weizhe Lin", sort="year"),
                dict(q="", topics=["Deep Learning->Large Language Models"], sort="year"),
                dict(q="DPO", expand=True),
                dict(q="How can retrieval help question answering?", explore=True, venues=["ACL"]),
                dict(q="video transformers for multimodal agents", explore=True, expand=True),
                dict(q="title:retrieval OR abstract:reasoning -survey", years=[2025, 2026]),
                dict(q='title:"graph neural networks"', sort="oldest"),
                dict(q='title:"language model"', sort="title", with_abstract=True),
                dict(q="https://aclanthology.org/2023.acl-short.133.pdf"),
                dict(q="ACL-2023-short.133"),
                dict(q="10.1609/aaai.v37i1.25070"),
                dict(q="transform*"),
                dict(q="contrastiv*"),
                dict(q="A*"),
                dict(q="alpha β"),
                dict(q="domain adaptation", sort="year", venues=["ACM MM"]),
                dict(q="-diffusion", editions=["iclr/2023"]),
                dict(q="the"),
                dict(q="the the"),
                dict(q="the the the the the"),
                dict(q="title:vision abstract:learning -author:smith", tracks=["Main"]),
                dict(q="rlhf OR dpo", expand=True),
                dict(q="reinforcement learning", presentations=["Poster"]),
                dict(q="https://doi.org/10.1609%2Faaai.v37i1.25070"),
                dict(q="https://arxiv.org/pdf/2310.00001.pdf"),
                dict(q="https://unsafe.example/path/../record"),
                dict(q="https://openreview.net/forum?id=r90KYcuB7JS&x=1"),
                dict(q="https://doi.org/10.1609/aaai.v37i1.25070", years=[2026]),
                dict(q="retrieval", years=[2023], venues=["ACL"], tracks=["Short"]),
                dict(q="diffusion", venues=["ICLR", "NeurIPS"], presentations=["Poster"]),
                dict(q="model", editions=["acl/2023"], topics=["__unknown__"]),
                dict(q="rlhf", expand=True, years=[2024, 2025], with_abstract=True),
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


def generate(name: str, root: Path, pin: str) -> dict:
    results = []
    with Catalog.open(pin, root) as db:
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


def build_example(path: Path) -> dict:
    """The adversarial grammar fixture is identical for every runtime."""
    from paperdata.pipeline.compile import build_release, fixture

    return build_release(path, *fixture(), f"contract-{CONTRACT}-example", example=True)


def prepare(folder: Path, example_only: bool) -> None:
    """Generate adapter checks without making another copy of the release."""
    from paperdata.pipeline.compile import build_release

    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as directory:
        staging = Path(directory)
        pins = {"example": build_example(staging / "example")}
        if not example_only:
            store = Store(BUNDLED, PIN["snapshot"])
            editions = store.manifest["editions"]
            # Exercise both a single complete venue-year and an incremental
            # upgrade from two whole editions. Read each source block once.
            acl = [e for e in editions if e["key"] == "acl/2023"]
            previous = editions[:2]
            keep = {e["key"] for e in [*acl, *previous]}
            subsets: dict[str, list[dict]] = {key: [] for key in keep}
            for record in store.records():
                key = record["evidence"]["source"]
                if key in subsets:
                    subsets[key].append(record)

            def compile_subset(name: str, selected: list[dict]) -> dict:
                if not selected or any(len(subsets[e["key"]]) != e["records"] for e in selected):
                    raise ValueError(f"Incomplete {name} release")
                rows = [row for e in selected for row in subsets[e["key"]]]
                return build_release(staging / name, rows, selected, f"contract-{CONTRACT}-{name}")

            pins["acl"] = compile_subset("acl", acl)
            older = compile_subset("previous", previous)
            (staging / "previous.json").write_bytes(encode(older) + b"\n")
            pins["full"] = PIN

        for name, pin in pins.items():
            source = BUNDLED if name == "full" else staging / name
            vector = generate(name, source, pin["snapshot"])
            (staging / (name + ".json")).write_bytes(encode(pin) + b"\n")
            raw = encode(vector) + b"\n"
            (staging / (name + "-expected.json")).write_bytes(raw)
            print(name, pin["snapshot"], len(vector["cases"]), "cases", flush=True)
        # Replace only artifacts owned by this check. Temporary (failed)
        # compilations must never replace the previous known-good inputs.
        for item in list(staging.iterdir()):
            previous = folder / item.name
            if previous.is_dir():
                previous.rename(staging / ("old-" + item.name))
            item.replace(previous)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--example-only", action="store_true", help="Only prepare synthetic edge cases")
    prepare(Path(__file__).resolve().parents[1] / ".checks", parser.parse_args().example_only)
