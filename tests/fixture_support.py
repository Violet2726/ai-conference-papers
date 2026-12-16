"""Deterministic browser checks for the research workflow."""
import argparse
import csv
import io
import json
import bibtexparser
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import sync_playwright, expect

URL = "http://127.0.0.1:8765/"
TITLES = [
    "Multi-Agent Debate for Researchers",
    "Multi methods for an agent in a debate",
    "Debate of an agent with multiple perspectives",
    "GPT-4 and Müller ﬁ",
    "多智能体 debate with $\\alpha$",
    "A Long Study of Multi-Agent Debate " + "for Research " * 14,
]
def row(index, title):
    return [f"neurips-2026-fixture{index}", "NeurIPS", 2026, title, ["Müller", "Li"],
            "An abstract " + "with research context " * 100 +
            ("Resource: https://github.com/ielab/FeB4RAG." if index == 0 else ""), "Main", None, None,
            "https://example.com/paper", None, None, None]
ROWS = [row(i, title) for i, title in enumerate(TITLES)]
ROWS[0][3] += " scope-sentinel"
OTHER = [["icml-2025-fixture", "ICML", 2025, "Multi-Agent Debate in Another Venue",
          ["Author"], "Abstract", "Main", None, None, "https://example.com", None, None, None]]
OTHER[0][3] += " scope-sentinel"
ACL_ROW = [["acl-2024-fixture", "ACL", 2024, "Kinetix Retrieval Augmented Generation for Search",
           ["Michael Matthews", "Michael Beukman", "Chris Lu", "Jakob Foerster"],
           "A retrieval augmented generation study. Category learning tests explicit prefixes.", "Long", None, None,
           "https://example.com/acl", None, None, None]]
RECOVERY_ROWS = [[f"neurips-2026-recovery{i}", "NeurIPS", 2026, f"Recovery Search Target {i:02}",
                  ["Müller", "Li"], f"Recovery fixture abstract {i:02}", "Main", None, None,
                  "https://example.com/recovery", None, None, None] for i in range(25)]
MANIFEST = {
    "updated": "fixture", "venues": ["NeurIPS", "ICML", "ACL"],
    "totals": {"papers": len(ROWS) + len(OTHER) + len(ACL_ROW), "bytes_gz": 6815744},
    "files": [{"path": "papers/neurips/2026.jsonl", "year": 2026,
               "venue": "NeurIPS", "papers": len(ROWS), "hash": "a" * 64, "bytes_gz": 5242880},
              {"path": "papers/icml/2025.jsonl", "year": 2025,
               "venue": "ICML", "papers": len(OTHER), "hash": "b" * 64, "bytes_gz": 1048576},
              {"path": "papers/acl/2024.jsonl", "year": 2024,
               "venue": "ACL", "papers": len(ACL_ROW), "hash": "c" * 64, "bytes_gz": 524288}],
}
MANIFEST["files"][0]["sources"] = [
    "https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json",
    "https://api.openalex.org/works?filter=doi%3A10.5555%2Ffirst",
    "https://api.openalex.org/works?filter=doi%3A10.5555%2Fsecond",
]
RECOVERY_MANIFEST = json.loads(json.dumps(MANIFEST))
RECOVERY_MANIFEST["files"][0]["papers"] += len(RECOVERY_ROWS)
RECOVERY_MANIFEST["totals"]["papers"] += len(RECOVERY_ROWS)

def shard(route):
    path = route.request.url
    route.fulfill(json=ROWS if "/neurips/" in path else ACL_ROW if "/acl/" in path else OTHER)


# The fixture bridge installs via dynamic import at the end of app.js,
# after the load event goto waits for. On a slow engine a wait predicate
# referencing bridge globals (batch, loaded, lastPage, ...) can run before
# the bridge exists and throw ReferenceError instead of polling (WebKit
# CI). Predeclare inert placeholders the bridge's configurable getters
# replace: every common readiness predicate is false, never an exception.
FIXTURE_INIT_SCRIPT = """
window.__ACP_FIXTURE__ = true;
for (const [name, value] of Object.entries({
  manifest: undefined, manifestLoading: true,
  batch: {}, loaded: new Set(), failedLoads: new Set(),
  lastPage: { total: 0, papers: [] }, successfulSearch: null,
})) Object.defineProperty(window, name, { configurable: true, value });
"""

def fixture_context(browser, **options):
    context = browser.new_context(**options)
    context.add_init_script(FIXTURE_INIT_SCRIPT)
    return context


def route_fixture(context, manifest=MANIFEST, rows=ROWS):
    context.route("**/assets/manifest.json", lambda route: route.fulfill(json=manifest))
    context.route("**/assets/data/**", lambda route: route.fulfill(
        json=rows if "/neurips/" in route.request.url else ACL_ROW if "/acl/" in route.request.url else OTHER))

# Shared deterministic records and route helpers for browser acceptance.
