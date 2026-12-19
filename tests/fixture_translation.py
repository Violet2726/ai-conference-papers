"""Browser checks for paper-linked translations and Services-session isolation."""

import csv
import io
import json
import tempfile
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect

from .fixture_support import fixture_context


def check_translation_session_isolation(browser, url):
    version = json.loads((Path(__file__).resolve().parents[1] / "data-version.json").read_text())
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    old_text_started = threading.Event()
    release_old_text = threading.Event()
    duplicate_text_started = threading.Event()
    release_duplicate_text = threading.Event()
    title_only_text_started = threading.Event()
    upload_started = threading.Event()
    release_upload = threading.Event()
    requests = []
    jobs = {}
    uploads = {}
    title_only_text_count = [0]
    recent_enabled = True
    papers = {
        "icml-2025-paper-a": {
            "id": "icml-2025-paper-a", "venue": "ICML", "year": 2025,
            "title": "Paper A", "authors": ["Author A"], "abstract": "Abstract for Paper A",
            "track": "Main", "topic": None, "presentation": "Poster",
            "url": "https://papers.example.test/paper-a", "pdf_url": "https://papers.example.test/paper-a.pdf",
        },
        "icml-2025-paper-b": {
            "id": "icml-2025-paper-b", "venue": "ICML", "year": 2025,
            "title": "Paper B", "authors": ["Author B"], "abstract": "Abstract for Paper B",
            "track": "Main", "topic": None, "presentation": "Poster",
            "url": "https://papers.example.test/paper-b", "pdf_url": "https://papers.example.test/paper-b.pdf",
        },
        "icml-2025-paper-c": {
            "id": "icml-2025-paper-c", "venue": "ICML", "year": 2025,
            "title": "Paper C", "authors": ["Author C"], "abstract": "Abstract for Paper C",
            "track": "Main", "topic": None, "presentation": "Poster",
            "url": "https://papers.example.test/paper-c", "pdf_url": "https://papers.example.test/paper-c.pdf",
        },
        "icml-2025-paper-title-only": {
            "id": "icml-2025-paper-title-only", "venue": "ICML", "year": 2025,
            "title": "Paper Without Abstract", "authors": ["Author D"], "abstract": "",
            "track": "Main", "topic": None, "presentation": "Poster",
            "url": "https://papers.example.test/paper-title-only",
            "pdf_url": "https://papers.example.test/paper-title-only.pdf",
        },
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        @property
        def client_id(self):
            return "client-one" if self.headers.get("Authorization") == "Bearer token-one" else "client-two"

        def _headers(self, status=200, content_type="application/json"):
            self.send_response(status)
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers",
                "Authorization, Content-Type, X-Filename, X-Upload-Idempotency-Key",
            )
            self.send_header("Access-Control-Max-Age", "600")
            if content_type:
                self.send_header("Content-Type", content_type)

        def _json(self, value, status=200):
            body = json.dumps(value).encode()
            self._headers(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass

        def do_OPTIONS(self):
            self._headers(204, None)
            self.end_headers()

        def do_GET(self):
            path = urlsplit(self.path).path
            requests.append((self.client_id, "GET", self.path, None))
            if path == "/v1/capabilities":
                self._json({
                    "service": {"ready": True, "database": True, "engine": True, "worker": True, "assets": True},
                    "translations": {"title_abstract": True, "full_pdf": True, "reasoning_effort_declaration": True,
                                     "reader_paper_context": True, "task_history_cursor": True},
                    "source_options": {"manifest_sha256": version["manifest_sha256"]},
                    "limits": {"max_pdf_bytes": 1024 * 1024, "artifact_retention_hours": 24},
                })
            elif path == "/readyz":
                self._json({"status": "ready"})
            elif path == "/v1/session":
                self._json({"client_id": self.client_id, "label": self.client_id})
            elif path == "/v1/translations":
                query = parse_qs(urlsplit(self.path).query)
                paper_id = query.get("paper_id", [None])[0]
                owned = [task for owner, task in jobs.values() if owner == self.client_id]
                if paper_id:
                    owned = [task for task in owned if paper_id in (
                        task["source"].get("paper_id"), task["source"].get("reader_paper_id"))]
                elif not recent_enabled:
                    owned = []
                self._json(owned[:int(query["limit"][0])])
            elif path.startswith("/v1/translations/") and "/artifacts/" in path:
                body = b"%PDF-1.4\nfixture artifact\n%%EOF\n"
                self._headers(200, "application/pdf")
                self.send_header("Content-Disposition", 'attachment; filename="fixture.pdf"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path.startswith("/v1/translations/"):
                task_id = path.rsplit("/", 1)[-1]
                stored = jobs.get(task_id)
                if stored and stored[0] == self.client_id:
                    self._json(stored[1])
                else:
                    self._json({"error": {"code": "TASK_NOT_FOUND", "message": "Not found"}}, 404)
            else:
                self._json({"error": {"code": "NOT_FOUND", "message": "Not found"}}, 404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            payload = json.loads(raw) if self.headers.get("Content-Type", "").startswith("application/json") else None
            requests.append((self.client_id, "POST", self.path, payload))
            if self.path == "/v1/translations/text":
                title = payload["title"]
                translated_title = f"Translated: {title}"
                if title == "Paper A":
                    old_text_started.set()
                    release_old_text.wait(10)
                elif title == "Paper C":
                    duplicate_text_started.set()
                    release_duplicate_text.wait(10)
                elif title == "Paper Without Abstract":
                    title_only_text_count[0] += 1
                    title_only_text_started.set()
                    translated_title = (
                        f"Translated title {title_only_text_count[0]}: {title}"
                    )
                self._json({
                    "title": translated_title,
                    "abstract": (
                        f"Translated abstract: {payload['abstract']}"
                        if payload["abstract"] else ""
                    ),
                    "usage": {"status": "complete", "model_requests": 1, "prompt_tokens": 8, "completion_tokens": 5},
                    "quality_checks": ["title_integrity", "abstract_integrity"],
                })
            elif self.path == "/v1/uploads":
                upload_started.set()
                release_upload.wait(10)
                upload_id = str(uuid4())
                uploads[upload_id] = unquote(self.headers.get("X-Filename", "paper.pdf"))
                self._json({
                    "upload_id": upload_id, "bytes": length, "file_name": uploads[upload_id],
                    "expires_at": (datetime.now(UTC) + timedelta(hours=24)).isoformat(),
                })
            elif self.path == "/v1/translations":
                source = payload["source"]
                if source["type"] == "paper":
                    paper = papers[source["paper_id"]]
                    task_source = {
                        "type": "paper", "paper_id": paper["id"], "title": paper["title"],
                        "venue": paper["venue"], "year": paper["year"],
                        "landing_page": paper["url"],
                    }
                else:
                    task_source = {"type": "upload", "file_name": uploads.get(source["upload_id"], "paper.pdf")}
                now = datetime.now(UTC)
                task_id = str(uuid4())
                task = {
                    "id": task_id, "status": "succeeded", "quality_status": "not_semantically_verified",
                    "pdf_validation_status": "passed", "quality_flags": [],
                    "created_at": now.isoformat(), "updated_at": now.isoformat(),
                    "expires_at": (now + timedelta(hours=24)).isoformat(),
                    "source_sha256": "a" * 64, "source_pages": 8,
                    "source": task_source, "provider": {"model": payload["provider"]["model"]},
                    "target_language": "zh-CN",
                    "requested_page_range": {"start": payload["start_page"], "end": payload["end_page"]} if "start_page" in payload else None,
                    "outputs": payload["outputs"], "available_outputs": payload["outputs"],
                    "progress": {"stage": "Completed", "percent": 100, "page": 2, "page_count": 2},
                    "usage": {"status": "complete", "model_requests": 2, "prompt_tokens": 200, "completion_tokens": 120, "estimated_cost_usd": 0.00008},
                    "metrics": {}, "error": None,
                }
                jobs[task_id] = (self.client_id, task)
                self._json(task, 202)
            else:
                self._json({"error": {"code": "NOT_FOUND", "message": "Not found"}}, 404)

        def do_DELETE(self):
            path = urlsplit(self.path).path
            requests.append((self.client_id, "DELETE", self.path, None))
            if path.startswith("/v1/translations/"):
                jobs.pop(path.rsplit("/", 1)[-1], None)
                self._headers(204, None)
                self.end_headers()
            elif path.startswith("/v1/uploads/"):
                uploads.pop(path.rsplit("/", 1)[-1], None)
                self._headers(204, None)
                self.end_headers()
            else:
                self._json({"error": {"code": "NOT_FOUND", "message": "Not found"}}, 404)

    class LocalServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    server = LocalServer(("127.0.0.1", 8000), Handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    context = fixture_context(browser, viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def open_paper(paper, target=page):
        target.evaluate("paper => openReader(paper.id, {from:'search', seed:paper, sync:false})", paper)
        expect(target.locator("#paper-title")).to_have_text(paper["title"])

    try:
        page.goto(url)
        page.locator("#translation-btn").click()
        page.locator("#services-url").fill("http://127.0.0.1:8000")
        page.locator("#services-token").fill("token-one")
        page.locator("#services-connect").click()
        expect(page.locator("#translation-workbench")).to_be_visible()
        page.locator("#provider-url").fill("https://model.example.test/v1")
        page.locator("#provider-model").fill("fixture-model")
        page.locator("#provider-key").fill("fixture-key-one")
        page.keyboard.press("Escape")
        # Two same-origin tabs may open the same paper and submit before
        # either translation returns. The per-paper Web Lock must serialize
        # the paid request and let the waiting tab reuse the committed entry.
        paper_c = papers["icml-2025-paper-c"]
        open_paper(paper_c)
        page.locator(".reader-translation-controls summary").click()
        page.locator("[data-summary-rights]").check()
        page.locator("[data-translate-summary]").click()
        assert duplicate_text_started.wait(5), "the first Paper C request did not reach Services"

        duplicate_tab = context.new_page()
        duplicate_tab.goto(url)
        duplicate_tab.locator("#translation-btn").click()
        duplicate_tab.locator("#services-url").fill("http://127.0.0.1:8000")
        duplicate_tab.locator("#services-token").fill("token-one")
        duplicate_tab.locator("#services-connect").click()
        expect(duplicate_tab.locator("#translation-workbench")).to_be_visible()
        duplicate_tab.locator("#provider-url").fill("https://model.example.test/v1")
        duplicate_tab.locator("#provider-model").fill("fixture-model")
        duplicate_tab.locator("#provider-key").fill("fixture-key-one")
        duplicate_tab.keyboard.press("Escape")
        open_paper(paper_c, duplicate_tab)
        duplicate_tab.locator(".reader-translation-controls summary").click()
        duplicate_tab.locator("[data-summary-rights]").check()
        duplicate_tab.locator("[data-translate-summary]").click()
        expect(duplicate_tab.locator("[data-summary-status]")).to_contain_text("正在翻译")
        release_duplicate_text.set()
        expect(page.locator("#paper-title-translation")).to_have_text("Translated: Paper C")
        expect(duplicate_tab.locator("#paper-title-translation")).to_have_text("Translated: Paper C")
        assert sum(
            request[2] == "/v1/translations/text" and request[3]["title"] == "Paper C"
            for request in requests
        ) == 1
        page.locator(".reader-translation-controls summary").click()
        page.locator("[data-summary-rights]").check()
        page.locator("[data-translate-summary]").click()
        expect(page.locator("[data-summary-status]")).to_contain_text("译文已保存到本机")
        assert sum(
            request[2] == "/v1/translations/text" and request[3]["title"] == "Paper C"
            for request in requests
        ) == 2, "the explicit 重新翻译 action should issue a fresh provider request"
        duplicate_tab.close()

        title_only_paper = papers["icml-2025-paper-title-only"]
        open_paper(title_only_paper)
        page.locator(".reader-translation-controls summary").click()
        page.locator("[data-summary-rights]").check()
        page.locator("[data-translate-summary]").click()
        expect(page.locator("#paper-title-translation")).to_have_text(
            "Translated title 1: Paper Without Abstract"
        )
        expect(page.locator("#reader-abstract-translation-text")).to_be_hidden()
        assert title_only_text_started.wait(5), "the first title-only request did not reach Services"
        assert sum(
            request[2] == "/v1/translations/text"
            and request[3]["title"] == "Paper Without Abstract"
            for request in requests
        ) == 1
        open_paper(papers["icml-2025-paper-b"])
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
        page.locator("#translation-btn").click()
        page.locator("#services-url").fill("http://127.0.0.1:8000")
        page.locator("#services-token").fill("token-one")
        page.locator("#services-connect").click()
        expect(page.locator("#translation-workbench")).to_be_visible()
        page.locator("#provider-url").fill("https://model.example.test/v1")
        page.locator("#provider-model").fill("fixture-model")
        page.locator("#provider-key").fill("fixture-key-one")
        page.keyboard.press("Escape")
        open_paper(title_only_paper)
        expect(page.locator("#paper-title-translation")).to_have_text(
            "Translated title 1: Paper Without Abstract"
        )
        title_only_button = page.locator("[data-translate-summary]")
        expect(title_only_button).to_have_text("重新翻译标题")
        expect(title_only_button).to_have_attribute("data-summary-force", "true")
        if not page.locator(".reader-translation-controls").evaluate("(node) => node.open"):
            page.locator(".reader-translation-controls summary").click()
        page.locator("[data-summary-rights]").check()
        title_only_text_started.clear()
        title_only_button.click()
        assert title_only_text_started.wait(5), \
            "the cached title-only translation did not start a new provider request"
        expect(page.locator("#paper-title-translation")).to_have_text(
            "Translated title 2: Paper Without Abstract"
        )
        assert sum(
            request[2] == "/v1/translations/text"
            and request[3]["title"] == "Paper Without Abstract"
            for request in requests
        ) == 2, "title-only retranslation must issue a fresh provider request"

        open_paper(papers["icml-2025-paper-a"])
        expect(page.locator("[data-translate-paper]")).to_be_visible()
        # Saving is the reader's primary action; translation (which needs a
        # self-deployed service) is secondary, and the summary-translation
        # consent controls stay behind a disclosure until asked for. That
        # disclosure sits beside the abstract heading, not after the full
        # source abstract where readers would have to scroll to discover it.
        expect(page.locator(".reader-actions .btn.primary")).to_have_attribute("data-list", papers["icml-2025-paper-a"]["id"])
        expect(page.locator("[data-translate-paper]")).not_to_have_class("btn primary")
        expect(page.locator("[data-summary-rights]")).to_be_hidden()
        controls = page.locator(".reader-translation-controls")
        assert controls.evaluate("(node) => node.closest('.reader-abstract-head') !== null")
        assert controls.bounding_box()["y"] < page.locator(".full-abstract").bounding_box()["y"]
        heading_box = page.locator("#abstract-title").bounding_box()
        disclosure_box = controls.bounding_box()
        assert (heading_box["y"] < disclosure_box["y"] + disclosure_box["height"]
                and disclosure_box["y"] < heading_box["y"] + heading_box["height"])
        page.locator(".reader-translation-controls summary").click()
        for width in (1440, 768, 390, 320):
            page.set_viewport_size({"width": width, "height": 900})
            box = controls.bounding_box()
            max_width = controls.evaluate("""(node) => {
              const parentWidth = node.parentElement.clientWidth;
              const pixels = getComputedStyle(node).maxWidth.match(/[0-9.]+px/);
              return Math.min(parentWidth, pixels ? parseFloat(pixels[0]) : parentWidth);
            }""")
            parent_width = controls.evaluate("(node) => node.parentElement.clientWidth")
            assert box["width"] <= max_width + 1, (width, box, max_width)
            assert box["width"] <= parent_width + 1, (width, box, parent_width)
        page.set_viewport_size({"width": 1440, "height": 900})
        expect(page.locator("[data-summary-rights]")).to_be_visible()
        expect(page.locator("#reader-translation-tasks-section")).to_be_hidden()
        summary_requests_before_consent = sum(
            request[2] == "/v1/translations/text" for request in requests)
        page.locator("[data-translate-summary]").click()
        expect(page.locator("[data-summary-status]")).to_contain_text("请先确认")
        assert not page.locator("[data-summary-rights]").is_checked()
        assert sum(request[2] == "/v1/translations/text" for request in requests) == summary_requests_before_consent
        page.locator("[data-summary-rights]").check()
        page.locator("[data-translate-summary]").click()
        assert old_text_started.wait(5), "the Paper A summary request did not reach Services"

        open_paper(papers["icml-2025-paper-b"])
        page.locator(".reader-translation-controls summary").click()
        page.locator("[data-summary-rights]").check()
        page.locator("[data-translate-summary]").click()
        expect(page.locator("#paper-title-translation")).to_have_text("Translated: Paper B")
        expect(page.locator("#reader-abstract-translation-text")).to_have_text("Translated abstract: Abstract for Paper B")
        expect(page.locator("[data-summary-status]")).to_be_visible()
        expect(page.locator("[data-summary-status]")).to_contain_text("译文已保存到本机")
        current_status = page.locator("[data-summary-status]").inner_text()
        page.evaluate("""(stale) => document.dispatchEvent(new CustomEvent(
          "acp:translation-summary-state", {detail: {
            ...stale, message:"旧论文版本的迟到状态", busy:true, error:true,
          }}))""", {
            "paperId": papers["icml-2025-paper-b"]["id"],
            "sourceTitle": "Paper B, corrected title",
            "sourceAbstract": papers["icml-2025-paper-b"]["abstract"],
        })
        expect(page.locator("[data-summary-status]")).to_have_text(current_status)
        expect(page.locator("[data-translate-summary]")).to_be_enabled()

        # A real second tab clearing the cache must remove the stale success
        # status and translated text, and invalidate Paper A's pending write.
        other_tab = context.new_page()
        other_tab.goto(url)
        other_tab.wait_for_function(
            "() => typeof window.manifest !== \"undefined\" && !window.manifestLoading")
        other_tab.evaluate("""() => localStorage.setItem(
          'acp-translation-summaries-v1', JSON.stringify({
            version:2, clear_id:'fixture-clear', items:[]}))""")
        expect(page.locator("[data-summary-status]")).to_be_hidden()
        expect(page.locator("#paper-title-translation")).to_be_hidden()
        expect(page.locator("#reader-abstract-translation-text")).to_be_hidden()
        other_tab.close()

        # The old Paper A operation must not repopulate the cleared cache.
        page.evaluate("""(paperId) => {
          window.__summaryClearRejected = false;
          document.addEventListener("acp:translation-summary-state", (event) => {
            if (event.detail?.paperId === paperId &&
                event.detail.message.includes("另一标签页清除")) {
              window.__summaryClearRejected = true;
            }
          });
        }""", papers["icml-2025-paper-a"]["id"])
        release_old_text.set()
        page.wait_for_function("() => window.__summaryClearRejected")
        expect(page.locator("#paper-title-translation")).to_be_hidden()
        page.wait_for_function("""() => {
          const cache = JSON.parse(localStorage.getItem('acp-translation-summaries-v1'));
          return cache.clear_id === 'fixture-clear' && cache.items.length === 0;
        }""")
        open_paper(papers["icml-2025-paper-a"])
        expect(page.locator("#paper-title-translation")).to_be_hidden()
        expect(page.locator("#reader-abstract-translation-text")).to_be_hidden()

        open_paper(papers["icml-2025-paper-b"])
        page.locator(".reader-translation-controls summary").click()
        page.locator("[data-summary-rights]").check()
        page.locator("[data-translate-summary]").click()
        expect(page.locator("#paper-title-translation")).to_have_text("Translated: Paper B")

        # Reopening another paper must leave B's translated text attached to B.
        expect(page.locator("#paper-title-translation")).to_have_text("Translated: Paper B")
        assert page.evaluate("""() => JSON.parse(
          localStorage.getItem('acp-translation-summaries-v1')).items
          .every((item) => item.paper_id !== 'icml-2025-paper-a')""")
        text_requests = [request for request in requests if request[2] == "/v1/translations/text"]
        assert [request[3]["title"] for request in text_requests] == [
            "Paper C", "Paper C", "Paper Without Abstract", "Paper Without Abstract",
            "Paper A", "Paper B", "Paper B",
        ]
        # Reasoning effort is a declared capability (default on, matching
        # the default model), never inferred from the model name.
        assert all(request[3]["provider"]["supports_reasoning_effort"] is True
                   for request in text_requests)
        cached = page.evaluate("localStorage.getItem('acp-translation-summaries-v1')")
        assert "fixture-key-one" not in cached and "api_key" not in cached
        open_paper(papers["icml-2025-paper-a"])
        page.locator("#modal-focus").click()
        expect(page.locator("#reader-abstract-translation-text")).to_be_hidden()
        expect(page.locator(".full-abstract")).to_be_visible()
        expect(page.locator("#paper-links-title").locator("xpath=..")).to_be_hidden()
        page.locator("#modal-focus").click()

        # Page-range translation returns to A's reader and remains attached to A when B is opened.
        page.locator("[data-translate-paper]").click()
        expect(page.locator("#translation-paper-context")).to_contain_text("Paper A")
        page.locator("#translation-page-range").check()
        page.locator("#translation-start-page").fill("1")
        page.locator("#translation-end-page").fill("2")
        page.locator("#translation-rights").check()
        page.locator("#translation-submit").click()
        expect(page.locator("#translation-dialog")).to_be_hidden()
        expect(page.locator("#reader-translation-tasks-section")).to_be_visible()
        task_card = page.locator("#reader-translation-tasks .translation-task")
        expect(task_card.locator("h4")).to_have_text("Paper A · 第 1–2 页")
        expect(task_card.locator(".translation-task-source")).to_contain_text("ICML · 2025")
        expect(task_card).to_contain_text("语义忠实度尚未验证")
        task_id = task_card.get_attribute("data-task")

        open_paper(papers["icml-2025-paper-b"])
        expect(page.locator("#reader-translation-tasks-section")).to_be_hidden()
        open_paper(papers["icml-2025-paper-a"])
        expect(page.locator("#reader-translation-tasks-section")).to_be_visible()
        expect(page.locator("#reader-translation-tasks [data-task]")).to_have_count(1)
        with page.expect_download() as download_info:
            page.locator(f"#reader-translation-tasks [data-task-download='{task_id}'][data-kind='bilingual']").click()
        download = download_info.value
        assert download.suggested_filename.startswith("ICML_2025_Paper_A_pp-1-2_")
        assert download.suggested_filename.endswith("_bilingual.pdf")

        # Recover A through filtered history even outside the recent window.
        recent_enabled = False
        reconnect_start = len(requests)
        page.locator("[data-translate-paper]").click()
        page.locator("#services-disconnect").click()
        expect(page.locator("#services-token")).to_have_value("")
        page.locator("#services-token").fill("token-one")
        page.locator("#services-connect").click()
        expect(page.locator("#translation-workbench")).to_be_visible()
        expect(page.locator("#reader-translation-tasks-section")).to_be_visible(timeout=5000)
        expect(page.locator("#reader-translation-tasks [data-task]")).to_have_count(1)
        assert any(parse_qs(urlsplit(path).query).get("paper_id") == ["icml-2025-paper-a"]
                   for _, method, path, _ in requests[reconnect_start:] if method == "GET")
        expect(page.locator("#reader-translation-tasks [data-task]")).to_have_attribute("data-task", task_id)

        # An upload in flight remains bound to its original Services identity.
        page.locator("#provider-url").fill("https://model.example.test/v1")
        page.locator("#provider-model").fill("fixture-model")
        page.locator("#provider-key").fill("fixture-key-one")
        page.get_by_text("请求限制与费用估算").click()
        page.locator("#provider-reasoning").uncheck()
        page.locator("#provider-check").click()
        for _ in range(50):
            if any(path == "/v1/providers/check" for _c, _m, path, _p in requests):
                break
            page.wait_for_timeout(100)
        check_requests = [r for r in requests if r[2] == "/v1/providers/check"]
        assert check_requests and \
            check_requests[-1][3]["provider"]["supports_reasoning_effort"] is False
        page.locator("#translation-source-upload").check()
        page.locator("#translation-file").set_input_files({
            "name": "paper.pdf",
            "mimeType": "application/pdf",
            "buffer": b"%PDF-1.4\nfixture PDF\n",
        })
        page.locator("#translation-rights").check()
        page.locator("#translation-submit").click()
        assert upload_started.wait(5), "the PDF upload did not reach the first client session"
        page.locator("#services-disconnect").click()
        expect(page.locator("#services-token")).to_have_value("")
        expect(page.locator("#provider-key")).to_have_value("")
        release_upload.set()

        page.locator("#services-token").fill("token-two")
        page.locator("#services-connect").click()
        expect(page.locator("#translation-workbench")).to_be_visible()
        page.locator("#translation-submit").click()
        expect(page.locator("#translation-task-error")).to_contain_text("原 Services 身份")
        assert not any(client == "client-two" and method == "POST" and path in {"/v1/uploads", "/v1/translations"}
                       for client, method, path, _payload in requests)

        # A stale record that cannot be pruned without Web Locks remains
        # user-clearable from Settings even though it no longer counts as a
        # current translation.
        context.add_init_script(
            "Object.defineProperty(navigator, 'locks', {configurable:true, value:undefined});"
        )
        page.evaluate("""() => localStorage.setItem(
          'acp-translation-summaries-v1', JSON.stringify({
            version:2, clear_id:'fixture-clear', items:[{
              paper_id:'icml-2025-paper-b',
              title_digest:'0000000000000000000000000000000000000000000000000000000000000000',
              abstract_digest:'1111111111111111111111111111111111111111111111111111111111111111',
              source_title:'Paper B, old title', title:'旧标题译文', abstract:'旧摘要译文',
              created_at:'2026-01-01T00:00:00.000Z',
            }],
          }))""")
        page.reload()
        open_paper(papers["icml-2025-paper-b"])
        page.keyboard.press("Escape")
        expect(page.locator("#modal")).to_be_hidden()
        page.locator("#settings-btn").click()
        expect(page.locator("#translation-cache-status")).to_contain_text("待核验")
        expect(page.locator("#settings-clear-translations")).to_be_enabled()
        page.locator("#settings-clear-translations").click()
        page.wait_for_function("""() => {
          const cache = JSON.parse(localStorage.getItem('acp-translation-summaries-v1'));
          return cache.items.length === 0;
        }""")
        expect(page.locator("#translation-cache-status")).to_have_text("本机摘要译文已清除。")
        assert not errors, errors
    finally:
        release_old_text.set()
        release_upload.set()
        context.close()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=3)


def check_translation_request_claims_clearable_after_reload(browser, url):
    """Orphaned paid-request claims stay visible and clearable after reload."""
    from .fixture_support import route_fixture

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    page.evaluate("""() => {
      localStorage.removeItem('acp-translation-summaries-v1');
      localStorage.setItem('acp-translation-summary-requests-v1', JSON.stringify({
        version: 1,
        items: [{
          request_key: 'abandoned-request',
          clear_id: 'abandoned-generation',
          paper_id: 'icml-2025-paper-a',
          title_digest: 'a'.repeat(64),
          abstract_digest: 'b'.repeat(64),
          created_at: '2026-12-19T00:00:00.000Z',
        }],
      }));
    }""")
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    page.locator("#settings-btn").click()
    expect(page.locator("#settings-dialog")).to_be_visible()
    expect(page.locator("#translation-cache-status")).to_contain_text("待核验")
    expect(page.locator("#settings-clear-translations")).to_be_enabled()
    page.locator("#settings-clear-translations").click()
    page.wait_for_function("""() => {
      const claims = JSON.parse(
        localStorage.getItem('acp-translation-summary-requests-v1') || 'null'
      );
      return claims?.version === 1 && claims.items.length === 0;
    }""")
    expect(page.locator("#translation-cache-status")).to_have_text("本机摘要译文已清除。")
    assert not errors, errors
    context.close()
    print("PASS orphaned summary request claims remain clearable after reload")


def check_short_corrupt_summary_cache_is_clearable(browser, url):
    """A short malformed cache must not strand its Settings clear action."""
    from .fixture_support import route_fixture

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    page.evaluate("""() => {
      localStorage.setItem('acp-translation-summaries-v1', 'x');
      localStorage.removeItem('acp-translation-summary-requests-v1');
    }""")
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    page.locator("#settings-btn").click()
    expect(page.locator("#translation-cache-status")).to_contain_text("待核验")
    expect(page.locator("#settings-clear-translations")).to_be_enabled()
    page.locator("#settings-clear-translations").click()
    page.wait_for_function("""() => {
      const cache = JSON.parse(localStorage.getItem('acp-translation-summaries-v1'));
      return cache.version === 2 && Array.isArray(cache.items) && cache.items.length === 0;
    }""")
    expect(page.locator("#translation-cache-status")).to_have_text("本机摘要译文已清除。")
    assert not errors, errors
    context.close()
    print("PASS short corrupt summary cache remains clearable")


def check_translation_request_claims_sync_while_settings_is_open(browser, url):
    """A claim added or cleared elsewhere updates already-open lazy Settings."""
    from .fixture_support import route_fixture

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    other_tab = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    page.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    assert not page.evaluate("""() => performance.getEntriesByType('resource')
      .some(({name}) => name.includes('/app/translation.js'))"""), (
        "the translation module should remain lazy before claim state arrives"
    )
    page.locator("#settings-btn").click()
    expect(page.locator("#settings-dialog")).to_be_visible()
    other_tab.goto(url)
    other_tab.wait_for_function("() => typeof manifest !== 'undefined' && !manifestLoading")
    other_tab.evaluate("""() => localStorage.setItem(
      'acp-translation-summary-requests-v1',
      JSON.stringify({
        version: 1,
        items: [{
          request_key: 'cross-tab-orphan',
          clear_id: 'cross-tab-generation',
          paper_id: 'icml-2025-paper-a',
          title_digest: 'c'.repeat(64),
          abstract_digest: 'd'.repeat(64),
          created_at: '2026-12-19T00:00:00.000Z',
        }],
      })
    )""")
    expect(page.locator("#translation-cache-status")).to_contain_text("待核验")
    expect(page.locator("#settings-clear-translations")).to_be_enabled()
    other_tab.evaluate("""() => localStorage.setItem(
      'acp-translation-summary-requests-v1',
      JSON.stringify({ version: 1, items: [] })
    )""")
    expect(page.locator("#translation-cache-status")).to_have_text("尚无本机摘要译文。")
    expect(page.locator("#settings-clear-translations")).to_be_disabled()
    assert not errors, errors
    context.close()
    print("PASS cross-tab request claims sync in already-open Settings")


def check_translation_connect_form(browser, url):
    """Enter in the connection fields connects; focus starts on the token."""
    from .fixture_support import route_fixture

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    attempts = []

    def refuse(route):
        attempts.append(route.request.url)
        route.abort()

    context.route("http://localhost:8000/**", refuse)
    page = context.new_page()
    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(url)
    page.locator("#translation-btn").click()
    expect(page.locator("#translation-dialog")).to_be_visible()
    expect(page.locator("#services-token")).to_be_focused()
    page.locator("#services-token").fill("fixture-token")
    page.locator("#services-token").press("Enter")
    expect(page.locator("#services-status")).to_contain_text("无法连接")
    assert attempts and attempts[0].endswith("/v1/capabilities"), attempts
    assert page.url == url, page.url
    # Empty token via Enter in the address field reports the missing token
    # instead of doing nothing.
    page.locator("#services-token").fill("")
    page.locator("#services-url").press("Enter")
    expect(page.locator("#services-status")).to_contain_text("请输入 Services 客户端令牌")
    assert not page_errors, page_errors
    context.close()
    print("PASS translation connect form: Enter connects, token focused first")


def check_translation_text_only_service(browser, url):
    """A service with its PDF engine down still connects for text translation.

    Capabilities report title_abstract=true / full_pdf=false; connection
    must succeed, the PDF section must say why it is unavailable and stay
    disabled, and provider check + title/abstract translation must work.
    """
    from .fixture_support import route_fixture

    version = json.loads((Path(__file__).resolve().parents[1] / "data-version.json").read_text())
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    seen = []

    def fulfill(route):
        request = route.request
        path = urlsplit(request.url).path
        seen.append((request.method, path))
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Content-Type": "application/json",
        }
        if request.method == "OPTIONS":
            route.fulfill(status=204, headers=headers)
            return
        payloads = {
            "/v1/capabilities": {
                "service": {"ready": False, "database": True, "engine": False,
                            "worker": True, "assets": False},
                "translations": {"title_abstract": True, "full_pdf": False},
                "source_options": {"manifest_sha256": version["manifest_sha256"]},
                "limits": {"max_pdf_bytes": 1024 * 1024, "artifact_retention_hours": 24},
            },
            "/v1/session": {"client_id": "text-only-client", "label": "text-only"},
            "/v1/translations": [],
            "/v1/providers/check": {
                "usage": {"status": "complete", "model_requests": 1,
                          "prompt_tokens": 8, "completion_tokens": 5},
            },
            "/v1/translations/text": {
                "title": "译后标题",
                "abstract": "译后摘要：多智能体辩论在错误相互独立时才有帮助。",
                "usage": {"status": "complete", "model_requests": 1,
                          "prompt_tokens": 8, "completion_tokens": 5},
                "quality_checks": ["protected_markers_verified"],
            },
        }
        assert path in payloads, f"unexpected service request {request.method} {path}"
        route.fulfill(status=200, headers=headers, body=json.dumps(payloads[path]))

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    context.route("http://127.0.0.1:8000/**", fulfill)
    # Seed the summary cache at its 500-paper bound: saving one more
    # translation must evict the oldest entry and say so, never silently
    # drop a paid-for translation (the old bound was 80, unannounced).
    seeded = {"version": 1, "items": [
        {"paper_id": f"seed-{index}", "source_digest": "a" * 64,
         "title": f"种子译文 {index}", "abstract": "种子摘要",
         "created_at": "2026-01-01T00:00:00.000Z"} for index in range(500)]}
    context.add_init_script(
        "localStorage.setItem('acp-translation-summaries-v1', "
        + json.dumps(json.dumps(seeded)) + ");")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    page.locator("#results .card [data-detail]").first.click()
    page.wait_for_function(
        "() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'"
    )
    page.locator("[data-translate-paper]").click()
    expect(page.locator("#translation-dialog")).to_be_visible()
    page.locator("#services-url").fill("http://127.0.0.1:8000")
    page.locator("#services-token").fill("fixture-token")
    page.locator("#services-connect").click()
    expect(page.locator("#translation-workbench")).to_be_visible()
    expect(page.locator("#services-status")).to_contain_text("PDF 翻译不可用")
    expect(page.locator("#translation-pdf-unavailable")).to_be_visible()
    expect(page.locator("#translation-submit")).to_be_disabled()
    expect(page.locator("#translation-source-upload")).to_be_disabled()
    expect(page.locator("#translation-paper-source")).to_contain_text("PDF 翻译当前不可用")
    assert ("GET", "/readyz") not in seen, seen

    page.locator("#provider-url").fill("https://model.example.test/v1")
    page.locator("#provider-model").fill("fixture-model")
    page.locator("#provider-key").fill("fixture-key")
    page.locator("#provider-check").click()
    expect(page.locator("#provider-status")).to_contain_text("模型可用")
    page.keyboard.press("Escape")
    expect(page.locator("#translation-dialog")).to_be_hidden()

    page.locator(".reader-translation-controls summary").click()
    page.locator("[data-summary-rights]").check()
    page.locator("[data-translate-summary]").click()
    expect(page.locator("#reader-abstract-translation-text")).to_be_visible()
    expect(page.locator("#reader-abstract-translation-text")).to_contain_text("译后摘要")
    expect(page.locator("#paper-title-translation")).to_contain_text("译后标题")
    assert ("POST", "/v1/translations/text") in seen, seen
    expect(page.locator("[data-summary-status]")).to_be_visible()
    expect(page.locator("[data-summary-status]")).to_contain_text("最早的 1 篇译文已被移除")
    cache_ids = page.evaluate(
        "() => JSON.parse(localStorage.getItem('acp-translation-summaries-v1')).items.map(i => i.paper_id)")
    assert len(cache_ids) == 500 and "seed-499" not in cache_ids and "seed-0" in cache_ids, cache_ids[:3]

    # The translation leads the abstract: Chinese by default, the switch
    # reaches the original and the complete bilingual blocks, and persists.
    expect(page.locator(".abstract-lang")).to_be_visible()
    expect(page.locator(".full-abstract")).to_be_hidden()
    page.locator("[name=abstract-lang][value=en]").check()
    expect(page.locator(".full-abstract")).to_be_visible()
    expect(page.locator("#reader-abstract-translation-text")).to_be_hidden()
    page.locator("[name=abstract-lang][value=both]").check()
    expect(page.locator(".bilingual-abstract")).to_be_visible()
    expect(page.locator(".full-abstract")).to_be_hidden()
    expect(page.locator("#reader-abstract-translation-text")).to_be_hidden()
    assert page.evaluate("localStorage.getItem('acp-abstract-lang-v1')") == "both"

    # The card behind the reader carries the Chinese title and 已译 mark.
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    card = page.locator("#results .card").first
    expect(card.locator(".card-title-translation")).to_have_text("译后标题")
    expect(card.locator(".translated-mark")).to_have_text("已译")

    # Reopening keeps the bilingual blocks; an untranslated paper shows no switch.
    card.locator("[data-detail]").click()
    expect(page.locator(".bilingual-abstract")).to_be_visible()
    expect(page.locator("#reader-abstract-translation-text")).to_be_hidden()
    expect(page.locator(".full-abstract")).to_be_hidden()
    page.keyboard.press("Escape")
    page.locator("#results .card").nth(1).locator("[data-detail]").click()
    page.wait_for_function(
        "() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'"
    )
    expect(page.locator(".abstract-lang")).to_be_hidden()
    expect(page.locator(".full-abstract")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()

    # The comparison is the same bilingual surface: it inherits the
    # reader's 对照 choice, the switch repaints in place and persists,
    # and its CSV carries the cached translation.
    page.locator("#results .card [data-compare]").first.click()
    page.locator("#results .card [data-compare]").nth(1).click()
    page.locator("#compare-open-btn").click()
    expect(page.locator("#compare-modal")).to_be_visible()
    expect(page.locator(".compare-abstract-lang")).to_be_visible()
    expect(page.locator("[name=compare-abstract-lang][value=both]")).to_be_checked()
    first_cell = page.locator(".compare-abstract").first
    expect(first_cell).to_contain_text("译后摘要")
    expect(first_cell).to_contain_text("An abstract")
    expect(page.locator(".compare-abstract").nth(1)).not_to_contain_text("译后摘要")
    page.locator("[name=compare-abstract-lang][value=zh]").check()
    expect(first_cell).to_contain_text("译后摘要")
    expect(first_cell).not_to_contain_text("An abstract")
    assert page.evaluate("localStorage.getItem('acp-abstract-lang-v1')") == "zh"
    page.locator("[name=compare-abstract-lang][value=en]").check()
    expect(first_cell).to_contain_text("An abstract")
    expect(first_cell).not_to_contain_text("译后摘要")
    with page.expect_download() as result:
        page.locator("#compare-export").click()
    compare_csv = result.value.path().read_text(encoding="utf-8")
    assert "中文标题" in compare_csv and "译后标题" in compare_csv, compare_csv[:400]
    assert "中文摘要" in compare_csv and "译后摘要" in compare_csv, compare_csv[:400]
    page.keyboard.press("Escape")
    expect(page.locator("#compare-modal")).to_be_hidden()

    # Reading-list exports carry the translation in md/csv/json fields;
    # BibTeX stays the published record.
    page.locator("#results .card [data-list]").first.click()
    page.evaluate("() => document.querySelector('[data-view=\"list\"]').click()")
    expect(page.locator("#export-list-btn")).to_be_visible()
    page.locator("#export-list-btn").click()
    expect(page.locator("#export-description")).to_contain_text("中文标题与摘要")

    def list_download(kind):
        page.locator("#export-kind").select_option(kind)
        with page.expect_download() as download:
            page.locator("#export-download").click()
        text = download.value.path().read_text(encoding="utf-8")
        page.locator("#export-list-btn").click()
        return text

    md = list_download("md")
    assert "- 中文标题：译后标题" in md and "**中文摘要**" in md and "译后摘要" in md, md[:600]
    payload = json.loads(list_download("json"))
    assert payload[0]["title_zh"] == "译后标题" and "译后摘要" in payload[0]["abstract_zh"], payload
    csv_rows = list(csv.DictReader(io.StringIO(list_download("csv"))))
    assert csv_rows[0]["title_zh"] == "译后标题" and "译后摘要" in csv_rows[0]["abstract_zh"], csv_rows
    bib = list_download("bib")
    assert "译后标题" not in bib and "译后摘要" not in bib, bib[:600]
    page.keyboard.press("Escape")

    # Translations are reading/display content only: the list summary counts
    # them and history labels them in Chinese, but no translated-only filter
    # exists and a Chinese query does not match the cached translation.
    page.evaluate("() => document.querySelector('[data-view=\"search\"]').click()")
    page.locator("#results .card [data-list]").nth(1).click()
    page.evaluate("() => document.querySelector('[data-view=\"list\"]').click()")
    expect(page.locator("#reading-list .card")).to_have_count(2)
    expect(page.locator("#reading-summary")).to_contain_text("已译 1 篇")
    assert page.locator("#list-translated").count() == 0
    page.locator("#list-filter-input").fill("译后标题")
    page.wait_for_function("() => document.querySelectorAll('#reading-list .card').length === 0")
    page.locator("#list-filter-input").fill("")
    expect(page.locator("#reading-list .card")).to_have_count(2)

    page.evaluate("() => document.querySelector('[data-view=\"search\"]').click()")
    assert page.locator("#f-translated").count() == 0
    page.locator("#top-search").fill("错误相互独立")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => lastPage.total === 0")
    page.locator("#top-search").fill("")
    page.locator("#top-search").press("Enter")
    page.wait_for_function("() => lastPage.total > 1")
    page.locator("#search-history").click()
    expect(page.locator("#search-dropdown")).to_contain_text("译后标题")
    page.keyboard.press("Escape")

    # Clearing translations withdraws the display surfaces.
    page.locator("#settings-btn").click()
    page.locator("#settings-clear-translations").click()
    page.keyboard.press("Escape")
    expect(page.locator("#results .card .card-title-translation")).to_have_count(0)
    assert not errors, errors
    context.close()
    print("PASS text-only service connects; PDF disabled with reason; summary translates")


def check_translation_revalidates_catalog_before_reuse(browser, url):
    """A just-published shard revision blocks reuse/paid work on a stale loaded row."""
    from .fixture_support import MANIFEST, ROWS, route_fixture

    version = json.loads((Path(__file__).resolve().parents[1] / "data-version.json").read_text())
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    manifest_state = {
        "changed": False,
        "requests": 0,
        "translation_posts": [],
    }
    current_manifest = json.loads(json.dumps(MANIFEST))
    revised_manifest = json.loads(json.dumps(MANIFEST))
    revised_manifest["files"][0]["hash"] = "d" * 64
    revised_manifest["updated"] = "fixture revision with changed source"

    def serve_manifest(route):
        manifest_state["requests"] += 1
        route.fulfill(
            json=revised_manifest if manifest_state["changed"] else current_manifest
        )

    def serve_service(route):
        request = route.request
        path = urlsplit(request.url).path
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Content-Type": "application/json",
        }
        if request.method == "OPTIONS":
            route.fulfill(status=204, headers=headers)
            return
        payloads = {
            "/v1/capabilities": {
                "service": {"ready": True, "database": True, "engine": True,
                            "worker": True, "assets": True},
                "translations": {"title_abstract": True, "full_pdf": True},
                "source_options": {"manifest_sha256": version["manifest_sha256"]},
                "limits": {"max_pdf_bytes": 1024 * 1024, "artifact_retention_hours": 24},
            },
            "/readyz": {"status": "ready"},
            "/v1/session": {"client_id": "catalog-freshness-client", "label": "catalog-freshness"},
            "/v1/translations": [],
            "/v1/providers/check": {
                "usage": {"status": "complete", "model_requests": 1,
                          "prompt_tokens": 8, "completion_tokens": 5},
            },
        }
        if path == "/v1/translations/text":
            manifest_state["translation_posts"].append(request.post_data_json)
            route.fulfill(
                status=200,
                headers=headers,
                body=json.dumps({
                    "title": "译后标题",
                    "abstract": "译后摘要",
                    "usage": {"status": "complete", "model_requests": 1,
                              "prompt_tokens": 8, "completion_tokens": 5},
                }),
            )
            return
        assert path in payloads, f"unexpected service request {request.method} {path}"
        route.fulfill(status=200, headers=headers, body=json.dumps(payloads[path]))

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    # This route is registered last and therefore supersedes the static
    # fixture route while preserving the actual app and worker code.
    context.route("**/assets/manifest.json", serve_manifest)
    context.route("http://127.0.0.1:8000/**", serve_service)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        page.goto(url + "?scope=neurips%2F2026")
        page.wait_for_function(
            "() => !batch && loaded.has('neurips/2026') && lastPage.total > 0"
        )
        paper_id = page.locator("#results .card").first.get_attribute("data-id")
        paper_card = page.locator(f"#results .card[data-id='{paper_id}']")
        paper_card.locator("[data-detail]").click()
        expect(page.locator("#paper-title")).not_to_have_text("正在打开论文…")
        page.locator("[data-translate-paper]").click()
        page.locator("#services-url").fill("http://127.0.0.1:8000")
        page.locator("#services-token").fill("fixture-token")
        page.locator("#services-connect").click()
        expect(page.locator("#translation-workbench")).to_be_visible()
        page.locator("#provider-url").fill("https://model.example.test/v1")
        page.locator("#provider-model").fill("fixture-model")
        page.locator("#provider-key").fill("fixture-key")
        page.locator("#provider-check").click()
        expect(page.locator("#provider-status")).to_contain_text("模型可用")
        page.keyboard.press("Escape")
        page.locator(".reader-translation-controls summary").click()
        page.locator("[data-summary-rights]").check()
        page.locator("[data-translate-summary]").click()
        expect(page.locator("#paper-title-translation")).to_contain_text("译后标题")
        assert len(manifest_state["translation_posts"]) == 1

        # The directory is still inside its ordinary 30-minute freshness
        # window. Reopening a paper with a cached translation must force a
        # shared manifest check and withdraw the old display if its shard hash
        # changed, before the explicit paid action can reuse it.
        page.keyboard.press("Escape")
        expect(page.locator("#modal")).to_be_hidden()
        page.wait_for_function("() => !location.hash")
        manifest_state["changed"] = True
        paper_card.locator("[data-detail]").click()
        expect(page.locator("#paper-title")).to_have_text(paper_card.locator(".paper-title").inner_text())
        page.wait_for_function("() => !loaded.has('neurips/2026')")
        expect(page.locator("#paper-title-translation")).to_be_hidden()
        expect(page.locator(".reader-abstract")).to_have_attribute("data-translated", "false")
        expect(paper_card.locator(".translated-mark")).to_have_count(0)

        controls = page.locator(".reader-translation-controls")
        if not controls.evaluate("(details) => details.open"):
            controls.locator("summary").click()
        page.locator("[data-summary-rights]").check()
        page.locator("[data-translate-summary]").click()
        expect(page.locator("[data-summary-status]")).to_contain_text("未提交翻译")
        assert len(manifest_state["translation_posts"]) == 1, manifest_state
        assert manifest_state["requests"] >= 5, manifest_state["requests"]
        assert not errors, errors
    finally:
        context.close()
    print("PASS fresh catalog revision prevents stale translation reuse or spending")


def check_catalog_freshness_validation_is_shared(browser, url):
    """Concurrent cached-card checks share one forced manifest request."""
    from .fixture_support import MANIFEST, route_fixture

    state = {"manifest_requests": 0}

    def serve_manifest(route):
        state["manifest_requests"] += 1
        route.fulfill(json=MANIFEST)

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    context.route("**/assets/manifest.json", serve_manifest)
    page = context.new_page()
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function(
        "() => !batch && loaded.has('neurips/2026') && lastPage.papers.length > 1"
    )
    assert state["manifest_requests"] == 1

    resolved = page.evaluate("""async () => Promise.all(
      lastPage.papers.map((paper) =>
        resolvePaperForTranslation(paper, {fresh:true}))
    )""")
    assert all(result["status"] == "current" for result in resolved), resolved
    assert state["manifest_requests"] == 2, (
        "one forced manifest request should serve every concurrent card lookup",
        state["manifest_requests"],
    )
    context.close()
    print("PASS cached-card freshness checks share one manifest request")


def check_translation_paper_source_default(browser, url):
    """Opening translation from a paper selects the paper source on connect.

    Before connecting, the paper source is disabled (data versions cannot be
    compared yet) and the message must say connecting enables it, not claim
    a version mismatch. Connecting applies the intent the user came with;
    a manual switch to upload survives reconnect, and reopening from the
    reader restores the paper source.
    """
    from .fixture_support import ROWS, route_fixture

    version = json.loads((Path(__file__).resolve().parents[1] / "data-version.json").read_text())
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    rows = json.loads(json.dumps(ROWS))
    for row in rows:
        row[10] = f"https://papers.example.test/{row[0]}.pdf"

    def fulfill(route):
        path = urlsplit(route.request.url).path
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Content-Type": "application/json",
        }
        if route.request.method == "OPTIONS":
            route.fulfill(status=204, headers=headers)
            return
        payloads = {
            "/v1/capabilities": {
                "service": {"ready": True, "database": True, "engine": True,
                            "worker": True, "assets": True},
                "translations": {"title_abstract": True, "full_pdf": True},
                "source_options": {"manifest_sha256": version["manifest_sha256"]},
                "limits": {"max_pdf_bytes": 1024 * 1024, "artifact_retention_hours": 24},
            },
            "/readyz": {"status": "ready"},
            "/v1/session": {"client_id": "paper-source-client", "label": "paper-source"},
            "/v1/translations": [],
        }
        assert path in payloads, f"unexpected service request {route.request.method} {path}"
        route.fulfill(status=200, headers=headers, body=json.dumps(payloads[path]))

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context, rows=rows)
    context.route("http://127.0.0.1:8000/**", fulfill)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 0")
    page.locator("#results .card [data-detail]").first.click()
    page.wait_for_function(
        "() => document.querySelector('#paper-title')?.textContent !== '正在打开论文…'"
    )
    page.locator("[data-translate-paper]").click()
    expect(page.locator("#translation-dialog")).to_be_visible()
    expect(page.locator("#translation-source-paper")).to_be_disabled()
    expect(page.locator("#translation-paper-source")).to_contain_text("连接 Services 后")
    page.locator("#services-url").fill("http://127.0.0.1:8000")
    page.locator("#services-token").fill("fixture-token")
    page.locator("#services-connect").click()
    expect(page.locator("#translation-workbench")).to_be_visible()
    expect(page.locator("#translation-source-paper")).to_be_checked()
    expect(page.locator("#translation-source-upload")).not_to_be_checked()
    expect(page.locator("#translation-file")).to_be_disabled()
    expect(page.locator("#translation-paper-source")).to_contain_text("将下载当前论文")

    # A manual switch to upload is the user's choice: reconnect keeps it.
    page.locator("#translation-source-upload").check()
    expect(page.locator("#translation-file")).to_be_enabled()
    page.locator("#services-connection-summary").click()
    page.locator("#services-disconnect").click()
    expect(page.locator("#translation-workbench")).to_be_hidden()
    page.locator("#services-token").fill("fixture-token")
    page.locator("#services-connect").click()
    expect(page.locator("#translation-workbench")).to_be_visible()
    expect(page.locator("#translation-source-upload")).to_be_checked()
    expect(page.locator("#translation-source-paper")).not_to_be_checked()

    # Reopening from the reader restores the paper source intent.
    page.keyboard.press("Escape")
    expect(page.locator("#translation-dialog")).to_be_hidden()
    page.locator("[data-translate-paper]").click()
    expect(page.locator("#translation-dialog")).to_be_visible()
    expect(page.locator("#translation-source-paper")).to_be_checked()
    assert not errors, errors
    context.close()
    print("PASS paper source selected on connect; manual upload choice kept")


def check_translation_task_presentation(browser, url):
    """Task progress and errors speak the interface language.

    Services forwards BabelDOC's English stage names and English error
    messages. The task list must show Chinese stage/error text (keeping the
    error code), never a raw stage string, and never "第 0 / N 页" while the
    engine has not reached a page yet.
    """
    from .fixture_support import route_fixture

    version = json.loads((Path(__file__).resolve().parents[1] / "data-version.json").read_text())
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    now = datetime.now(UTC)

    def task(task_id, status, stage, percent, page_no, error=None, minutes_ago=0):
        stamp = (now - timedelta(minutes=minutes_ago)).isoformat()
        return {
            "id": task_id, "status": status,
            "pdf_validation_status": "pending", "quality_flags": [],
            "created_at": stamp, "updated_at": stamp,
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_sha256": "b" * 64, "source_pages": 2,
            "source": {"type": "upload", "file_name": f"{task_id}.pdf"},
            "provider": {"model": "fixture-model"}, "target_language": "zh-CN",
            "requested_page_range": None, "outputs": ["bilingual", "monolingual"],
            "progress": {"stage": stage, "percent": percent,
                         "page": page_no, "page_count": 2},
            "usage": {"status": "complete", "model_requests": 3,
                      "prompt_tokens": 10, "completion_tokens": 5},
            "metrics": {}, "error": error,
        }

    tasks = [
        task("running-task", "running", "Parse Page Layout", 12, None),
        task("failed-task", "failed", "Translate Paragraphs", 40, 1,
             {"code": "TRANSLATION_COVERAGE_FAILED",
              "message": "One or more readable paper paragraphs were not translated completely."},
             minutes_ago=5),
        task("unknown-stage-task", "running", "Some Future Engine Stage", 3, None,
             minutes_ago=10),
    ]

    def fulfill(route):
        request = route.request
        path = urlsplit(request.url).path
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Content-Type": "application/json",
        }
        if request.method == "OPTIONS":
            route.fulfill(status=204, headers=headers)
            return
        payloads = {
            "/v1/capabilities": {
                "service": {"ready": True, "database": True, "engine": True,
                            "worker": True, "assets": True},
                "translations": {"title_abstract": True, "full_pdf": True},
                "source_options": {"manifest_sha256": version["manifest_sha256"]},
                "limits": {"max_pdf_bytes": 1024 * 1024, "artifact_retention_hours": 24},
            },
            "/readyz": {"status": "ready"},
            "/v1/session": {"client_id": "presentation-client", "label": "presentation"},
            "/v1/translations": tasks,
        }
        if path.startswith("/v1/translations/"):
            task_id = path.rsplit("/", 1)[-1]
            payload = next(item for item in tasks if item["id"] == task_id)
        else:
            assert path in payloads, f"unexpected service request {request.method} {path}"
            payload = payloads[path]
        route.fulfill(status=200, headers=headers, body=json.dumps(payload))

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    context.route("http://127.0.0.1:8000/**", fulfill)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    page.locator("#translation-btn").click()
    page.locator("#services-url").fill("http://127.0.0.1:8000")
    page.locator("#services-token").fill("fixture-token")
    page.locator("#services-connect").click()
    expect(page.locator("#translation-workbench")).to_be_visible()
    expect(page.locator("#translation-tasks .translation-task")).to_have_count(3)

    running = page.locator("[data-task='running-task']")
    expect(running).to_contain_text("正在分析页面版式")
    expect(running).to_contain_text("12%")
    assert "Parse Page Layout" not in running.inner_text()
    assert "第 0" not in running.inner_text()

    failed = page.locator("[data-task='failed-task']")
    expect(failed).to_contain_text("有可读段落没有被完整翻译")
    expect(failed).to_contain_text("TRANSLATION_COVERAGE_FAILED")
    assert "One or more readable" not in failed.inner_text()

    unknown = page.locator("[data-task='unknown-stage-task']")
    expect(unknown).to_contain_text("处理中")
    assert "Some Future Engine Stage" not in unknown.inner_text()
    assert not errors, errors
    context.close()
    print("PASS translation tasks show Chinese stage/error text, no page zero")


