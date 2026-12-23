"""Raw field scan, deterministic agent tasks and an unscored, blinded relevance worksheet."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from confpapers import Catalog, CatalogError, Query

from .oracle import check_atom, expression, prepare, tokenize

SEARCHES = [
    "C++",
    "C#",
    "retrieval augmented generation",
    '"retrieval augmented generation"',
    "RAG",
    "RAG -survey",
    "diffusion",
    "graph neural network",
    "large language models",
    "title:retrieval OR title:agent -survey",
    'author:"Wei Li"',
    'title:agent safety OR "model evaluation" -survey',
]
PAPER = "iclr-2023-r90KYcuB7JS"


def independent(db: Catalog) -> dict:
    tests = [dict(q=q) for q in SEARCHES] + [dict(q="RAG", expand=True), dict(q="", author="Wei Li")]
    compiled = []
    outputs = []
    for query in tests:
        groups, excluded = expression(query["q"], query.get("expand", False))
        compiled.append((groups, excluded, set(tokenize(query.get("author", "")))))
        outputs.append([])
    for path in sorted((db._store.root / "catalog").rglob("*.jsonl.gz")):
        with gzip.open(path) as f:
            for r in map(json.loads, f):
                if r["status"] in {"withdrawn", "retracted"}:
                    continue
                doc = prepare(r)
                for (groups, neg, names), target in zip(compiled, outputs, strict=True):
                    if names and not any(names <= set(x) for x in doc[3]):
                        continue
                    if any(check_atom(doc, token) for token in neg):
                        continue
                    highest = -1
                    for group in groups:
                        score = 0
                        for atom in group:
                            part = check_atom(doc, atom)
                            if part == 0:
                                break
                            score += part
                        else:
                            highest = max(score, highest)
                    if highest >= 0:
                        target.append((-highest, -r["year"], r["id"]))
    report = []
    for query, expected in zip(tests, outputs, strict=True):
        ordered = [x[2] for x in sorted(expected)]
        page = db.search(Query(**query), limit=20)
        idx = db._engine.execute(Query(**query)).order
        actual = [db._store.record(i)["id"] for i in idx]
        if ordered != actual:
            raise AssertionError(
                (query, len(ordered), len(actual), list(set(ordered) ^ set(actual))[:5])
            )
        if ordered[:20] != [h.id for h in page.items] or len(ordered) != page.total:
            raise AssertionError(query)
        report.append(
            dict(
                query=query,
                total=len(ordered),
                first20=ordered[:20],
                order_sha256=hashlib.sha256("\n".join(ordered).encode()).hexdigest(),
            )
        )
    return {"snapshot": db.snapshot, "verified": len(report), "queries": report}


def tasks(db: Catalog) -> dict:
    """Six task families. All judgments here are mechanical, never model- or human-scored."""
    evidence = []

    def record(family: str, task: str, valid: bool):
        if not valid:
            raise AssertionError((family, task))
        evidence.append({"family": family, "task": task, "ok": True})

    for key in sorted(db.describe()["editions"])[:10]:
        paper = db.get(db.search(Query(editions=[key]), limit=1).items[0].id)
        record(
            "identity",
            key,
            db.resolve(paper.url).id == paper.id and db.resolve(paper.id).id == paper.id,
        )
    for q in SEARCHES[:10]:
        result = db.search(Query(q=q), fields=["title", "match"], limit=5)
        record("topic", q, bool(result.total and all(h.match for h in result.items)))
    for key in [
        "acl/2023",
        "acl/2024",
        "icml/2023",
        "icml/2025",
        "iclr/2023",
        "iclr/2025",
        "neurips/2024",
        "aaai/2023",
        "acmmm/2025",
        "sigir/2026",
    ]:
        first = db.get(db.search(Query(editions=[key]), limit=1).items[0].id)
        venue = key.split("/")[0]
        record(
            "source",
            key,
            first.evidence["source"] == key
            and first.evidence["locator"] == first.url
            and (
                bool(first.abstract and first.evidence["abstract"]["license"])
                if venue in ("acl", "icml")
                else (
                    bool(first.abstract and first.evidence["abstract"]["decision"] == "educational")
                    or first.abstract is None and first.abstract_missing == "withheld_rights"
                )
            ),
        )
    for limit in range(1, 11):
        q = Query(q="retrieval", editions=["acl/2023"])
        expected = db._engine.execute(q).order
        ids = []
        cursor = None
        while True:
            page = db.search(q, limit=limit, cursor=cursor, max_bytes=1350)
            ids.extend(h.id for h in page.items)
            cursor = page.next_cursor
            if not cursor:
                break
        lookup = db.get_many([ids[0], "acl-2023-missing", ids[0]], fields=["title", "url"])
        record(
            "paging",
            str(limit),
            ids == [db._store.record(i)["id"] for i in expected]
            and len(set(ids)) == len(ids)
            and [s.status for s in lookup.items] == ["ok", "not_found", "ok"]
            and lookup.items[0].record == lookup.items[2].record,
        )
    with TemporaryDirectory() as folder:
        for i, q in enumerate(SEARCHES[:10]):
            query = Query(q)
            ids = [x.id for x in db.search(query, limit=3).items]
            output = Path(folder) / f"{i}.json"
            receipt = db.export(query, output, "review", selected_ids=ids)
            doc = json.loads(output.read_bytes())
            record(
                "handoff",
                q,
                doc["ids"] == ids
                and doc["snapshot"] == db.snapshot
                and receipt["sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
                and "paper=" in db.review_link(query, paper=ids[0]),
            )
    for case, expected in [
        ("missing-2025-xyz", "NOT_FOUND"),
        ("missing:word", "INVALID_QUERY"),
        ('"unterminated', "INVALID_QUERY"),
        ("foo*bar", "INVALID_QUERY"),
        ("xx*", "INVALID_QUERY"),
        ("q" * 513, "INVALID_QUERY"),
        ("https://invalid.example/file", "INVALID_QUERY"),
        ("OR word", "INVALID_QUERY"),
        ("-survey", "INVALID_QUERY"),
        ("file:///no-access", "INVALID_QUERY"),
    ]:
        try:
            db.search(Query(case))
        except CatalogError as exc:
            record("failure", case[:24], exc.code == expected)
        else:
            raise AssertionError(case)
    if len(evidence) != 60:
        raise AssertionError("incomplete replay")
    return {
        "snapshot": db.snapshot,
        "passed": len(evidence),
        "kind": "deterministic_client",
        "tasks": evidence,
    }


def worksheet(db: Catalog, path: Path) -> None:
    """Prepare a 120-intent adjudication set. Grading cells intentionally remain blank."""
    ids = []
    venues = [
        key
        for key in sorted(db.describe()["editions"])
        if key.split("/")[0] in ("acl", "icml", "iclr", "cvpr", "neurips")
    ]
    for edition in venues:
        page = db.search(Query(editions=[edition]), limit=5)
        ids.append(page.items[4].id)
    groups = {
        "known": [dict(q=pid) for pid in ids],
        "technical": [
            dict(q=q)
            for q in [
                "C++",
                "C#",
                "RAG",
                "LoRA",
                "RLHF",
                "ASR",
                "LLM",
                "β-VAE",
                "CLIP",
                "diffusion",
                "transformers",
                "OOD",
                "VLM",
                "MoE",
                "GNN",
                "BERT",
                "LSTM",
                "NLP",
                "ViT",
                "GAN",
            ]
        ],
        "author": [
            dict(author=name)
            for name in [
                "Wei Li",
                "Li Wei",
                "Ian Goodfellow",
                "Yoshua Bengio",
                "Chelsea Finn",
                "Percy Liang",
                "Kaiming He",
                "Fei-Fei Li",
                "Jianfeng Gao",
                "Yann LeCun",
                "Diyi Yang",
                "Satoshi Nakamura",
                "Ming Zhou",
                "Jürgen Schmidhuber",
                "Yejin Choi",
                "Yoshimasa Tsuruoka",
                "Sergey Levine",
                "Andrew Ng",
                "Danqi Chen",
                "Tianqi Chen",
            ]
        ],
        "theme": [
            dict(q=q)
            for q in [
                "retrieval augmented generation",
                "question answering",
                "vision language",
                "image generation",
                "text summarization",
                "graph neural networks",
                "document retrieval",
                "reinforcement learning",
                "representation learning",
                "object detection",
                "federated learning",
                "multilingual translation",
                "model compression",
                "recommendation",
                "visual reasoning",
                "long context",
                "video understanding",
                "natural language inference",
                "speech recognition",
                "few shot learning",
            ]
        ],
        "boundary": [
            dict(q=q)
            for q in [
                "RAG -survey",
                '"retrieval augmented generation"',
                'title:agent safety OR "model evaluation" -survey',
                "language -title:model",
                "α",
                "\\alpha",
                "Ｃ＋＋",
                "C sharp",
                "C++ -title:survey",
                'author:"Wei Li"',
                '"graph neural network"',
                "title:RAG",
                "retriev*",
                "title:survey -review",
                "abstract:transformer",
                "RAG OR retrieval",
                '"machine translation"',
                "title:language -abstract:language",
                "C# OR C++",
                "title:transformer OR title:diffusion",
            ]
        ],
        "low_coverage": [
            dict(q=q, venues=[venue])
            for venue in ["aaai", "iclr", "acmmm", "kdd", "sigir"]
            for q in ["agent", "retrieval", "graph", "vision"]
        ],
    }
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "intent_id",
                "split",
                "group",
                "query_json",
                "pool_position",
                "paper_id",
                "grade_0_3",
                "adjudication",
            ]
        )
        i = 0
        for family, queries in groups.items():
            if len(queries) != 20:
                raise ValueError(family)
            for spec in queries:
                i += 1
                page = db.search(Query(**spec), limit=10)
                order = sorted(
                    [hit.id for hit in page.items],
                    key=lambda k: hashlib.sha256(f"{i}/{k}".encode()).hexdigest(),
                )
                for j, pid in enumerate(order or [""]):
                    writer.writerow(
                        [
                            i,
                            "holdout" if i % 3 == 0 else "dev",
                            family,
                            json.dumps(spec, ensure_ascii=False),
                            j + 1,
                            pid,
                            "",
                            "",
                        ]
                    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--reports", required=True, type=Path)
    args = parser.parse_args()
    args.reports.mkdir(exist_ok=True, parents=True)
    with Catalog.open(args.snapshot, args.root) as catalog:
        for name, func in (("agent-tasks", tasks), ("direct-scan", independent)):
            report = func(catalog)
            (args.reports / f"{name}.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print(name, "OK", flush=True)
        worksheet(catalog, args.reports / "intents-unscored.csv")
        print("worksheet OK", flush=True)
