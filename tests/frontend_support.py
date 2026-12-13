"""Browser regression checks for the static site. Start the local server first.

Install Playwright only in the test environment. The production site has no
dependency on this script or on Playwright.
"""

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import statistics
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = "http://127.0.0.1:8765/"
ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "assets/manifest.json").read_text(encoding="utf-8"))
ENTRY = max((item for item in MANIFEST["files"] if item["venue"] == MANIFEST["venues"][0]), key=lambda item: item["year"])
KEY = ENTRY["path"][7:-6]
SHARD_COUNT = ENTRY["papers"]
EDITION_COUNT = len(MANIFEST["files"])
ROWS = json.loads(gzip.decompress((ROOT / "assets/data" / (KEY + "." + ENTRY["hash"] + ".json.gz")).read_bytes()))

def fixture_context(browser, **options):
    from .fixture_support import FIXTURE_INIT_SCRIPT
    context = browser.new_context(**options)
    context.add_init_script(FIXTURE_INIT_SCRIPT)
    bridge = Path(__file__).resolve().with_name("fixture_bridge.js").read_text(
        encoding="utf-8"
    )
    context.route(
        "**/tests/fixture_bridge.js",
        lambda route: route.fulfill(
            status=200, content_type="application/javascript", body=bridge
        ),
    )
    return context

def validate_corpus():
    ids, citekeys = set(), set()
    count = 0
    duplicate_ids = duplicate_keys = 0
    malformed_ids = 0
    paper_id_pattern = re.compile(r"([a-z0-9]+)-(\d{4})-([A-Za-z0-9_-][A-Za-z0-9._-]*)")
    for item in MANIFEST["files"]:
        shard = ROOT / "assets/data" / (item["path"][7:-6] + "." + item["hash"] + ".json.gz")
        raw = shard.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == item["hash"]
        records = json.loads(gzip.decompress(raw))
        assert len(records) == item["papers"]
        for record in records:
            identifier = record[0]
            parsed_id = paper_id_pattern.fullmatch(identifier)
            malformed_ids += parsed_id is None or (parsed_id and (parsed_id.group(1), parsed_id.group(2)) != (Path(item["path"]).parts[-2], str(item["year"])))
            key = "p" + identifier.encode("utf-8").hex()
            duplicate_ids += identifier in ids
            duplicate_keys += key.lower() in citekeys
            ids.add(identifier)
            citekeys.add(key.lower())
            count += 1
    assert count == MANIFEST["totals"]["papers"]
    print(f"Corpus {count}: duplicate IDs {duplicate_ids}, duplicate citekeys {duplicate_keys}, malformed IDs {malformed_ids}", flush=True)
    assert not duplicate_ids and not duplicate_keys
    assert not malformed_ids


def open_site(page, url, suffix=""):
    page.goto(url + suffix)
    expect(page.locator("#start-load")).to_be_enabled(timeout=15_000)
    return page.locator("#results .card")


def submit(page, query):
    search = page.locator("#top-search")
    search.fill(query)
    search.press("Enter")


def wait_rows(page, count=20):
    expect(page.locator("#results .card")).to_have_count(count, timeout=15_000)
    expect(page.locator("#results")).not_to_have_attribute("aria-busy", "true")


def download(page, button):
    with page.expect_download() as event:
        button.click()
    result = event.value
    assert not result.failure()
    return result.suggested_filename, result.path().read_text(encoding="utf-8")