def check_translation_stale_validity(browser, url):
    """A translation whose source text was corrected upstream must not
    keep painting, counting as 已译, or occupying the cache bound; a
    one-field correction keeps the other field's translation, and a
    pre-split entry upgrades in place instead of being dropped."""
    from .fixture_support import route_fixture

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 2")
    ids = page.evaluate("""async () => {
      const digest = async (value) => [...new Uint8Array(await crypto.subtle.digest(
        'SHA-256', new TextEncoder().encode(JSON.stringify(value))))]
        .map((byte) => byte.toString(16).padStart(2, '0')).join('');
      const [stale, partial, legacy, staleLegacy] = lastPage.papers.slice(0, 4);
      const entry = async (paper, titleText, abstractText, title, abstract) => ({
        paper_id: paper.id,
        title_digest: await digest([paper.id, 'title', titleText]),
        abstract_digest: await digest([paper.id, 'abstract', abstractText]),
        source_title: titleText, title, abstract,
        created_at: new Date().toISOString(),
      });
      const items = [
        await entry(stale, 'Old Title Before Correction', 'Old abstract.',
                    '过期中文标题', '过期中文摘要'),
        await entry(partial, partial.title, 'Abstract before correction.',
                    '部分有效中文标题', '过期摘要译文'),
        {paper_id: legacy.id,
         source_digest: await digest([legacy.id, legacy.title || '', legacy.abstract || '']),
          title: '旧格式中文标题', abstract: '旧格式中文摘要',
          created_at: new Date().toISOString()},
        {paper_id: staleLegacy.id,
         source_digest: await digest([staleLegacy.id, 'Old legacy title', 'Old legacy abstract']),
         title: '不可验证的旧格式译文', abstract: '不可验证的旧格式摘要',
         created_at: new Date().toISOString()},
      ];
      localStorage.setItem('acp-translation-summaries-v1',
        JSON.stringify({version: 2, items}));
      localStorage.setItem('acp-reading-list-v1', JSON.stringify([stale, partial, staleLegacy]));
      localStorage.setItem('acp-viewed-v1', JSON.stringify([
        {id: stale.id, title: stale.title, venue: stale.venue, year: stale.year},
        {id: staleLegacy.id, title: staleLegacy.title, venue: staleLegacy.venue, year: staleLegacy.year},
      ]));
      return [stale.id, partial.id, legacy.id, staleLegacy.id, staleLegacy.title];
    }""")
    # Keep the whole-cache lock while the first page uses the stored
    # recent-reading and reading-list snapshots. An unverified v1 title
    # must not leak into either surface while paper-specific validation waits.
    blocker = context.new_page()
    # Hold the Web Lock from a same-origin static document, not another app
    # instance that would race the page's own lazy cache validation.
    blocker.goto(url + "data-version.json")
    blocker.evaluate("""() => { void navigator.locks.request(
      'acp-translation-summaries-v1', () => {
        window.__summaryLockAcquired = true;
        return new Promise(resolve => { window.__releaseSummaryLock = resolve; });
      }); }""")
    blocker.wait_for_function("() => window.__summaryLockAcquired")
    page.goto(url)
    expect(page.locator("#continue")).to_be_visible()
    continue_titles = page.locator("#continue .continue-item-title").all_inner_texts()
    assert any(ids[4] in title for title in continue_titles), continue_titles
    assert all("不可验证的旧格式译文" not in title for title in continue_titles), continue_titles
    page.goto(url + "?scope=neurips%2F2026")
    page.wait_for_function("() => !batch && loaded.has('neurips/2026') && lastPage.total > 2")
    stale_card = page.locator(f"#results .card[data-id='{ids[0]}']")
    partial_card = page.locator(f"#results .card[data-id='{ids[1]}']")
    legacy_card = page.locator(f"#results .card[data-id='{ids[2]}']")
    expect(partial_card.locator(".translated-mark")).to_have_text("已译")
    expect(partial_card.locator(".card-title-translation")).to_have_text("部分有效中文标题")
    expect(stale_card.locator(".translated-mark")).to_have_count(0)
    expect(stale_card.locator(".card-title-translation")).to_have_count(0)
    # Reading-list 已译 counts only verified current titles, even while the
    # stale v1 record is blocked from paper-specific validation by another tab.
    page.locator("[data-view='list']").first.click()
    expect(page.locator("#reading-summary")).to_contain_text("已译 1 篇")
    blocker.evaluate("() => window.__releaseSummaryLock()")
    blocker.close()
    page.locator("[data-view='search']").first.click()
    page.wait_for_function("() => lastPage.total > 2")
    expect(legacy_card.locator(".translated-mark")).to_have_text("已译")
    # Once the lock is released, the fully stale entry is pruned and the
    # verified legacy entry upgrades in place.
    page.wait_for_function("""(ids) => {
      const items = JSON.parse(localStorage.getItem('acp-translation-summaries-v1')).items;
      const legacy = items.find((item) => item.paper_id === ids[2]);
      return !items.some((item) => item.paper_id === ids[0]) &&
        items.some((item) => item.paper_id === ids[1]) &&
        legacy && legacy.title_digest && legacy.source_title && !legacy.source_digest;
    }""", arg=ids)
    # Reader: partial keeps the Chinese title and names the stale field;
    # fully stale explains itself instead of silently reverting.
    partial_card.locator("[data-detail]").click()
    expect(page.locator("#paper-title-translation")).to_have_text("部分有效中文标题")
    expect(page.locator("#reader-translation-quality")).to_contain_text("原文摘要已更新")
    expect(page.locator(".reader-abstract")).to_have_attribute("data-translated", "false")
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    stale_card.locator("[data-detail]").click()
    expect(page.locator("#reader-translation-quality")).to_contain_text("旧译文已失效")
    expect(page.locator("#paper-title-translation")).to_be_hidden()
    page.evaluate("""(paperId) => document.dispatchEvent(new CustomEvent(
      'acp:summary-translation-ready', {detail: {
        paperId, translation: {title:'不应出现的迟到译文', abstract:'旧来源摘要'}
      }}))""", ids[0])
    expect(page.locator("#paper-title-translation")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    # Continue surface labels the stale paper by its current title.
    page.wait_for_timeout(300)
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector("#continue:not([hidden])")
    continue_text = page.locator("#continue").inner_text()
    assert "过期中文标题" not in continue_text, continue_text
    assert not errors, errors
    context.close()
    print("PASS stale translations prune, partial validity keeps the valid field")



def check_bilingual_abstract_blocks(browser, url):
    """对照 shows complete language blocks without assuming sentence alignment."""
    from .fixture_support import route_fixture

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    # The ACL fixture abstract has two sentences. Matching sentence counts do
    # not prove that each translated sentence corresponds to the source one.
    page.goto(url + "?scope=acl%2F2024")
    page.wait_for_function("() => !batch && loaded.has('acl/2024') && lastPage.total >= 1")
    seed = """async (abstract) => {
      const digest = async (value) => [...new Uint8Array(await crypto.subtle.digest(
        'SHA-256', new TextEncoder().encode(JSON.stringify(value))))]
        .map((byte) => byte.toString(16).padStart(2, '0')).join('');
      const paper = lastPage.papers[0];
      localStorage.setItem('acp-translation-summaries-v1', JSON.stringify({version: 2, items: [{
        paper_id: paper.id,
        title_digest: await digest([paper.id, 'title', paper.title]),
        abstract_digest: await digest([paper.id, 'abstract', paper.abstract]),
        source_title: paper.title, title: '中文标题', abstract,
        created_at: new Date().toISOString(),
      }]}));
      localStorage.setItem('acp-abstract-lang-v1', 'both');
      return paper.id;
    }"""
    paper_id = page.evaluate(seed, "第一句译文。第二句译文。")
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("() => !batch && loaded.has('acl/2024') && lastPage.total >= 1")
    result_card = page.locator(f"#results .card[data-id='{paper_id}']")
    expect(result_card.locator(".paper-title")).to_have_attribute("lang", "en")
    expect(result_card.locator(".paper-abstract")).to_have_attribute("lang", "en")
    result_card.locator("[data-detail]").click()
    expect(page.locator("#paper-title")).to_have_attribute("lang", "en")
    expect(page.locator(".bilingual-abstract")).to_be_visible()
    expect(page.locator(".abstract-language-block")).to_have_count(2)
    chinese = page.locator('.abstract-language-block[lang="zh-CN"]')
    english = page.locator('.abstract-language-block[lang="en"]')
    expect(chinese).to_contain_text("第一句译文。第二句译文。")
    expect(english).to_contain_text("retrieval augmented")
    expect(page.locator(".abstract-sentence-pair")).to_have_count(0)
    expect(page.locator("#reader-abstract-translation-text")).to_be_hidden()
    expect(page.locator(".full-abstract")).to_be_hidden()
    expect(page.locator(".full-abstract")).to_have_attribute("lang", "en")
    page.locator("[name=abstract-lang][value=en]").check()
    expect(page.locator(".full-abstract")).to_be_visible()
    expect(page.locator(".full-abstract")).to_have_attribute("lang", "en")
    page.locator("[name=abstract-lang][value=both]").check()
    expect(english).to_be_visible()
    page.screenshot(
        path=str(Path(tempfile.gettempdir()) / "acp-reader-bilingual-fixture-after.png")
    )
    widths = [320, 375, 390, 640, 768, 1024, 1280, 1440, 1920]
    for width in widths:
        page.set_viewport_size({"width": width, "height": 900})
        layout = page.evaluate("""() => ({
          pageWidth: document.documentElement.scrollWidth,
          abstractColumns: getComputedStyle(document.querySelector('.bilingual-abstract'))
            .gridTemplateColumns.split(' ').length,
        })""")
        expected_columns = 2 if width >= 929 else 1
        assert layout["pageWidth"] <= width, f"horizontal overflow at {width}px: {layout}"
        assert layout["abstractColumns"] == expected_columns, (
            f"unexpected bilingual layout at {width}px: {layout}"
        )
    # 中文 alone still shows the whole translation block.
    page.locator("[name=abstract-lang][value=zh]").check()
    expect(page.locator("#reader-abstract-translation-text")).to_be_visible()
    expect(page.locator(".bilingual-abstract")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    # Closing traverses history asynchronously; reload before it settles
    # races the traversal (ERR_ABORTED, or the reader reopening over the
    # card). Wait for the settled URL, as the other reader checks do.
    page.wait_for_function("() => !location.hash")
    # A merged-sentence translation keeps both complete blocks in 对照 too.
    page.evaluate(seed, "合并成一句的译文。")
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function("() => !batch && loaded.has('acl/2024') && lastPage.total >= 1")
    page.locator(f"#results .card[data-id='{paper_id}'] [data-detail]").click()
    expect(page.locator(".bilingual-abstract")).to_be_visible()
    expect(page.locator(".abstract-language-block")).to_have_count(2)
    expect(chinese).to_contain_text("合并成一句的译文。")
    expect(english).to_contain_text("retrieval augmented")
    page.keyboard.press("Escape")
    assert not errors, errors
    context.close()
    print(f"PASS 对照 uses complete language blocks at {widths}px widths without sentence alignment")


def check_translation_task_recovery(browser, url):
    """PDF task failure recovery: stale progress is labelled, returning
    to the tab resumes polling, completion and download failures are
    announced, and a failed task reopens the form with its settings."""
    from .fixture_support import route_fixture

    version = json.loads((Path(__file__).resolve().parents[1] / "data-version.json").read_text())
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    now = datetime.now(UTC)

    def task(task_id, status, percent, **extra):
        stamp = now.isoformat()
        return {
            "id": task_id, "status": status,
            "pdf_validation_status": "passed", "quality_flags": [],
            "created_at": stamp, "updated_at": stamp,
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_sha256": "c" * 64, "source_pages": 4,
            "source": {"type": "upload", "file_name": f"{task_id}.pdf"},
            "provider": {"model": "fixture-model-x"}, "target_language": "zh-CN",
            "requested_page_range": None, "outputs": ["bilingual"],
            "available_outputs": ["bilingual"] if status == "succeeded" else [],
            "progress": {"stage": "Processing", "percent": percent,
                         "page": None, "page_count": 4},
            "usage": {"status": "complete", "model_requests": 1,
                      "prompt_tokens": 10, "completion_tokens": 5},
            "metrics": {}, "error": None, **extra,
        }

    tasks = {
        "running-task": task("running-task", "running", 12),
        "stuck-task": task("stuck-task", "running", 30),
        "failed-task": task(
            "failed-task", "failed", 40, outputs=["monolingual"],
            requested_page_range={"start": 2, "end": 3},
            error={"code": "TRANSLATION_FAILED", "message": "boom"}),
        "done-task": task("done-task", "succeeded", 100),
        # Reference-only selection: succeeds with no Chinese and says why.
        "retained-task": task(
            "retained-task", "succeeded", 100,
            quality_flags=["no_translatable_content"]),
        # One output file lost server-side: only the surviving kind is
        # offered for download and the missing kind is named.
        "partial-task": task(
            "partial-task", "succeeded", 100,
            outputs=["bilingual", "monolingual"]),
        "old-upload-task": task("old-upload-task", "succeeded", 100),
    }
    state = {"fail_stuck": True, "submitted": [], "uploads": []}

    def fulfill(route):
        request = route.request
        path = urlsplit(request.url).path
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Content-Type": "application/json",
        }
        if request.method == "OPTIONS":
            route.fulfill(status=204, headers=headers)
            return
        if path.endswith("/artifacts/bilingual"):
            route.fulfill(status=410, headers=headers, body=json.dumps(
                {"error": {"code": "ARTIFACT_EXPIRED", "message": "gone"}}))
            return
        payloads = {
            "/v1/capabilities": {
                "service": {"ready": True, "database": True, "engine": True,
                            "worker": True, "assets": True},
                "translations": {"title_abstract": True, "full_pdf": True},
                "source_options": {"manifest_sha256": version["manifest_sha256"]},
                "limits": {"max_pdf_bytes": 1024 * 1024, "artifact_retention_hours": 24},
            },
            "/readyz": {"status": "ready"},
            "/v1/session": {"client_id": "recovery-client", "label": "recovery"},
            "/v1/translations": list(tasks.values()),
        }
        if path == "/v1/uploads" and request.method == "POST":
            state["uploads"].append(request.headers.get("x-filename", ""))
            route.fulfill(status=200, headers=headers, body=json.dumps(
                {"upload_id": "retry-upload", "bytes": 9,
                 "expires_at": (now + timedelta(hours=24)).isoformat()}))
            return
        if path == "/v1/translations" and request.method == "POST":
            state["submitted"].append(json.loads(request.post_data))
            route.fulfill(status=200, headers=headers,
                          body=json.dumps(task("retry-task", "queued", 0)))
            return
        if path.startswith("/v1/translations/"):
            task_id = path.rsplit("/", 1)[-1]
            if task_id == "stuck-task" and state["fail_stuck"]:
                route.abort()
                return
            payload = tasks[task_id]
        else:
            assert path in payloads, f"unexpected service request {request.method} {path}"
            payload = payloads[path]
        route.fulfill(status=200, headers=headers, body=json.dumps(payload))

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    context.route("http://127.0.0.1:8000/**", fulfill)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    # Polling pauses while hidden; connect in that state so no poll runs.
    page.evaluate("""() => {
      window.__vis = "hidden";
      Object.defineProperty(document, "visibilityState",
        { get: () => window.__vis, configurable: true });
    }""")
    page.locator("#translation-btn").click()
    page.locator("#services-url").fill("http://127.0.0.1:8000")
    page.locator("#services-token").fill("fixture-token")
    page.locator("#services-connect").click()
    expect(page.locator("#translation-tasks .translation-task")).to_have_count(7)
    expect(page.locator("[data-task='old-upload-task']")).to_contain_text("已完成")
    assert page.evaluate("localStorage.getItem('acp-translation-task-refs-v1')") is None
    running = page.locator("[data-task='running-task']")
    expect(running).to_contain_text("12%")

    # Returning to the tab resumes polling: the finished task lands and
    # completion is announced; the unreachable task labels its progress
    # as possibly stale instead of presenting it as live.
    tasks["running-task"] = task("running-task", "succeeded", 100)
    page.evaluate("""() => {
      window.__vis = "visible";
      document.dispatchEvent(new Event("visibilitychange"));
    }""")
    expect(running).to_contain_text("已完成", timeout=10000)
    expect(page.locator("#toast")).to_contain_text("PDF 翻译已完成")
    stuck = page.locator("[data-task='stuck-task']")
    expect(stuck).to_contain_text("连接中断，进度可能过期", timeout=10000)

    # Once the service answers again, polling recovers on its own and
    # the stale label clears.
    state["fail_stuck"] = False
    tasks["stuck-task"] = task("stuck-task", "succeeded", 100)
    expect(stuck).to_contain_text("已完成", timeout=15000)
    assert "连接中断" not in stuck.inner_text()

    # Partial artifact availability: the surviving PDF keeps its download
    # action, the lost kind offers none and is named as unavailable.
    partial = page.locator("[data-task='partial-task']")
    expect(partial.locator("[data-task-download]")).to_have_count(1)
    expect(partial.locator("[data-task-download][data-kind='bilingual']")).to_have_count(1)
    expect(partial).to_contain_text("中文 PDF 文件已不可用")
    retained = page.locator("[data-task='retained-task']")
    expect(retained).to_contain_text("未产生中文译文")
    expect(retained.locator("[data-task-download]")).to_have_count(1)

    # A failed download announces the reason instead of failing silently
    # in the closed dialog's status line.
    page.locator("[data-task='done-task'] [data-task-download]").click()
    expect(page.locator("#toast")).to_contain_text("产物已过期")

    # Retrying a failed task carries outputs, page range, and model back
    # into the form, clears any residual selected file, and names what
    # is not restored; the actual submission then proves the request.
    page.locator("#provider-url").fill("https://model.example.test/v1")
    page.locator("#translation-source-upload").check()
    page.locator("#translation-file").set_input_files(
        {"name": "residual.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-old"})
    page.locator("#translation-rights").check()
    page.locator("[data-task='failed-task'] [data-task-retry]").click()
    expect(page.locator("#translation-output-monolingual")).to_be_checked()
    expect(page.locator("#translation-output-bilingual")).not_to_be_checked()
    expect(page.locator("#translation-page-range")).to_be_checked()
    expect(page.locator("#translation-start-page")).to_have_value("2")
    expect(page.locator("#translation-end-page")).to_have_value("3")
    expect(page.locator("#provider-model")).to_have_value("fixture-model-x")
    expect(page.locator("#translation-source-upload")).to_be_checked()
    assert page.evaluate("() => document.querySelector('#translation-file').files.length") == 0
    expect(page.locator("#translation-rights")).not_to_be_checked()
    status_text = page.locator("#translation-submit-status").inner_text()
    assert "重新选择 PDF" in status_text and "https://model.example.test/v1" in status_text, status_text
    assert "未从原任务恢复" in status_text, status_text
    # Submitting without reselecting a file must not reuse the residual.
    page.locator("#provider-key").fill("fixture-key")
    page.locator("#translation-rights").check()
    page.locator("#translation-submit").click()
    expect(page.locator("#translation-task-error")).to_contain_text("请选择要上传的 PDF")
    assert state["submitted"] == [] and state["uploads"] == [], state
    # Reselect and submit: verify the actual request body end to end.
    # The per-request timeout is a form field (services allows 5-300);
    # a slow local model needs it widened past the 180 default.
    page.locator(".translation-advanced summary", has_text="请求限制与费用估算").click()
    page.locator("#provider-timeout").fill("300")
    page.locator("#translation-file").set_input_files(
        {"name": "fresh.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-fresh"})
    page.locator("#translation-submit").click()
    page.wait_for_function("() => document.querySelector('#translation-submit-status').textContent.includes('任务已提交')")
    assert state["uploads"] == ["fresh.pdf"], state["uploads"]
    assert len(state["submitted"]) == 1, state["submitted"]
    body = state["submitted"][0]
    assert body["source"] == {"type": "upload", "upload_id": "retry-upload"}, body
    assert body["outputs"] == ["monolingual"], body
    assert body["start_page"] == 2 and body["end_page"] == 3, body
    assert body["provider"]["model"] == "fixture-model-x", body
    assert body["provider"]["base_url"] == "https://model.example.test/v1", body
    assert body["provider"]["timeout_seconds"] == 300, body
    assert body["rights_confirmed"] is True, body
    assert not errors, errors
    context.close()
    print("PASS translation task recovery: stale label, resume, announce, retry")


def check_translation_upload_reuse(browser, url):
    """Retained-upload lifecycle: a page-range preview and the full task
    reuse one upload, a stale retained upload is re-uploaded automatically
    instead of looping on the dead id, selecting another file does not
    destroy the retained upload before the new one is stored, and a
    successful replacement deletes the replaced retained source."""
    from .fixture_support import route_fixture

    version = json.loads((Path(__file__).resolve().parents[1] / "data-version.json").read_text())
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    now = datetime.now(UTC)
    state = {"uploads": [], "submitted": [], "deleted": [], "tasks": {},
             "expire_first": False, "fail_upload": False, "sequence": 0}

    def task(task_id, upload_id):
        stamp = now.isoformat()
        return {
            "id": task_id, "status": "queued",
            "pdf_validation_status": "pending", "quality_flags": [],
            "created_at": stamp, "updated_at": stamp,
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_sha256": "d" * 64, "source_pages": 4,
            "source": {"type": "upload", "upload_id": upload_id, "file_name": "a.pdf"},
            "provider": {"model": "fixture-model"}, "target_language": "zh-CN",
            "requested_page_range": None, "outputs": ["bilingual"],
            "progress": {"stage": "Queued", "percent": 0, "page": None, "page_count": 4},
            "usage": {"status": "complete", "model_requests": 0,
                      "prompt_tokens": 0, "completion_tokens": 0},
            "metrics": {}, "error": None,
        }

    def fulfill(route):
        request = route.request
        path = urlsplit(request.url).path
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
            "Access-Control-Allow-Headers":
                "Authorization, Content-Type, X-Filename, X-Upload-Idempotency-Key",
            "Content-Type": "application/json",
        }
        if request.method == "OPTIONS":
            route.fulfill(status=204, headers=headers)
            return
        if path == "/v1/uploads" and request.method == "POST":
            state["uploads"].append({
                "name": request.headers.get("x-filename", ""),
                "key": request.headers.get("x-upload-idempotency-key", ""),
            })
            if state["fail_upload"]:
                route.fulfill(status=429, headers=headers, body=json.dumps(
                    {"error": {"code": "UPLOAD_QUOTA_EXCEEDED", "message": "full"}}))
                return
            state["sequence"] += 1
            route.fulfill(status=200, headers=headers, body=json.dumps({
                "upload_id": f"upload-{state['sequence']}", "bytes": 9,
                "expires_at": (now + timedelta(hours=24)).isoformat()}))
            return
        if path.startswith("/v1/uploads/") and request.method == "DELETE":
            state["deleted"].append(path.rsplit("/", 1)[-1])
            route.fulfill(status=204, headers=headers)
            return
        if path == "/v1/translations" and request.method == "POST":
            body = json.loads(request.post_data)
            if state["expire_first"] and body["source"]["upload_id"] == "upload-1":
                state["expire_first"] = False
                route.fulfill(status=410, headers=headers, body=json.dumps(
                    {"error": {"code": "UPLOAD_EXPIRED", "message": "expired"}}))
                return
            state["submitted"].append(body)
            created = task(f"task-{len(state['submitted'])}", body["source"]["upload_id"])
            state["tasks"][created["id"]] = created
            route.fulfill(status=200, headers=headers, body=json.dumps(created))
            return
        if path.startswith("/v1/translations/") and request.method == "GET":
            task_id = path.rsplit("/", 1)[-1]
            assert task_id in state["tasks"], f"unknown task {task_id}"
            route.fulfill(status=200, headers=headers, body=json.dumps(state["tasks"][task_id]))
            return
        payloads = {
            "/v1/capabilities": {
                "service": {"ready": True, "database": True, "engine": True,
                            "worker": True, "assets": True},
                "translations": {"title_abstract": True, "full_pdf": True},
                "source_options": {"manifest_sha256": version["manifest_sha256"]},
                "limits": {"max_pdf_bytes": 1024 * 1024, "artifact_retention_hours": 24,
                           "upload_retention_hours": 24},
            },
            "/readyz": {"status": "ready"},
            "/v1/session": {"client_id": "reuse-client", "label": "reuse"},
            "/v1/translations": [],
        }
        assert path in payloads, f"unexpected service request {request.method} {path}"
        route.fulfill(status=200, headers=headers, body=json.dumps(payloads[path]))

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    context.route("http://127.0.0.1:8000/**", fulfill)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    page.locator("#translation-btn").click()
    page.locator("#services-url").fill("http://127.0.0.1:8000")
    page.locator("#services-token").fill("fixture-token")
    page.locator("#services-connect").click()
    expect(page.locator("#translation-submit")).to_be_visible()
    page.locator("#provider-url").fill("https://model.example.test/v1")
    page.locator("#provider-key").fill("fixture-key")
    page.locator("#provider-model").fill("fixture-model")
    page.locator("#translation-source-upload").check()
    page.locator("#translation-file").set_input_files(
        {"name": "a.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-paper-a"})
    page.locator("#translation-page-range").check()
    page.locator("#translation-start-page").fill("1")
    page.locator("#translation-end-page").fill("2")
    page.locator("#translation-rights").check()
    submitted = "() => document.querySelector('#translation-submit-status')" \
        ".textContent.includes('任务已提交')"
    page.locator("#translation-submit").click()
    page.wait_for_function(submitted)
    assert len(state["uploads"]) == 1, state
    assert state["submitted"][0]["source"]["upload_id"] == "upload-1", state
    assert state["submitted"][0]["start_page"] == 1, state

    # Full task after the preview reuses the retained upload: no second
    # upload request, same upload_id, no page range.
    page.locator("#translation-page-range").uncheck()
    page.locator("#translation-submit").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#translation-tasks .translation-task').length >= 2")
    assert len(state["uploads"]) == 1, state
    assert state["submitted"][1]["source"]["upload_id"] == "upload-1", state
    assert "start_page" not in state["submitted"][1], state

    # The retained upload expires server-side: the next submission
    # re-uploads the still-selected file with a fresh key and succeeds
    # instead of resubmitting the dead id.
    state["expire_first"] = True
    page.locator("#translation-submit").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#translation-tasks .translation-task').length >= 3")
    assert len(state["uploads"]) == 2, state
    assert state["uploads"][1]["key"] != state["uploads"][0]["key"], state
    assert state["submitted"][2]["source"]["upload_id"] == "upload-2", state

    # Selecting another file and failing its upload keeps the retained
    # upload: switching back to the same content reuses it with no upload.
    page.locator("#translation-file").set_input_files(
        {"name": "b.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-paper-b"})
    expect(page.locator("#translation-upload-state")).to_contain_text("已保留上传")
    state["fail_upload"] = True
    page.locator("#translation-submit").click()
    expect(page.locator("#translation-task-error")).to_contain_text("UPLOAD_QUOTA_EXCEEDED")
    state["fail_upload"] = False
    uploads_before = len(state["uploads"])
    page.locator("#translation-file").set_input_files(
        {"name": "a.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-paper-a"})
    page.locator("#translation-submit").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#translation-tasks .translation-task').length >= 4")
    assert len(state["uploads"]) == uploads_before, state
    assert state["submitted"][3]["source"]["upload_id"] == "upload-2", state

    # A successful replacement upload deletes the replaced retained source
    # so it does not linger in the quota as an invisible orphan.
    page.locator("#translation-file").set_input_files(
        {"name": "b.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-paper-b"})
    page.locator("#translation-submit").click()
    page.wait_for_function(
        "() => document.querySelectorAll('#translation-tasks .translation-task').length >= 5")
    assert state["submitted"][4]["source"]["upload_id"] == "upload-3", state
    page.wait_for_function("() => true")
    assert state["deleted"] == ["upload-2"], state
    assert not errors, errors
    context.close()
    print("PASS translation upload reuse: preview/full, stale recovery, replacement")


