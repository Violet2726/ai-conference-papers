"""Manual Chromium acceptance check for real browser zoom (not CSS scaling).

Run with ``python tests/native_zoom_layout.py`` from the repository root.
Evidence (screenshots and the run record) goes to ``$ACP_EVIDENCE_DIR``
when set, otherwise to a fresh directory under the system temp dir; it
must stay outside the worktree so a run never dirties the source.
"""

import hashlib
import importlib.metadata
import json
import os
import platform
import re
import subprocess
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import struct
from tempfile import TemporaryDirectory, gettempdir
from threading import Thread
from urllib.parse import unquote, urlsplit

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_ROOT = Path(os.environ.get("ACP_EVIDENCE_DIR") or Path(gettempdir()) / "acp-evidence")
CAPTURE_CORPUS_KEYS = ("icml/2025",)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass


def png_dimensions(path):
    with Path(path).open("rb") as screenshot:
        header = screenshot.read(24)
    assert header[:8] == b"\x89PNG\r\n\x1a\n", f"not a PNG: {path}"
    return {
        "width": struct.unpack(">I", header[16:20])[0],
        "height": struct.unpack(">I", header[20:24])[0],
    }


def git_bytes(*args):
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ).stdout


def worktree_identity():
    source_root = Path(os.fsdecode(git_bytes("rev-parse", "--show-toplevel").strip())).resolve()
    head = os.fsdecode(git_bytes("rev-parse", "HEAD").strip())
    status = git_bytes("status", "--porcelain=v1", "--untracked-files=all", "-z")
    tracked_diff = git_bytes("diff", "--binary", "HEAD", "--")
    untracked_paths = [
        path for path in git_bytes(
            "ls-files", "--others", "--exclude-standard", "-z",
        ).split(b"\0") if path
    ]
    digest = hashlib.sha256()
    digest.update(b"head\0" + head.encode("ascii") + b"\0")
    digest.update(b"status\0" + status + b"\0")
    digest.update(b"tracked-diff\0" + tracked_diff + b"\0")
    untracked = []
    for raw_path in sorted(untracked_paths):
        relative = os.fsdecode(raw_path)
        content = (source_root / relative).read_bytes()
        file_digest = hashlib.sha256(content).hexdigest()
        digest.update(b"untracked\0" + raw_path + b"\0" + content + b"\0")
        untracked.append({"path": relative, "sha256": file_digest})
    return {
        "canonical_root": str(source_root),
        "head": head,
        "dirty_diff_sha256": digest.hexdigest(),
        "untracked_files": untracked,
    }


