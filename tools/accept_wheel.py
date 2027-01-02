"""Run with the installed wheel's own interpreter, from an empty working directory."""

from __future__ import annotations

import argparse
import gzip
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import time
import unicodedata
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import confpapers
from confpapers import Catalog, CatalogError, Query
from confpapers.schema import PAPER, REQUESTS, SCHEMA, command
from paperdata.codec import encode
from paperdata.snapshot import BUNDLED

# The acceptance harness can read the reviewed publication ledger. The
# installed reader remains isolated from the checkout and compiler.
publication = Path(__file__).resolve().parents[1] / "paperdata"
counts = {
    key: entry["records"]
    for key, entry in json.loads((publication / "sources/editions.json").read_bytes()).items()
}


def offline(event, _args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise AssertionError("Offline wheel attempted network access")


def check_install():
    data = BUNDLED
    if data.resolve().is_relative_to(Path(__file__).resolve().parents[1] / "paperdata"):
        raise SystemExit("Run from outside the checkout with a wheel-only interpreter.")
    # The wheel is a reader, not a copy of the compiler, Web adapter or sources.
    assert not any(
        (data.parent / part).exists() for part in ("pipeline", "sources", "schema", "reader")
    )
    assert not list(data.parent.glob("*.ts"))
    with Catalog.open() as db:
        status = db.describe()
        assert version("confpapers") == confpapers.__version__
        assert status["release"] == json.loads((data.parent / "pin.json").read_bytes())["release"]
        assert status["snapshot"] == json.loads((publication / "pin.json").read_bytes())["snapshot"]
        assert status["records"] == sum(counts.values()) and not status["synthetic"]
        assert {k: e["records"] for k, e in status["editions"].items()} == counts
        definitions = json.loads(gzip.decompress((data / "contracts/definitions.json.gz").read_bytes()))
        assert definitions["paper.schema.json"] == {"$schema": SCHEMA, **PAPER}
        assert definitions["commands.json"] == {name: command(name) for name in REQUESTS}
        query = Query("retrieval augmented generation", editions=["acl/2023"])
        acl = db.search(query)
        assert acl.total == 5 and acl.items[0].id == "acl-2023-short.133"
        assert db.resolve("10.18653/v1/2023.acl-short.133").id == acl.items[0].id

        topic = db.search(
            Query("How do language models use retrieved evidence?", explore=True, venues=["acl"]),
            fields=["match", "venue"],
            limit=5,
        )
        assert topic.terms and len(topic.items) == 5
        assert all(
            r.venue == "ACL" and r.match and all(m["field"] != "author" for m in r.match)
            for r in topic.items
        )
        assert "explore=1" in db.review_link(Query(**topic.query), paper=topic.items[0].id)

        # Independent scan of the shipped records. Abstract coverage can legitimately
        # change between releases. A search count alone would miss swapped hits.
        cpp = re.compile(r"(?<![^\W_])c\+\+(?![^\W_])")
        expected = set()
        dimensions = {}
        count = 0
        for path in (data / "search/details").glob("*.json.gz"):
            for row in json.loads(gzip.decompress(path.read_bytes())):
                count += 1
                if row["status"] in ("retracted", "withdrawn"):
                    continue
                fields = [row["title"], row["abstract"], row["topic"], *row["authors"]]
                if any(cpp.search(unicodedata.normalize("NFKC", s).casefold()) for s in fields if s):
                    expected.add(row["id"])
                    dimensions[row["id"]] = (row["evidence"]["source"].split("/")[0], row["year"])
        assert count == status["records"] and "iclr-2026-oO6D0whLDo" in expected
        hits = []
        cursor = None
        while True:
            page = db.search(Query("C++"), limit=7, fields=["match"], cursor=cursor)
            assert page.total == len(expected) and page.scope["abstracts"] == status["abstracts"]
            for item in page.items:
                assert item.match and all(m["term"] == "c++" for m in item.match)
                hits.append(item.id)
            cursor = page.next_cursor
            if not cursor:
                break
        assert set(hits) == expected and len(hits) == len(expected)
        # Exercise mixed outcomes on the installed wheel and the production
        # snapshot. A byte-limited page may end in the middle of a batch.
        request = [*hits[:40], "", hits[0], " " + hits[-1]]
        cursor = None
        seen = []
        while True:
            batch = db.get_many(request, fields=["title"], cursor=cursor, max_bytes=4096)
            assert len(encode(batch.as_dict())) <= 4096
            for item in batch.items:
                assert item.index == len(seen)
                if item.status == "ok":
                    seen.append(item.record.id)
                else:
                    assert item.status == "invalid_argument" and item.id in ("", request[-1])
                    seen.append(item.id)
            cursor = batch.next_cursor
            if not cursor:
                break
        assert seen == request
        # Both labels occur in multiple editions. Each facet is counted with
        # its own filter removed and the other filter still applied.
        selected = db.search(
            Query("C++", venues=["iclr"], years=[2026]), limit=50, facets=["years", "venues"]
        )
        assert selected.facets["years"] == Counter(y for v, y in dimensions.values() if v == "iclr")
        assert selected.facets["venues"] == Counter(v for v, y in dimensions.values() if y == 2026)
        assert {hit.id for hit in selected.items} == {
            pid for pid, group in dimensions.items() if group == ("iclr", 2026)
        }
        assert db.resolve("arXiv:2302.02091").id == "aaai-2023-25071"
        assert (
            db.resolve("https://dblp.org/rec/conf/www/ZhaoLPYX26").id
            == db.resolve("10.1145/3774904.3792600").id
        )
        return dict(snapshot=db.snapshot, records=count, cpp_hits=len(hits))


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
        root = BUNDLED if name == "full" else folder / name
        with Catalog.open(pin, root) as db:
            if name == "example":
                vectors = json.loads((source / "contracts/catalog/vectors.json").read_bytes())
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
    root = BUNDLED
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
    batch = []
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
        papers = db.search(Query("diffusion"), limit=50, fields=["title"]).items
        ids = [paper.id for paper in papers]
        assert len(ids) == 50
        for _ in range(samples):
            t = time.perf_counter_ns()
            results = db.get_many(ids, fields=["title"])
            batch.append((time.perf_counter_ns() - t) / 1e6)
            assert results.ok and [x.record for x in results.items] == papers
    return dict(
        samples=samples,
        queries=tasks,
        scope="local CPython, files may be warm in the OS cache",
        warm_search_20=stats(warm),
        detail_id=stats(exact),
        warm_titles_50=stats(batch),
        new_python_process=stats(cold),
    )


def smoke(folder: Path, home: Path, full_cpp_count: int) -> dict:
    os.environ.pop("CONFPAPERS_HOME", None)
    full_pin = json.loads((folder / "full.json").read_bytes())["snapshot"]
    assert call("status")[0]["records"] == sum(counts.values())
    assert Catalog.open().snapshot == full_pin
    assert call("search", "C++")[0]["total"] == full_cpp_count
    os.environ["CONFPAPERS_HOME"] = str(home)
    missing = call("status", code=3)[0]
    assert missing["error"]["code"] == "SNAPSHOT_MISSING"
    sid = json.loads((folder / "acl.json").read_bytes())["snapshot"]
    assert (
        call("sync", "--from", str(folder / "acl"), "--snapshot", sid)[0]["records"]
        == counts["acl/2023"]
    )
    sample = call(
        "search", '"retrieval augmented generation"', "--edition", "acl/2023", "--limit", "5"
    )[0]
    assert sample["total"] == 2 and sample["items"][0]["id"] == "acl-2023-short.133"
    assert call("search", "nonexistenttermxy")[0]["total"] == 0
    sid = sample["snapshot"]
    full = call("sync")[0]
    assert full["records"] == sum(counts.values()) and full["snapshot"] == full_pin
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
        assert record.id == "iclr-2023-r90KYcuB7JS" and record.abstract
        assert record.evidence["abstract"]["provider"] == "openreview"
        assert record.evidence["abstract"]["locator"] == "https://openreview.net/forum?id=r90KYcuB7JS"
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
    cli.add_argument(
        "folder", nargs="?", type=Path, help="Also replay the prepared example, ACL and full fixtures"
    )
    cli.add_argument("--samples", type=int, default=50)
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    if bool(args.folder) != bool(args.output) or args.samples < 1:
        cli.error("provide both folder and --output for a full replay, with positive --samples")
    sys.addaudithook(offline)
    installed = check_install()
    if not args.folder:
        print(json.dumps(installed))
        return
    source = Path(__file__).resolve().parents[1]
    report = dict(
        python=platform.python_version(), system=platform.system(), sdk=confpapers.__version__
    )
    with TemporaryDirectory() as d:
        report["offline"] = smoke(args.folder, Path(d) / "library", installed["cpp_hits"])
        print("PASS package install, lookup, review and rollback", flush=True)
        report["conformance"] = conformance(args.folder, source)
        print("PASS conformance", report["conformance"], flush=True)
        report["benchmark"] = benchmark(args.folder, args.samples)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("PASS benchmark", report["benchmark"], flush=True)


if __name__ == "__main__":
    main()