def check_translation_pending_recovery(browser, url):
    """Unconfirmed submissions survive reload and cross tabs: a network
    failure persists the submission identity (never the API key), a
    second tab adopts it instead of minting a new key, abandoning there
    clears it here, and after a reload the retry reuses the exact same
    idempotency key so the server cannot create a duplicate paid task."""
    from .fixture_support import route_fixture

    version = json.loads((Path(__file__).resolve().parents[1] / "data-version.json").read_text())
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    now = datetime.now(UTC)
    state = {"attempts": [], "failures_left": 2}

    def fulfill(route):
        request = route.request
        path = urlsplit(request.url).path
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
            "Access-Control-Allow-Headers":
                "Authorization, Content-Type, X-Filename, X-Upload-Idempotency-Key",
            "Content-Type": "application/json",
        }
        if request.method == "OPTIONS":
            route.fulfill(status=204, headers=headers)
            return
        if path == "/v1/uploads" and request.method == "POST":
            route.fulfill(status=200, headers=headers, body=json.dumps({
                "upload_id": "upload-1", "bytes": 9,
                "expires_at": (now + timedelta(hours=24)).isoformat()}))
            return
        if path == "/v1/translations" and request.method == "POST":
            body = json.loads(request.post_data)
            state["attempts"].append(body["idempotency_key"])
            if state["failures_left"]:
                state["failures_left"] -= 1
                route.abort("connectionreset")
                return
            stamp = now.isoformat()
            route.fulfill(status=200, headers=headers, body=json.dumps({
                "id": "task-1", "status": "queued",
                "pdf_validation_status": "pending", "quality_flags": [],
                "created_at": stamp, "updated_at": stamp,
                "expires_at": (now + timedelta(hours=24)).isoformat(),
                "source_sha256": "d" * 64, "source_pages": 4,
                "source": {"type": "upload", "upload_id": "upload-1",
                           "file_name": "a.pdf"},
                "provider": {"model": "fixture-model"},
                "target_language": "zh-CN", "requested_page_range": None,
                "outputs": ["bilingual"],
                "progress": {"stage": "Queued", "percent": 0, "page": None,
                             "page_count": 4},
                "usage": {"status": "complete", "model_requests": 0,
                          "prompt_tokens": 0, "completion_tokens": 0},
                "metrics": {}, "error": None,
            }))
            return
        payloads = {
            "/v1/capabilities": {
                "service": {"ready": True, "database": True, "engine": True,
                            "worker": True, "assets": True},
                "translations": {"title_abstract": True, "full_pdf": True},
                "source_options": {"manifest_sha256": version["manifest_sha256"]},
                "limits": {"max_pdf_bytes": 1024 * 1024,
                           "artifact_retention_hours": 24,
                           "upload_retention_hours": 24},
            },
            "/readyz": {"status": "ready"},
            "/v1/session": {"client_id": "pending-client", "label": "pending"},
            "/v1/translations": [],
            "/v1/translations/task-1": {
                "id": "task-1", "status": "queued",
                "pdf_validation_status": "pending", "quality_flags": [],
                "created_at": now.isoformat(), "updated_at": now.isoformat(),
                "expires_at": (now + timedelta(hours=24)).isoformat(),
                "source_sha256": "d" * 64, "source_pages": 4,
                "source": {"type": "upload", "upload_id": "upload-1",
                           "file_name": "a.pdf"},
                "provider": {"model": "fixture-model"},
                "target_language": "zh-CN", "requested_page_range": None,
                "outputs": ["bilingual"],
                "progress": {"stage": "Queued", "percent": 0, "page": None,
                             "page_count": 4},
                "usage": {"status": "complete", "model_requests": 0,
                          "prompt_tokens": 0, "completion_tokens": 0},
                "metrics": {}, "error": None,
            },
        }
        assert path in payloads, f"unexpected service request {request.method} {path}"
        route.fulfill(status=200, headers=headers, body=json.dumps(payloads[path]))

    def connect(page):
        page.locator("#translation-btn").click()
        page.locator("#services-url").fill("http://127.0.0.1:8000")
        page.locator("#services-token").fill("fixture-token")
        page.locator("#services-connect").click()
        expect(page.locator("#translation-submit")).to_be_visible()

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    context.route("http://127.0.0.1:8000/**", fulfill)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    connect(page)
    page.locator("#provider-url").fill("https://model.example.test/v1")
    page.locator("#provider-key").fill("fixture-key")
    page.locator("#provider-model").fill("fixture-model")
    page.locator("#translation-source-upload").check()
    page.locator("#translation-file").set_input_files(
        {"name": "a.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-paper-a"})
    page.locator("#translation-rights").check()
    page.locator("#translation-submit").click()
    expect(page.locator("#translation-submit-status")).to_contain_text("提交结果未知")
    expect(page.locator("#translation-submit")).to_have_text("重试同一任务提交")
    expect(page.locator("#translation-pending-abandon")).to_be_visible()
    stored = page.evaluate(
        "() => localStorage.getItem('acp-translation-pending-v1')")
    assert stored and state["attempts"][0] in stored, stored
    assert "fixture-key" not in stored, "API key must never persist"

    # A second tab adopts the unconfirmed submission on connect instead
    # of offering a fresh one; abandoning there clears it in this tab.
    other = context.new_page()
    other.on("pageerror", lambda error: errors.append(str(error)))
    other.goto(url)
    connect(other)
    expect(other.locator("#translation-submit")).to_have_text("重试同一任务提交")
    expect(other.locator("#translation-submit-status")).to_contain_text("已恢复未确认提交")
    other.locator("#translation-pending-abandon").click()
    expect(other.locator("#translation-submit")).to_have_text("开始全文翻译")
    expect(page.locator("#translation-submit")).to_have_text("开始全文翻译")
    assert page.evaluate(
        "() => localStorage.getItem('acp-translation-pending-v1')") in ("", None)
    other.close()

    # Submit again (new identity), fail again, then reload: the retry
    # after reconnecting must reuse the second attempt's exact key.
    page.locator("#translation-submit").click()
    expect(page.locator("#translation-submit-status")).to_contain_text("提交结果未知")
    expect(page.locator("#translation-submit")).to_have_text("重试同一任务提交")
    assert len(state["attempts"]) == 2, state
    assert state["attempts"][1] != state["attempts"][0], state
    page.reload()
    connect(page)
    expect(page.locator("#translation-submit")).to_have_text("重试同一任务提交")
    expect(page.locator("#translation-submit-status")).to_contain_text("已恢复未确认提交")
    page.locator("#provider-key").fill("fixture-key")
    page.locator("#translation-submit").click()
    page.wait_for_function(
        "() => document.querySelector('#translation-submit-status')"
        ".textContent.includes('任务已提交')")
    assert state["attempts"][2] == state["attempts"][1], state
    expect(page.locator("#translation-submit")).to_have_text("开始全文翻译")
    assert page.evaluate(
        "() => localStorage.getItem('acp-translation-pending-v1')") in ("", None)
    # Persistence failure must stop the submission before any network
    # call: an unpersisted identity could not be recovered after a
    # reload and would duplicate the paid task. After storage recovers,
    # the same in-memory submission retries and succeeds.
    page.evaluate("""() => {
      window.__origSetItem = Storage.prototype.setItem;
      Storage.prototype.setItem = function (key, value) {
        if (key === 'acp-translation-pending-v1') throw new Error('quota');
        return window.__origSetItem.call(this, key, value);
      };
    }""")
    page.locator("#translation-file").set_input_files(
        {"name": "a.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-paper-a"})
    page.locator("#translation-rights").check()
    page.locator("#translation-submit").click()
    expect(page.locator("#translation-submit-status")).to_contain_text(
        "无法把未确认提交保存到本机存储")
    assert len(state["attempts"]) == 3, state
    page.evaluate(
        "() => { Storage.prototype.setItem = window.__origSetItem; }")
    page.locator("#translation-submit").click()
    page.wait_for_function(
        "() => document.querySelector('#translation-submit-status')"
        ".textContent.includes('任务已提交')")
    assert len(state["attempts"]) == 4, state
    assert state["attempts"][3] not in state["attempts"][:3], state
    assert page.evaluate(
        "() => localStorage.getItem('acp-translation-pending-v1')") in ("", None)
    assert not errors, errors
    context.close()
    print("PASS translation pending recovery: cross-tab adopt/abandon, reload same-key retry, storage-failure gate")


