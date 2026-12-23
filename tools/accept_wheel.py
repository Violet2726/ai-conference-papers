"""Run with the installed wheel's own interpreter, from an empty working directory."""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import confpapers
from confpapers import Catalog, CatalogError, Query
from confpapers.codec import encode


def call(
    command: str, *args: str, body: dict | None = None, root: Path | None = None, code: int | None = 0
):
    cli = [sys.executable, "-I", "-m", "confpapers"]
    if root is not None:
        cli.extend(["--root", str(root)])
    cli.extend([command, *args])
    if body is not None:
        cli.extend(["--input", "-"])
    start = time.perf_counter_ns()
    proc = subprocess.run(
        cli,
        input=encode(body) if body is not None else None,
        capture_output=True,
        timeout=90,
        check=False,
    )
    ms = (time.perf_counter_ns() - start) / 1e6
    if (code is not None and proc.returncode != code) or proc.stderr or proc.stdout.count(b"\n") != 1:
        raise AssertionError((command, proc.returncode, proc.stderr[:200], proc.stdout[:200]))
    return json.loads(proc.stdout), ms


def stats(times: list[float]) -> dict:
    return dict(
        n=len(times),
        median_ms=round(statistics.median(times), 3),
        p95_ms=round(sorted(times)[(len(times) * 95 - 1) // 100], 3),
        max_ms=round(max(times), 3),
    )


def conformance(folder: Path, source: Path) -> dict:
    counts = {}
    for name in ("example", "acl", "full"):
        cases = json.loads((folder / (name + "-expected.json")).read_bytes())
        pin = cases["snapshot"]
        root = folder / name
        with Catalog.open(pin, root) as db:
            if name == "example":
                vectors = json.loads((source / "contracts/vectors.json").read_bytes())
                counts["scanner"] = len(vectors)
                target = vectors + [{"query": v["input"], **v} for v in cases["cases"]]
            else:
                target = [{"query_input": v["input"], **v} for v in cases["cases"]]
            for case in target:
                q = case.get("input") or case["query"]
                params = {
                    "query": q,
                    "snapshot": pin,
                    "fields": ["title", "match"],
                    "facets": ["venues", "tracks", "years", "topics", "presentations"],
                    "limit": 20,
                    "max_bytes": 8388608,
                }
                try:
                    result = db.search(**{k: v for k, v in params.items() if k != "snapshot"}).as_dict()
                except CatalogError as exc:
                    if exc.code != case.get("error"):
                        raise
                    payload, _ = call("search", body=params, root=root, code=exc.exit_code)
                    assert payload["error"] == exc.as_dict(), q
                    continue
                assert [r.id for r in result["items"]] == case["ids"] and result["total"] == case.get(
                    "total", len(case["ids"])
                ), q
                payload, _ = call("search", body=params, root=root)
                assert payload == json.loads(encode(result)), q
                if "matches" in case:
                    assert [r["match"] for r in payload["items"][:3]] == case["matches"] and payload[
                        "facets"
                    ] == case["facets"], q
                if "next_ids" in case:
                    second, _ = call(
                        "search", body=dict(params, cursor=payload["next_cursor"], limit=5), root=root
                    )
                    assert [r["id"] for r in second["items"]] == case["next_ids"], q
        counts[name] = len(cases["cases"])
    return dict(passed=sum(counts.values()), cases=counts)


def benchmark(folder: Path, samples: int) -> dict:
    pin = json.loads((folder / "full.json").read_bytes())["snapshot"]
    root = folder / "full"
    tasks = [
        "retrieval augmented generation",
        '"retrieval augmented generation"',
        "diffusion",
        "large language model",
        "RAG",
        "title:transformer",
        "C++",
        "C#",
        "graph neural network",
        "vision language",
    ]
    queries = list(map(Query, tasks))
    cold = []
    warm = []
    exact = []
    with Catalog.open(pin, root) as db:
        for i in range(-10, samples):
            q = queries[i % len(tasks)]
            t = time.perf_counter_ns()
            page = db.search(q, limit=20)
            ms = (time.perf_counter_ns() - t) / 1e6
            assert page.complete and page.total > 0
            if i >= 0:
                warm.append(ms)
            t = time.perf_counter_ns()
            assert db.get(page.items[0].id).id == page.items[0].id
            if i >= 0:
                exact.append((time.perf_counter_ns() - t) / 1e6)
        for i in range(samples):
            q = queries[i % len(tasks)]
            answer, ms = call(
                "search", root=root, body={"query": q.json(), "limit": 20, "snapshot": pin}
            )
            assert answer["complete"]
            cold.append(ms)
    return dict(
        samples=samples,
        queries=tasks,
        scope="local CPython, files may be warm in the OS cache",
        warm_search_20=stats(warm),
        detail_id=stats(exact),
        new_python_process=stats(cold),
    )


def smoke(folder: Path, home: Path) -> dict:
    os.environ.pop("CONFPAPERS_HOME", None)
    full_pin = json.loads((folder / "full.json").read_bytes())["snapshot"]
    assert call("status")[0]["records"] == 97150
    assert Catalog.open().snapshot == full_pin
    assert call("search", "C++")[0]["total"] == 51
    os.environ["CONFPAPERS_HOME"] = str(home)
    missing = call("status", code=3)[0]
    assert missing["error"]["code"] == "SNAPSHOT_MISSING"
    sid = json.loads((folder / "acl.json").read_bytes())["snapshot"]
    assert call("sync", "--from", str(folder / "acl"), "--snapshot", sid)[0]["records"] == 1075
    sample = call(
        "search", '"retrieval augmented generation"', "--edition", "acl/2023", "--limit", "5"
    )[0]
    assert sample["total"] == 2 and sample["items"][0]["id"] == "acl-2023-short.133"
    assert call("search", "nonexistenttermxy")[0]["total"] == 0
    sid = sample["snapshot"]
    full = call("sync")[0]
    assert full["records"] == 97150 and full["snapshot"] == full_pin
    assert call("verify")[0] == full
    query = Query('"high dimensional spheres"', editions=["iclr/2023"])
    with Catalog.open() as db:
        page = db.search(query, limit=5)
        assert page.total == 1
        record = (
            db.get_many([x.id for x in page.items], fields=["title", "abstract", "evidence", "url"])
            .items[0]
            .record
        )
        assert record.id == "iclr-2023-r90KYcuB7JS" and record.abstract is None
        assert (
            record.abstract_missing == "withheld_rights"
            and record.url == "https://openreview.net/forum?id=r90KYcuB7JS"
        )
        assert db.resolve(record.url).id == record.id
        link = db.review_link(query, paper=record.id)
        out = home / "review.json"
        receipt = db.export(query, out, "review", selected_ids=[record.id])
        assert json.loads(out.read_bytes())["ids"] == [record.id]
    assert call("sync", "--from", str(folder / "acl"), "--snapshot", sid)[0]["snapshot"] == sid
    assert Catalog.open().snapshot == sid and Catalog.open(snapshot=full_pin).snapshot == full_pin
    return dict(installed=full, sample=sid, restored=sid, review=receipt, link=link)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--samples", type=int, default=50)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    source = Path(__file__).resolve().parents[1]
    if Path(confpapers.__file__).resolve().is_relative_to(source / "confpapers"):
        raise SystemExit("Run from outside the checkout with a wheel-only interpreter.")
    report = dict(
        python=platform.python_version(), system=platform.system(), sdk=confpapers.__version__
    )
    with TemporaryDirectory() as d:
        report["offline"] = smoke(args.folder, Path(d) / "library")
        print("PASS package install, lookup, review and rollback", flush=True)
        report["conformance"] = conformance(args.folder, source)
        print("PASS conformance", report["conformance"], flush=True)
        report["benchmark"] = benchmark(args.folder, args.samples)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("PASS benchmark", report["benchmark"], flush=True)


if __name__ == "__main__":
    main()
