"""Replay strings, client operations and independently judged research intents."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import unicodedata
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory

from confpapers import Catalog, CatalogError, Query

from .oracle import scan_many

REPO_DIR = Path(__file__).resolve().parents[1]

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
    tests += [
        dict(q="", author="Bernhard Scholkopf"),
        dict(q="", author="Devris Isler"),
        dict(q="", author="Schölkopf Bernhard"),
        dict(q="ScanNet++"),
        dict(q="QuIP#"),
        dict(q="A*"),
        dict(q="LLMs for code generation", explore=True),
        dict(q="How can retrieval improve generation?", explore=True),
        dict(q="diffusion guidance for image editing", explore=True),
        dict(q="graph representation learning with missing features", explore=True),
        dict(q="RAG for question answering", explore=True, expand=True),
        dict(q="open vocabulary segmentation"),
        dict(q="DPO", expand=True),
        dict(q="RLHF", expand=True),
        dict(q="LLMs for code generation", explore=True, expand=True),
        dict(q="neural machine translation", explore=True),
        dict(q="How do retrievers select evidence for factual claims?", explore=True),
        dict(q="calibrating confidence under distribution shift", explore=True),
        dict(q="retrieval retrieve", explore=True),
    ]
    outputs = scan_many(db._store.records(), tests, db._store.read(db._store.files["lexicon"]))
    report = []
    for query, ordered in zip(tests, outputs, strict=True):
        page = db.search(Query(**query), limit=20)
        idx = db._reader.call("rank", query=Query(**query).json())["order"]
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
        claim = first.evidence["abstract"]
        record(
            "source",
            key,
            first.evidence["source"] == key
            and first.evidence["locator"] == first.url
            and (
                bool(claim and claim["provider"] and claim["locator"].startswith("https://"))
                if first.abstract
                else first.abstract_missing in {"not_provided", "ambiguous", "unverified"}
            ),
        )
    for limit in range(1, 11):
        q = Query(q="retrieval", editions=["acl/2023"])
        expected = db._reader.call("rank", query=q.json())["order"]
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
        ("https://repository.example/file", "NOT_FOUND"),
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


def relevance(db: Catalog, cases: list[dict]) -> dict:
    """Keep pooling gaps visible. A missing judgment never becomes a negative label."""

    def gain(values: list[int]) -> float:
        return sum((2**g - 1) / math.log2(i + 2) for i, g in enumerate(values[:10]))

    results: dict = {"snapshot": db.snapshot, "intents": len(cases)}
    if not cases:
        raise ValueError("no judgments")
    for explore in (False, True):
        rows = []
        for case in cases:
            grades = case["grades"]
            if not grades or not all(type(g) is int and 0 <= g <= 3 for g in grades.values()):
                raise ValueError("invalid grades")
            ideal = gain(sorted(grades.values(), reverse=True))
            positives = sum(g >= 2 for g in grades.values())
            if not positives:
                raise ValueError("no positive judgment")
            query = Query(**case["query"], explore=explore)
            page = db.search(query, fields=["id"], limit=10)
            ids = [hit.id for hit in page.items]
            missing = [pid for pid in ids if pid not in grades]
            row = dict(query=query.json(), ids=ids, unjudged=missing, pooled_positives=positives)
            if not missing:
                labels = [grades[pid] for pid in ids]
                retrieved = sum(g >= 2 for g in labels)
                row["precision_at_10"] = retrieved / 10
                row["pool_recall_at_10"] = retrieved / positives
                row["ndcg_at_10"] = gain(labels) / ideal
            rows.append(row)
        complete = not any(row["unjudged"] for row in rows)
        results["explore" if explore else "strict"] = {
            "complete": complete,
            **{
                metric: fmean(row[metric] for row in rows) if complete else None
                for metric in ("precision_at_10", "pool_recall_at_10", "ndcg_at_10")
            },
            "cases": rows,
        }
    return results


def printed_names(db: Catalog) -> dict:
    """Mine raw titles independently of the query parser and token index."""
    names: dict[str, set[str]] = {}
    scripts: dict[str, dict[str, str]] = {}
    for page in db._store.directory("cards"):
        for record in db._store.read(page, cache=False):
            words = record["title"].split(":", 1)[0].split()
            if not words:
                continue
            first = words[0].strip(".,?!")
            if (
                re.search("[⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉]", first)
                and re.fullmatch(r"[a-zA-Z0-9-]{3,64}", simple := unicodedata.normalize("NFKC", first))
                and re.search("[a-zA-Z]", simple)
                and record["status"] not in {"withdrawn", "retracted"}
            ):
                scripts.setdefault(simple, {})[record["id"]] = first
            if not re.search(r"[\^_]\{?\d", first):
                continue
            compact = re.sub(r"[{}^_$]", "", first)
            if re.fullmatch(r"[a-zA-Z0-9-]{3,64}", compact) and re.search("[a-zA-Z]", compact):
                names.setdefault(compact, set()).add(record["id"])
    literal = 0
    unresolved = []
    replayed = {}
    for name, expected in sorted(names.items()):
        request = Query(name)
        result = db.search(request, fields=["id"], limit=1)
        resolved = db.interpret(request)
        if result.total:
            if resolved != request:
                raise AssertionError(f"overrode a literal hit for {name}")
            literal += 1
        elif resolved == request:
            unresolved.append(name)
        else:
            page = db.search(resolved, fields=["title", "match"], limit=32)
            spelling = resolved.q.removeprefix('title:"').removesuffix('"')
            if page.total != len(page.items) or not expected.intersection(p.id for p in page.items):
                raise AssertionError(f"lost source on replay for {name}")
            for p in page.items:
                if spelling not in p.title or not any(
                    m["field"] == "title" and m["text"] == p.title[m["start"] : m["end"]]
                    for m in p.match
                ):
                    raise AssertionError(f"unverified title or offsets for {name}")
            replayed[name] = {"query": resolved.q, "ids": [p.id for p in page.items]}
    # Unicode scripts are a literal query, not a fallback. Test the reverse
    # mapping too: compact keyboard input must highlight the printed spelling.
    for name, spellings in sorted(scripts.items()):
        pending = dict(spellings)
        cursor = None
        while pending:
            page = db.search(Query(name), fields=["title", "match"], limit=50, cursor=cursor)
            for paper in page.items:
                if paper.id in pending:
                    word = pending.pop(paper.id)
                    if not any(
                        m["field"] == "title"
                        and m["start"] == 0
                        and m["end"] == len(word)
                        and m["text"] == word == paper.title[: len(word)]
                        for m in paper.match
                    ):
                        raise AssertionError(f"missing original title coordinates for {paper.id}")
            cursor = page.next_cursor
            if not cursor:
                break
        if pending:
            raise AssertionError(f"lost printed name {name} in {sorted(pending)}")
    return dict(
        snapshot=db.snapshot,
        unicode_scripts=scripts,
        inputs=len(names),
        literal=literal,
        unresolved=unresolved,
        replayed=replayed,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--reports", required=True, type=Path)
    parser.add_argument("--judgments", type=Path, default=REPO_DIR / "tests/relevance.json")
    args = parser.parse_args()
    args.reports.mkdir(exist_ok=True, parents=True)
    with Catalog.open(args.snapshot, args.root) as catalog:
        for name, func in (
            ("agent-tasks", tasks),
            ("direct-scan", independent),
            ("printed-names", printed_names),
        ):
            report = func(catalog)
            (args.reports / f"{name}.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print(name, "OK", flush=True)
        quality = relevance(catalog, json.loads(args.judgments.read_bytes()))
        (args.reports / "relevance.json").write_text(
            json.dumps(quality, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        for mode in ("strict", "explore"):
            print(mode, {k: v for k, v in quality[mode].items() if k != "cases"}, flush=True)