def corpus_identity():
    """Fingerprint only the manifest, version marker, and capture's required shard."""
    manifest_path = ROOT / "assets" / "manifest.json"
    data_version_path = ROOT / "data-version.json"
    manifest_bytes = manifest_path.read_bytes()
    data_version_bytes = data_version_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    data_version = json.loads(data_version_bytes)
    assert data_version["revision"] == manifest["revision"], {
        "manifest_revision": manifest["revision"],
        "data_version_revision": data_version["revision"],
    }
    upstream_manifest_sha256 = data_version["manifest_sha256"]
    assert re.fullmatch(r"[0-9a-f]{64}", upstream_manifest_sha256), {
        "upstream_source_manifest_sha256": upstream_manifest_sha256,
    }
    runtime_manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()

    entries_by_key = {
        Path(entry["path"]).with_suffix("").as_posix().removeprefix("papers/"): entry
        for entry in manifest["files"]
    }
    loaded_shards = []
    for key in sorted(CAPTURE_CORPUS_KEYS):
        entry = entries_by_key[key]
        asset_path = Path("assets") / "data" / f"{key}.{entry['hash']}.json.gz"
        shard_bytes = (ROOT / asset_path).read_bytes()
        actual_shard_sha256 = hashlib.sha256(shard_bytes).hexdigest()
        assert len(shard_bytes) == entry["bytes_gz"], {
            "key": key,
            "manifest_bytes_gz": entry["bytes_gz"],
            "actual_bytes": len(shard_bytes),
        }
        assert actual_shard_sha256 == entry["hash"], {
            "key": key,
            "manifest_hash": entry["hash"],
            "actual_sha256": actual_shard_sha256,
        }
        loaded_shards.append({
            "key": key,
            "asset_path": asset_path.as_posix(),
            "paper_count": entry["papers"],
            "uncompressed_bytes": entry["bytes"],
            "compressed_bytes": entry["bytes_gz"],
            "manifest_file_hash": entry["hash"],
            "manifest_content_sha256": entry["sha256"],
            "actual_bytes": len(shard_bytes),
            "actual_sha256": actual_shard_sha256,
        })

    shard_digest = hashlib.sha256()
    for shard in loaded_shards:
        shard_digest.update(
            json.dumps(shard, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
        shard_digest.update(b"\n")

    return {
        "manifest": {
            "path": "assets/manifest.json",
            "sha256": runtime_manifest_sha256,
            "sha256_scope": "Exact bytes of the transformed local runtime manifest.",
            "revision": manifest["revision"],
            "shard_count": len(manifest["files"]),
            "paper_count": manifest["totals"]["papers"],
            "uncompressed_bytes": manifest["totals"]["bytes"],
            "compressed_bytes": manifest["totals"]["bytes_gz"],
        },
        "data_version": {
            "path": "data-version.json",
            "sha256": hashlib.sha256(data_version_bytes).hexdigest(),
            "revision": data_version["revision"],
            "upstream_source_manifest_sha256": upstream_manifest_sha256,
            "upstream_source_manifest_sha256_scope": (
                "SHA-256 of upstream data/manifest.json bytes; it is not "
                "comparable to the transformed local assets/manifest.json bytes."
            ),
        },
        "loaded_shards": {
            "count": len(loaded_shards),
            "compressed_bytes": sum(shard["actual_bytes"] for shard in loaded_shards),
            "deterministic_sha256": shard_digest.hexdigest(),
            "files": loaded_shards,
        },
    }


def reserve_evidence_dir(run_started):
    EVIDENCE_ROOT.mkdir(parents=True, exist_ok=True)
    run_name = (
        "acp-native-zoom-"
        f"{run_started.strftime('%Y%m%dT%H%M%S.%fZ')}-{os.getpid()}"
    )
    evidence_dir = EVIDENCE_ROOT / run_name
    evidence_dir.mkdir(exist_ok=False)
    if any(evidence_dir.iterdir()):
        raise RuntimeError(f"evidence directory was not clean: {evidence_dir}")
    if evidence_dir.resolve().is_relative_to(ROOT.resolve()):
        raise RuntimeError(f"evidence must be outside the source worktree: {evidence_dir}")
    return evidence_dir


def save_new_screenshot(page, path):
    if path.exists():
        raise FileExistsError(f"refusing to overwrite evidence screenshot: {path}")
    page.screenshot(path=str(path), full_page=False, scale="device")
    return png_dimensions(path)


def main():
    run_started = datetime.now(timezone.utc)
    source_identity = worktree_identity()
    assert Path(source_identity["canonical_root"]) == ROOT.resolve(), source_identity
    # Record the actual version in the evidence; requirements-dev.txt is
    # the pin, and a second hard-coded version here only drifted from it.
    playwright_version = importlib.metadata.version("playwright")
    corpus_before = corpus_identity()
    evidence_dir = reserve_evidence_dir(run_started)
    with TemporaryDirectory(prefix="acp-native-zoom-") as temporary:
        temporary = Path(temporary)
        extension = temporary / "extension"
        extension.mkdir()
        (extension / "manifest.json").write_text(
            json.dumps(
                {
                    "manifest_version": 3,
                    "name": "ACP native zoom fixture",
                    "version": "1.0.0",
                    "permissions": ["tabs"],
                    "background": {"service_worker": "background.js"},
                }
            ),
            encoding="utf-8",
        )
        (extension / "background.js").write_text(
            "chrome.tabs.onUpdated.addListener((id, info) => {"
            "if (info.status === 'complete') chrome.tabs.setZoom(id, 2);"
            "});",
            encoding="utf-8",
        )

        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), partial(QuietHandler, directory=str(ROOT))
        )
        server_thread = Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        context = None
        try:
            with sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    user_data_dir=str(temporary / "profile"),
                    headless=False,
                    viewport={"width": 1440, "height": 1000},
                    device_scale_factor=1,
                    args=[
                        f"--disable-extensions-except={extension}",
                        f"--load-extension={extension}",
                    ],
                )
                browser = context.browser
                assert browser is not None
                chromium_version = browser.version
                page = context.new_page()
                corpus_responses = []

                def record_corpus_response(response):
                    path = unquote(urlsplit(response.url).path).lstrip("/")
                    if path.startswith("assets/data/"):
                        corpus_responses.append(response)

                page.on("response", record_corpus_response)
                page.goto(
                    f"http://127.0.0.1:{server.server_address[1]}/",
                    wait_until="domcontentloaded",
                )
                page.wait_for_selector("#top-search")
                page.wait_for_function(
                    "devicePixelRatio >= 1.9 && innerWidth < 800"
                )

                workers = [
                    worker
                    for worker in context.service_workers
                    if worker.url.startswith("chrome-extension://")
                ]
                assert workers, "native-zoom extension service worker did not start"
                native_zoom = workers[0].evaluate(
                    """async () => {
                      const [tab] = await chrome.tabs.query({
                        active: true, currentWindow: true
                      });
                      return tab ? await chrome.tabs.getZoom(tab.id) : 0;
                    }"""
                )
                assert native_zoom == 2, f"expected true 200% zoom, got {native_zoom}"

                home = page.evaluate(
                    """() => {
                      const width = document.documentElement.clientWidth;
                      const viewport = {
                        innerWidth, innerHeight, devicePixelRatio
                      };
                      const links = [...document.querySelectorAll(
                        '.workspace-nav a[data-view]'
                      )].map((link) => {
                        const label = link.querySelector('span:nth-child(2)');
                        const rect = link.getBoundingClientRect();
                        return {
                          label: label.textContent.trim(),
                          left: rect.left, right: rect.right,
                          clientWidth: label.clientWidth,
                          scrollWidth: label.scrollWidth
                        };
                      });
                      return {
                        width, viewport, links,
                        documentLanguage: document.documentElement.lang,
                        userAgent: navigator.userAgent
                      };
                    }"""
                )
                assert len(home["links"]) == 3, home
                assert [link["label"] for link in home["links"]] == [
                    "论文检索", "会议浏览", "阅读清单",
                ], home
                assert home["documentLanguage"] == "zh-CN", home
                for link in home["links"]:
                    assert link["left"] >= 0 and link["right"] <= home["width"], link
                    assert link["scrollWidth"] <= link["clientWidth"] + 1, link
                home_screenshot_path = evidence_dir / "home-native-200.png"
                home_screenshot_pixels = save_new_screenshot(
                    page, home_screenshot_path,
                )
                assert home_screenshot_pixels == {
                    "width": round(
                        home["viewport"]["innerWidth"]
                        * home["viewport"]["devicePixelRatio"]
                    ),
                    "height": round(
                        home["viewport"]["innerHeight"]
                        * home["viewport"]["devicePixelRatio"]
                    ),
                }, home_screenshot_pixels

                page.goto(
                    f"http://127.0.0.1:{server.server_address[1]}"
                    "/?scope=icml%2F2025&q=ALEXR",
                    wait_until="domcontentloaded",
                )
                card = page.locator(
                    "#results .card[data-id='icml-2025-ZCgzSqZ7gD']"
                )
                card.wait_for(state="visible", timeout=120000)
                card.scroll_into_view_if_needed()
                page.evaluate(
                    """() => {
                      const card = document.querySelector(
                        "#results .card[data-id='icml-2025-ZCgzSqZ7gD']"
                      );
                      const headerBottom = document.querySelector(
                        '.topbar'
                      ).getBoundingClientRect().bottom;
                      const cardTop = card.getBoundingClientRect().top;
                      window.scrollBy(0, Math.max(0, cardTop - headerBottom - 12));
                    }"""
                )
                screenshot_path = evidence_dir / "search-card-native-200.png"
                screenshot_pixels = save_new_screenshot(page, screenshot_path)
                search_nav_fits = page.locator(
                    ".workspace-nav a[data-view]"
                ).evaluate_all(
                    """(links) => links.every((link) => {
                      const rect = link.getBoundingClientRect();
                      const label = link.querySelector('span:nth-child(2)');
                      return rect.left >= 0 &&
                        rect.right <= document.documentElement.clientWidth &&
                        label.scrollWidth <= label.clientWidth + 1;
                    })"""
                )
                assert search_nav_fits, "workspace tab is clipped in search view"
                search_card = page.evaluate(
                    """() => {
                      const card = document.querySelector(
                        "#results .card[data-id='icml-2025-ZCgzSqZ7gD']"
                      );
                      const viewport = {
                        width: document.documentElement.clientWidth,
                        height: document.documentElement.clientHeight
                      };
                      const rect = (element) => {
                        const box = element.getBoundingClientRect();
                        return {
                          left: box.left, right: box.right,
                          top: box.top, bottom: box.bottom
                        };
                      };
                      const title = card.querySelector('.paper-title');
                      const titleLink = title.querySelector('a');
                      const titleRange = document.createRange();
                      titleRange.selectNodeContents(titleLink);
                      const titleTextLines = [...titleRange.getClientRects()]
                        .map((line) => ({
                          left: line.left, right: line.right,
                          top: line.top, bottom: line.bottom
                      }));
                      const cardBox = card.getBoundingClientRect();
                      const hitAt = (x, y, element, container = null) => {
                        const withinViewport =
                          x >= 0 && x < document.documentElement.clientWidth &&
                          y >= 0 && y < document.documentElement.clientHeight;
                        const withinContainer = !container ||
                          (x >= container.left && x <= container.right &&
                            y >= container.top && y <= container.bottom);
                        const hit = withinViewport
                          ? document.elementFromPoint(x, y)
                          : null;
                        return {
                          x, y, withinViewport, withinContainer,
                          hit: hit?.tagName || null,
                          hitText: hit?.textContent?.trim().slice(0, 60) || "",
                          contains: !!hit && (hit === element || element.contains(hit))
                        };
                      };
                      const titlePaintPoints = titleTextLines.map((line) =>
                        hitAt(
                          (line.left + line.right) / 2,
                          (line.top + line.bottom) / 2,
                          titleLink, cardBox
                        )
                      );
                      const actions = [...card.querySelectorAll(
                        '.card-actions .row > *'
                      )].map((item) => {
                        const box = item.getBoundingClientRect();
                        const middleX = box.left + box.width / 2;
                        const middleY = box.top + box.height / 2;
                        const points = {
                          left: [box.left + 1, middleY],
                          right: [box.right - 1, middleY],
                          top: [middleX, box.top + 1],
                          bottom: [middleX, box.bottom - 1],
                          center: [middleX, middleY]
                        };
                        return {
                          label: item.textContent.trim() ||
                            item.getAttribute('aria-label'),
                          ...rect(item),
                          visibleAtPoints: Object.fromEntries(
                            Object.entries(points).map(([name, [x, y]]) => [
                              name, hitAt(x, y, item, cardBox)
                            ])
                          )
                        };
                      });
                      const authors = card.querySelector('.authors')
                        ?.textContent.trim().replace(/\\s+/g, ' ') || '';
                      const titleText = titleLink.textContent.trim()
                        .replace(/\\s+/g, ' ');
                      const dpr = devicePixelRatio;
                      return {
                        viewport: {
                          ...viewport,
                          innerWidth, innerHeight, devicePixelRatio: dpr
                        },
                        estimatedDeviceViewport: {
                          width: Math.round(innerWidth * dpr),
                          height: Math.round(innerHeight * dpr)
                        },
                        scrollY: scrollY,
                        query: {
                          input: document.querySelector('#top-search').value,
                          url: new URL(location.href).searchParams.get('q')
                        },
                        documentLanguage: document.documentElement.lang,
                        titleText,
                        titleLanguage: titleLink.closest("[lang]")?.lang || titleLink.lang,
                        authors,
                        venue: card.querySelector('.venue-tag')?.textContent.trim(),
                        abstractLanguage:
                          card.querySelector('.paper-abstract')?.lang || null,
                        headerBottom: document.querySelector('.topbar')
                          .getBoundingClientRect().bottom,
                        card: rect(card),
                        title: {
                          ...rect(title),
                          clientWidth: title.clientWidth,
                          scrollWidth: title.scrollWidth,
                          textLines: titleTextLines,
                          paintedTextLines: titlePaintPoints
                        },
                        actions
                      };
                    }"""
                )
                assert search_card["scrollY"] > 0, search_card
                assert search_card["query"] == {
                    "input": "ALEXR",
                    "url": "ALEXR",
                }, search_card
                assert search_card["documentLanguage"] == "zh-CN", search_card
                assert search_card["titleText"] == (
                    "A Near-Optimal Single-Loop Stochastic Algorithm for "
                    "Convex Finite-Sum Coupled Compositional Optimization"
                ), search_card
                assert search_card["titleLanguage"] == "en", search_card
                assert search_card["authors"] == "Bokun Wang, Tianbao Yang", search_card
                assert search_card["venue"] == "ICML · 2025", search_card
                assert search_card["abstractLanguage"] == "en", search_card
                assert search_card["card"]["left"] >= 0, search_card
                assert search_card["card"]["right"] <= search_card["viewport"]["width"], search_card
                assert search_card["card"]["top"] >= search_card["headerBottom"], search_card
                assert search_card["card"]["bottom"] <= search_card["viewport"]["height"], search_card
                assert search_card["title"]["left"] >= 0, search_card
                assert search_card["title"]["right"] <= search_card["viewport"]["width"], search_card
                assert search_card["title"]["top"] >= 0, search_card
                assert search_card["title"]["bottom"] <= search_card["viewport"]["height"], search_card
                assert search_card["actions"], search_card
                assert all(
                    point["withinViewport"] and point["withinContainer"] and point["contains"]
                    for point in search_card["title"]["paintedTextLines"]
                ), search_card
                assert all(
                    all(
                        point["withinViewport"] and point["contains"]
                        for point in action["visibleAtPoints"].values()
                    )
                    for action in search_card["actions"]
                ), search_card
                action_labels = [action["label"] for action in search_card["actions"]]
                assert any("展开摘要" in label for label in action_labels), search_card
                assert any("PDF" in label for label in action_labels), search_card
                assert any("收藏" in label for label in action_labels), search_card
                assert any("加入比较" in label for label in action_labels), search_card
                assert any("复制 RIS" in label for label in action_labels), search_card
                assert search_card["title"]["scrollWidth"] <= (
                    search_card["title"]["right"]
                    - search_card["title"]["left"]
                    + 1
                ), search_card
                assert all(
                    line["left"] >= search_card["title"]["left"] - 1
                    and line["right"] <= search_card["title"]["right"] + 1
                    and line["left"] >= search_card["card"]["left"]
                    and line["right"] <= search_card["card"]["right"]
                    and line["top"] >= 0
                    and line["bottom"] <= search_card["viewport"]["height"]
                    for line in search_card["title"]["textLines"]
                ), search_card
                # The first action row intentionally overhangs the card's
                # inner edge by .35rem so its padded label aligns with card
                # text; its hit target remains in the viewport.
                action_edge_bleed_css = 6
                assert all(
                    action["left"] >= search_card["card"]["left"] - action_edge_bleed_css
                    and action["right"] <= search_card["card"]["right"]
                    and action["top"] >= search_card["card"]["top"]
                    and action["bottom"] <= search_card["card"]["bottom"]
                    and action["left"] >= 0
                    and action["right"] <= search_card["viewport"]["width"]
                    and action["top"] >= 0
                    and action["bottom"] <= search_card["viewport"]["height"]
                    for action in search_card["actions"]
                ), search_card
                assert abs(page.evaluate("scrollY") - search_card["scrollY"]) < 1, search_card
                assert screenshot_pixels == search_card["estimatedDeviceViewport"], {
                    "screenshot": screenshot_pixels,
                    "viewport": search_card["estimatedDeviceViewport"],
                }
                card.locator(".paper-title a").click()
                page.locator("#modal").wait_for(state="visible")
                page.locator("#paper-title").wait_for(state="visible")
                reader_screenshot_path = evidence_dir / "reader-native-200.png"
                reader_screenshot_pixels = save_new_screenshot(
                    page, reader_screenshot_path,
                )
                reader = page.evaluate(
                    """() => {
                      const modal = document.querySelector('#modal');
                      const title = document.querySelector('#paper-title');
                      const actions = document.querySelector('.reader-actions');
                      const pdf = [...actions.querySelectorAll('a,button')]
                        .find((item) => item.textContent.includes('翻译 PDF'));
                      const titleRange = document.createRange();
                      titleRange.selectNodeContents(title);
                      const titleLines = [...titleRange.getClientRects()].map(
                        (line) => ({
                          left: line.left, right: line.right,
                          top: line.top, bottom: line.bottom
                        })
                      );
                      const rect = (element) => {
                        const box = element.getBoundingClientRect();
                        return {
                          left: box.left, right: box.right,
                          top: box.top, bottom: box.bottom
                        };
                      };
                      const hitAt = (x, y, element) => {
                        const withinViewport =
                          x >= 0 && x < document.documentElement.clientWidth &&
                          y >= 0 && y < document.documentElement.clientHeight;
                        const hit = withinViewport
                          ? document.elementFromPoint(x, y)
                          : null;
                        return {
                          x, y, withinViewport,
                          hit: hit?.tagName || null,
                          hitText: hit?.textContent?.trim().slice(0, 60) || "",
                          contains: !!hit && (hit === element || element.contains(hit))
                        };
                      };
                      const titlePaintPoints = titleLines.map((line) =>
                        hitAt(
                          (line.left + line.right) / 2,
                          (line.top + line.bottom) / 2,
                          title
                        )
                      );
                      const modalBox = rect(modal);
                      const titleBox = rect(title);
                      const actionBoxes = [...actions.querySelectorAll('a,button')]
                        .filter((item) => item.getClientRects().length &&
                          getComputedStyle(item).visibility !== 'hidden')
                        .map((item) => {
                          const box = item.getBoundingClientRect();
                          const middleX = box.left + box.width / 2;
                          const middleY = box.top + box.height / 2;
                          const points = {
                            left: [box.left + 1, middleY],
                            right: [box.right - 1, middleY],
                            top: [middleX, box.top + 1],
                            bottom: [middleX, box.bottom - 1],
                            center: [middleX, middleY]
                          };
                          return {
                          label: item.textContent.trim(),
                          ...rect(item),
                          clientWidth: item.clientWidth,
                          scrollWidth: item.scrollWidth,
                          visibleAtPoints: Object.fromEntries(
                            Object.entries(points).map(([name, [x, y]]) => [
                              name, hitAt(x, y, item)
                            ])
                          )
                        };
                        });
                      const authors = document.querySelector('#modal-body .authors')
                        ?.textContent.trim().replace(/\\s+/g, ' ') || '';
                      const titleText = title.textContent.trim()
                        .replace(/\\s+/g, ' ');
                      return {
                        viewport: {
                          width: document.documentElement.clientWidth,
                          height: document.documentElement.clientHeight,
                          innerWidth, innerHeight, devicePixelRatio
                        },
                        modal: {
                          ...modalBox,
                          clientWidth: modal.clientWidth,
                          scrollWidth: modal.scrollWidth
                        },
                        title: {
                          text: titleText,
                          language: title.lang,
                          ...titleBox,
                          clientWidth: title.clientWidth,
                          scrollWidth: title.scrollWidth,
                          lines: titleLines,
                          paintedTextLines: titlePaintPoints
                        },
                        documentLanguage: document.documentElement.lang,
                        authors,
                        venue: document.querySelector(
                          '#modal-body .venue-tag'
                        )?.textContent.trim(),
                        query: {
                          input: document.querySelector('#top-search').value,
                          url: new URL(location.href).searchParams.get('q')
                        },
                        actions: actionBoxes,
                        pdf: pdf ? {
                          ...rect(pdf),
                          paintedAtCenter: actionBoxes.find(
                            (item) => item.label.includes('翻译 PDF')
                          )?.visibleAtPoints.center.contains || false
                        } : null
                      };
                    }"""
                )
                assert reader["modal"]["scrollWidth"] <= reader["modal"]["clientWidth"] + 1, reader
                assert reader["documentLanguage"] == "zh-CN", reader
                assert reader["title"]["language"] == "en", reader
                assert reader["title"]["text"] == (
                    "A Near-Optimal Single-Loop Stochastic Algorithm for "
                    "Convex Finite-Sum Coupled Compositional Optimization"
                ), reader
                assert reader["authors"] == "Bokun Wang, Tianbao Yang", reader
                assert reader["venue"] == "ICML · 2025", reader
                assert reader["query"] == {"input": "ALEXR", "url": "ALEXR"}, reader
                assert reader_screenshot_pixels == {
                    "width": round(
                        reader["viewport"]["innerWidth"]
                        * reader["viewport"]["devicePixelRatio"]
                    ),
                    "height": round(
                        reader["viewport"]["innerHeight"]
                        * reader["viewport"]["devicePixelRatio"]
                    ),
                }, {
                    "screenshot": reader_screenshot_pixels,
                    "viewport": reader["viewport"],
                }
                assert reader["title"]["left"] >= reader["modal"]["left"], reader
                assert reader["title"]["right"] <= reader["modal"]["right"], reader
                assert reader["title"]["scrollWidth"] <= reader["title"]["clientWidth"] + 1, reader
                assert all(
                    line["left"] >= reader["title"]["left"] - 1
                    and line["right"] <= reader["title"]["right"] + 1
                    and line["left"] >= 0
                    and line["right"] <= reader["viewport"]["width"]
                    and line["top"] >= 0
                    and line["bottom"] <= reader["viewport"]["height"]
                    for line in reader["title"]["lines"]
                ), reader
                assert reader["title"]["paintedTextLines"], reader
                assert all(
                    point["withinViewport"] and point["contains"]
                    for point in reader["title"]["paintedTextLines"]
                ), reader
                assert reader["pdf"], reader
                assert reader["pdf"]["paintedAtCenter"], reader
                assert (
                    reader["pdf"]["left"] >= 0
                    and reader["pdf"]["right"] <= reader["viewport"]["width"]
                    and reader["pdf"]["top"] >= 0
                    and reader["pdf"]["bottom"] <= reader["viewport"]["height"]
                ), reader
                reader_action_labels = [action["label"] for action in reader["actions"]]
                for expected_label in ("收藏", "加入比较", "翻译 PDF", "论文主页"):
                    assert any(expected_label in label for label in reader_action_labels), reader
                for action in reader["actions"]:
                    assert action["left"] >= reader["modal"]["left"], action
                    assert action["right"] <= reader["modal"]["right"], action
                    assert action["left"] >= 0, action
                    assert action["right"] <= reader["viewport"]["width"], action
                    assert action["top"] >= 0, action
                    assert action["bottom"] <= reader["viewport"]["height"], action
                    assert action["scrollWidth"] <= action["clientWidth"] + 1, action
                    assert all(
                        point["withinViewport"] and point["contains"]
                        for point in action["visibleAtPoints"].values()
                    ), action

                expected_shard_paths = {
                    shard["asset_path"]
                    for shard in corpus_before["loaded_shards"]["files"]
                }
                responses_by_path = {}
                for response in corpus_responses:
                    path = unquote(urlsplit(response.url).path).lstrip("/")
                    responses_by_path.setdefault(path, []).append(response)
                assert set(responses_by_path) == expected_shard_paths, {
                    "expected_loaded_shards": sorted(expected_shard_paths),
                    "observed_corpus_response_paths": sorted(responses_by_path),
                }
                local_shards_by_path = {
                    shard["asset_path"]: shard
                    for shard in corpus_before["loaded_shards"]["files"]
                }
                browser_loaded_shards = []
                for path, responses in sorted(responses_by_path.items()):
                    local_shard = local_shards_by_path[path]
                    for response in responses:
                        assert response.status == 200, {
                            "asset_path": path,
                            "url": response.url,
                            "status": response.status,
                        }
                        response_body = response.body()
                        response_sha256 = hashlib.sha256(response_body).hexdigest()
                        assert len(response_body) == local_shard["actual_bytes"], {
                            "asset_path": path,
                            "response_bytes": len(response_body),
                            "local_bytes": local_shard["actual_bytes"],
                        }
                        assert response_sha256 == local_shard["actual_sha256"], {
                            "asset_path": path,
                            "response_sha256": response_sha256,
                            "local_sha256": local_shard["actual_sha256"],
                        }
                        assert response_sha256 == local_shard["manifest_file_hash"], {
                            "asset_path": path,
                            "response_sha256": response_sha256,
                            "manifest_hash": local_shard["manifest_file_hash"],
                        }
                        browser_loaded_shards.append({
                            "asset_path": path,
                            "url": response.url,
                            "http_status": response.status,
                            "response_body_bytes": len(response_body),
                            "response_body_sha256": response_sha256,
                            "matches_local_file": True,
                            "matches_manifest_hash": True,
                        })
                corpus_after = corpus_identity()
                assert corpus_after == corpus_before, {
                    "before": corpus_before,
                    "after": corpus_after,
                    "reason": "capture corpus files changed during native-zoom run",
                }

                print("PASS true Chromium 200% zoom keeps workspace labels visible")
                print("PASS search card and key actions are painted inside the viewport")
                print("PASS reader title and PDF action fit without horizontal scrolling")
                final_identity = worktree_identity()
                assert final_identity == source_identity, {
                    "before": source_identity,
                    "after": final_identity,
                    "reason": "source worktree changed during native-zoom capture",
                }
                artifacts = {}
                for name, path, pixels in (
                    ("home", home_screenshot_path, home_screenshot_pixels),
                    ("search", screenshot_path, screenshot_pixels),
                    ("reader", reader_screenshot_path, reader_screenshot_pixels),
                ):
                    artifacts[name] = {
                        "path": str(path),
                        "full_page": False,
                        "scale": "device",
                        "pixels": pixels,
                        "bytes": path.stat().st_size,
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    }
                expected_artifacts = {
                    home_screenshot_path.name,
                    screenshot_path.name,
                    reader_screenshot_path.name,
                }
                actual_artifacts = {path.name for path in evidence_dir.iterdir()}
                assert actual_artifacts == expected_artifacts, {
                    "expected": sorted(expected_artifacts),
                    "actual": sorted(actual_artifacts),
                }
                acceptance = {
                    "run": {
                        "started_utc": run_started.isoformat(timespec="microseconds"),
                        "completed_utc": datetime.now(timezone.utc).isoformat(
                            timespec="microseconds",
                        ),
                        "evidence_dir": str(evidence_dir.resolve()),
                        "artifact_directory_clean_at_start": True,
                        "screenshot_artifacts": artifacts,
                    },
                    "source": {
                        "before": source_identity,
                        "after": final_identity,
                        "unchanged_during_capture": True,
                    },
                    "corpus": {
                        "before": corpus_before,
                        "after": corpus_after,
                        "unchanged_during_capture": True,
                        "browser_loaded_shards": browser_loaded_shards,
                    },
                    "runtime": {
                        "python_version": platform.python_version(),
                        "python_full_version": sys.version,
                        "python_executable": sys.executable,
                        "playwright_python_package": playwright_version,
                        "chromium_version": chromium_version,
                        "user_agent": home["userAgent"],
                    },
                    "browser_zoom": native_zoom,
                    "device_scale_factor": 1,
                    "expected_paper": {
                        "title": search_card["titleText"],
                        "authors": search_card["authors"],
                        "venue": search_card["venue"],
                        "query": search_card["query"]["input"],
                        "ui_language": search_card["documentLanguage"],
                        "paper_language": search_card["titleLanguage"],
                    },
                    "capture_scope": {
                        "query_causality": (
                            "Confirms the URL and input query are ALEXR and that the "
                            "expected ICML 2025 paper card is present; does not "
                            "independently prove that query matching caused this result."
                        ),
                        "abstract_content": (
                            "Checks layout and language metadata only; does not validate "
                            "the full abstract text or its semantic completeness."
                        ),
                    },
                    "home_viewport_screenshot": artifacts["home"],
                    "search_viewport_css": search_card["viewport"],
                    "search_scroll_y_css": search_card["scrollY"],
                    "search_card_action_edge_bleed_allowance_css": action_edge_bleed_css,
                    "search_card": search_card,
                    "search_viewport_screenshot": artifacts["search"],
                    "reader_viewport_screenshot": artifacts["reader"],
                    "reader": reader,
                    "home": home,
                }
                acceptance_path = evidence_dir / "acceptance.json"
                if acceptance_path.exists():
                    raise FileExistsError(
                        f"refusing to overwrite acceptance report: {acceptance_path}",
                    )
                with acceptance_path.open("x", encoding="utf-8") as report:
                    json.dump(acceptance, report, ensure_ascii=False, indent=2)
                print(json.dumps(acceptance, ensure_ascii=False, indent=2))
                print(f"Evidence: {acceptance_path}")
                context.close()
                context = None
        finally:
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
            server.shutdown()
            server.server_close()
            server_thread.join(timeout=3)


if __name__ == "__main__":
    main()
