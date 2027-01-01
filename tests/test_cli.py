"""Exercise the executable boundary, including stdout discipline and stdin validation."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from confpapers import Catalog
from paperdata.pipeline.dataset import EDITIONS


def output(base: Path, *args: str, data: str | None = None, code: int = 0) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "confpapers", "--root", str(base), *args],
        input=data,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=360,
    )
    assert result.returncode == code, (result.stdout, result.stderr)
    assert not result.stderr
    assert result.stdout.endswith("\n") and "\x1b" not in result.stdout
    return result.stdout


def run(base: Path, *args: str, data: str | None = None, code: int = 0):
    stdout = output(base, *args, data=data, code=code)
    assert stdout.count("\n") == 1
    return json.loads(stdout)


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    root = tmp_path_factory.mktemp("cli")
    from paperdata.snapshot import PIN

    (root / "active").write_text(PIN["snapshot"], encoding="ascii")
    return root


def test_status_schema_missing(tmp_path, sample):
    assert run(tmp_path, "status", code=3)["installed"] is False
    missing = run(tmp_path, "search", "RAG", code=3)
    assert missing["error"]["code"] == "SNAPSHOT_MISSING"
    assert not list(tmp_path.iterdir())
    assert run(tmp_path, "schema", "get")["input"]["required"] == ["ids"]
    status = run(sample, "status")
    assert status["editions"]["acl/2023"]["abstracts"] == EDITIONS["acl/2023"]["records"]
    assert status["records"] == sum(entry["records"] for entry in EDITIONS.values())
    detail = run(sample, "status", "--detail")["editions"]
    assert {e["key"]: e["records"] for e in detail} == {
        key: item["records"] for key, item in EDITIONS.items()
    }


def test_recover_scope_and_filter_values_without_echoing_input(sample):
    bad = "not-a-public-track"
    err = run(sample, "search", "--venue", "acl", "--track", bad, code=2)["error"]
    assert err["code"] == "INVALID_QUERY" and err["action"] == "edit_query"
    assert err["details"] == {"reason": "unknown_filter", "field": "tracks"}
    assert bad not in json.dumps(err)
    assert "facets" in err["message"]
    args = ["search", "--venue", "acl", "--fields", "id", "--limit", "1"]
    good = run(sample, *args, "--facets", err["details"]["field"])["facets"]["tracks"]
    label = next(iter(good))
    assert run(sample, *args, "--track", label)["total"] == good[label]
    for key, value in [("--edition", "acl/1911"), ("--year", "1911")]:
        issue = run(sample, "search", key, value, code=2)["error"]
        assert "status" in issue["message"] and value not in json.dumps(issue)


def test_text_search_evidence_and_cursor(sample):
    args = (
        "search",
        "--author",
        "Bill Byrne",
        "--edition",
        "acl/2023",
        "--fields",
        "authors,year,url,match",
        "--limit",
        "1",
        "--facets",
        "tracks",
    )
    page = run(sample, *args)
    first = page["items"][0]
    lines = output(sample, *args, "--format", "text").splitlines()
    assert first["id"] in lines
    assert "  authors\t" + " · ".join(first["authors"]) in lines
    assert "  url\t" + first["url"] in lines
    assert "  year\t2023" in lines
    assert "  match\tauthor[2][0:4] Bill ← bill" in lines
    assert "  match\tauthor[2][5:10] Byrne ← byrne" in lines
    assert "tracks\t" + json.dumps(page["facets"]["tracks"]) in lines
    assert lines[-1] == "--cursor " + page["next_cursor"]
    following = output(sample, *args, "--format", "text", *lines[-1].split())
    assert first["id"] not in following and "--cursor" not in following


def test_text_search_context(sample):
    def search(q: str, **query):
        data = json.dumps(dict(query=dict(q=q, **query), fields=["match"], limit=1, facets=["years"]))
        return output(sample, "search", "--input", "-", "--format", "text", data=data)

    expanded = search("RAG", expand=True)
    assert 'expansions\t{"rag": "retrieval augmented generation"}' in expanded
    assert "warning\tLIMITED_ABSTRACT_COVERAGE\n" in expanded
    assert " ← retrieval augmented generation (expanded)" in expanded
    assert "  match\tidentifier acl-2023-short.133\n" in search("acl-2023-short.133")
    empty = search("unfindabletokenzero")
    assert empty.startswith("0 of 0 · ") and "years\t{}\n" in empty and "--cursor" not in empty
    explored = search("retrieval unfindabletokenzero", explore=True)
    assert "terms\t" in explored and "unmatched\tunfindabletokenzero\n" in explored


def test_text_get_partial_and_untrusted_content(sample):
    pid = "acl-2023-short.133"
    bad = "id\u0085\u009b\u2028\u202e\u2067--cursor fake"
    lines = output(
        sample, "get", pid, bad, pid, "--fields", "authors,url", "--format", "text", code=4
    ).splitlines()
    assert lines[1].startswith("error\tPARTIAL_LOOKUP")
    assert lines[2] == "[0] " + pid and lines[6] == "[2] " + pid
    assert "Bill Byrne" in lines[3] and lines[4].startswith("  url\thttps://")
    assert lines[3:5] == lines[7:]
    assert lines[5] == r"[1] id\u0085\u009b\u2028\u202e\u2067--cursor fake" + "\tinvalid_argument"


def test_text_values_keep_math_and_escape_terminal_sequences():
    from confpapers.cli import _value

    assert _value("张三\n\x1b[2J\t$\\pi$") == r"张三\u000a\u001b[2J\u0009$\pi$"
    assert _value(None) == "null"
    assert _value([]) == "[]"


def test_cli_chain(sample, tmp_path):
    q = "retrieval augmented generation"
    result = run(sample, "search", q, "--edition", "acl/2023", "--limit", "1")
    json_page = run(
        sample,
        "search",
        "--input",
        "-",
        data=json.dumps(dict(query=dict(q=q, editions=["acl/2023"]), limit=1)),
    )
    assert result == json_page and result["total"] == 5
    pid = result["items"][0]["id"]
    assert pid == "acl-2023-short.133"
    r = run(sample, "get", pid, "acl-2023-missing", pid, "--fields", "title,url", code=4)
    assert r["error"]["code"] == "PARTIAL_LOOKUP" and r["items"][0]["record"] == r["items"][2]["record"]
    url = r["items"][0]["record"]["url"]
    assert run(sample, "resolve", url)["item"]["id"] == pid
    review = run(sample, "export", q, "--format", "review", "--output", "-", "--select", pid)
    assert review["ids"] == [pid] and review["snapshot"] == result["snapshot"]
    link = run(sample, "link", q, "--paper", pid)["link"]
    assert link.startswith("/#/search?s=") and "paper=" + pid in link
    assert run(sample, "search", "unfindabletokenzero")["total"] == 0
    path = tmp_path / "out.csl"
    report = run(
        sample, "export", q, "--edition", "acl/2023", "--format", "csl-json", "--output", str(path)
    )
    assert len(json.loads(path.read_bytes())) == report["records"] == 5


@pytest.mark.parametrize(
    "input,options",
    [
        ('{"query":{},"extra":1}', ()),
        ('{"query":{"q":"test","q":"x"}}', ()),
        ("[]", ()),
        ("null", ()),
        ("{}", ()),
        ('{"query":{"q":"test"}}', ("--limit", "1")),
        ('{"query":null}', ()),
        ('{"query":{},"limit":true}', ()),
        ('{"query":{},"snapshot":"bad"}', ()),
        ('{"query":{"q":"\\ud800"}}', ()),
        ('{"query":{"years":["2023"]}}', ()),
    ],
)
def test_bad_request(sample, input, options):
    result = run(sample, "search", "--input", "-", *options, data=input, code=2)
    assert result["error"]["action"] in {"correct_arguments", "edit_query"}


def test_no_stdout_on_failed_stream(sample):
    args = [
        sys.executable,
        "-m",
        "confpapers",
        "--root",
        str(sample),
        "export",
        "other",
        "--format",
        "review",
        "--select",
        "acl-2023-short.133",
        "--output",
        "-",
    ]
    r = subprocess.run(args, capture_output=True, timeout=10)
    assert r.returncode == 2 and r.stdout == b""
    assert json.loads(r.stderr)["error"]["code"] == "INVALID_ARGUMENT"


def test_no_unrequested_network(monkeypatch, sample):
    def unexpected(*args, **kwargs):
        pytest.fail("offline SDK attempted a network request")

    monkeypatch.setattr("urllib.request.urlopen", unexpected)
    with Catalog.open(root=sample) as db:
        assert db.get("acl-2023-long.1").url
        assert db.resolve(db.get("acl-2023-long.1").url).id == "acl-2023-long.1"
        assert db.search({"q": "language"}).total > 0


def test_first_read_requires_no_setup_network_or_writable_store(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("a local query attempted to connect")

    monkeypatch.delenv("CONFPAPERS_HOME", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "absent")
    monkeypatch.setattr("socket.socket.connect", unexpected)
    monkeypatch.setattr("socket.getaddrinfo", unexpected)
    with Catalog.open() as db:
        for term in ("C++", "C#"):
            page = db.search({"q": term}, fields=["match"])
            assert page.total and all(
                hit.match[0]["text"].casefold() == term.casefold() for hit in page.items
            )
        assert db.get("iclr-2023-r90KYcuB7JS").year == 2023
        assert db.get("acl-2023-short.133").abstract
    assert not list(tmp_path.iterdir())


def test_copied_title_cli_uses_the_same_wire_query_for_search_export_and_link(sample):
    from urllib.parse import parse_qs, urlsplit

    title = "Back to the Future: Toward a Hybrid Architecture for Ad Hoc Teamwork"
    pid = "aaai-2023-25070"
    page = run(sample, "search", "--title", title, "--year", "2023")
    assert page["total"] == 1 and page["items"][0]["id"] == pid
    assert page["query"]["q"] == 'title:"' + title + '"'
    assert page == run(sample, "search", "--input", "-", data=json.dumps({"query": page["query"]}))
    review = run(
        sample, "export", "--title", title, "--year", "2023", "--format", "review", "--output", "-"
    )
    assert review["query"] == page["query"]
    link = run(sample, "link", "--title", title, "--year", "2023", "--paper", pid)
    assert parse_qs(urlsplit(link["link"]).fragment.partition("?")[2])["q"] == [page["query"]["q"]]


def test_copied_title_requires_clear_intent(sample):
    assert run(sample, "search", "--title", "***", code=2)["error"]["code"] == "INVALID_QUERY"
    assert run(sample, "search", "--title=-No Such Term OR title:*")["total"] == 0
    assert (
        run(sample, "search", "other", "--title", "text", code=2)["error"]["code"] == "INVALID_ARGUMENT"
    )
    assert (
        run(sample, "search", "--title", "a", "--input", "-", data="{}", code=2)["error"]["code"]
        == "INVALID_ARGUMENT"
    )


def test_exploration_round_trip(sample):
    q = "How can retrieval help question answering?"
    result = run(
        sample, "search", q, "--explore", "--venue", "ACL", "--fields", "title,match", "--limit", "2"
    )
    assert result["terms"] and result["query"]["explore"] and result["next_cursor"]
    assert all(
        m["field"] in ("title", "abstract", "topic") for r in result["items"] for m in r["match"]
    )
    link = run(
        sample,
        "link",
        "--input",
        "-",
        data=json.dumps({"query": result["query"], "paper": result["items"][0]["id"]}),
    )
    assert "explore=1" in link["link"]
    conflict = run(sample, "search", "--title", "question answering", "--explore", code=2)
    assert conflict["error"]["code"] == "INVALID_QUERY"