def check_translation_history_paging(browser, url):
    """Task history pages past the recent window via the keyset cursor.

    45 tasks at limit=20 must arrive as 20 + 20 + 5 with the cursor
    taken from each page's oldest item; the load-more button disappears
    once a short page proves the history is exhausted.
    """
    from .fixture_support import route_fixture

    version = json.loads((Path(__file__).resolve().parents[1] / "data-version.json").read_text())
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    now = datetime.now(UTC)
    tasks = []
    for index in range(45):
        stamp = (now - timedelta(minutes=index)).isoformat()
        tasks.append({
            "id": f"history-task-{index:02d}", "status": "succeeded",
            "pdf_validation_status": "passed", "quality_flags": [],
            "created_at": stamp, "updated_at": stamp,
            "expires_at": (now + timedelta(hours=24)).isoformat(),
            "source_sha256": "c" * 64, "source_pages": 2,
            "source": {"type": "upload", "file_name": f"paper-{index}.pdf"},
            "provider": {"model": "fixture-model"}, "target_language": "zh-CN",
            "requested_page_range": None, "outputs": ["monolingual"],
            "available_outputs": ["monolingual"],
            "progress": {"stage": "Done", "percent": 100, "page": 2, "page_count": 2},
            "usage": {"status": "complete", "model_requests": 1,
                      "prompt_tokens": 10, "completion_tokens": 5},
            "metrics": {}, "error": None,
        })
    cursors = []

    def fulfill(route):
        request = route.request
        split = urlsplit(request.url)
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Content-Type": "application/json",
        }
        if request.method == "OPTIONS":
            route.fulfill(status=204, headers=headers)
            return
        payloads = {
            "/v1/capabilities": {
                "service": {"ready": True, "database": True, "engine": True,
                            "worker": True, "assets": True},
                "translations": {"title_abstract": True, "full_pdf": True,
                                 "task_history_cursor": True},
                "source_options": {"manifest_sha256": version["manifest_sha256"]},
                "limits": {"max_pdf_bytes": 1024 * 1024, "artifact_retention_hours": 24},
            },
            "/readyz": {"status": "ready"},
            "/v1/session": {"client_id": "history-client", "label": "history"},
        }
        if split.path == "/v1/translations":
            query = parse_qs(split.query)
            limit = int(query["limit"][0])
            items = tasks
            if "before_id" in query:
                cursors.append((query["before_created_at"][0], query["before_id"][0]))
                boundary = (query["before_created_at"][0], query["before_id"][0])
                items = [t for t in tasks if (t["created_at"], t["id"]) < boundary]
            payload = items[:limit]
        elif split.path.startswith("/v1/translations/"):
            task_id = split.path.rsplit("/", 1)[-1]
            payload = next(item for item in tasks if item["id"] == task_id)
        else:
            assert split.path in payloads, f"unexpected service request {request.method} {split.path}"
            payload = payloads[split.path]
        route.fulfill(status=200, headers=headers, body=json.dumps(payload))

    context = fixture_context(browser, viewport={"width": 1280, "height": 900})
    route_fixture(context)
    context.route("http://127.0.0.1:8000/**", fulfill)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    page.locator("#translation-btn").click()
    page.locator("#services-url").fill("http://127.0.0.1:8000")
    page.locator("#services-token").fill("fixture-token")
    page.locator("#services-connect").click()
    expect(page.locator("#translation-tasks .translation-task")).to_have_count(20)
    more = page.locator("#translation-history-more")
    expect(more).to_be_visible()
    more.click()
    expect(page.locator("#translation-tasks .translation-task")).to_have_count(40)
    expect(more).to_be_visible()
    more.click()
    expect(page.locator("#translation-tasks .translation-task")).to_have_count(45)
    expect(more).to_be_hidden()
    assert cursors == [
        (tasks[19]["created_at"], tasks[19]["id"]),
        (tasks[39]["created_at"], tasks[39]["id"]),
    ], cursors
    assert not errors, errors
    context.close()
    print("PASS translation history pages 20+20+5 via keyset cursor, button retires at end")
