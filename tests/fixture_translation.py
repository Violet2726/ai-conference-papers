"""Browser checks for translation request and Services-session isolation."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect

from .fixture_support import fixture_context


def check_translation_session_isolation(browser, url):
    version = json.loads((Path(__file__).resolve().parents[1] / "data-version.json").read_text())
    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    old_text_started = threading.Event()
    release_old_text = threading.Event()
    upload_started = threading.Event()
    release_upload = threading.Event()
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def _headers(self, status=200):
            self.send_response(status)
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers",
                "Authorization, Content-Type, X-Filename, X-Upload-Idempotency-Key",
            )
            self.send_header("Access-Control-Max-Age", "600")

        def _json(self, value, status=200):
            body = json.dumps(value).encode()
            self._headers(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass

        @property
        def client_id(self):
            return "client-one" if self.headers.get("Authorization") == "Bearer token-one" else "client-two"

        def do_OPTIONS(self):
            self._headers(204)
            self.end_headers()

        def do_GET(self):
            if self.path == "/v1/capabilities":
                self._json({
                    "service": {"ready": True, "database": True, "engine": True, "worker": True, "assets": True},
                    "source_options": {"manifest_sha256": version["manifest_sha256"]},
                    "limits": {"max_pdf_bytes": 1024 * 1024},
                })
            elif self.path == "/readyz":
                self._json({"status": "ready"})
            elif self.path == "/v1/session":
                self._json({"client_id": self.client_id, "label": self.client_id})
            elif self.path.startswith("/v1/translations?"):
                self._json([])
            else:
                self._json({"error": {"code": "NOT_FOUND", "message": "Not found"}}, 404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            requests.append((self.client_id, self.path, self.headers.get("Authorization")))
            if self.path == "/v1/translations/text":
                request = json.loads(raw)
                if request["title"] == "Paper A":
                    old_text_started.set()
                    release_old_text.wait(10)
                    translated = "Stale result for Paper A"
                else:
                    translated = f"Translated: {request['title']}"
                self._json({
                    "title": translated,
                    "abstract": f"Abstract for {translated}",
                    "usage": {"status": "complete", "model_requests": 1, "prompt_tokens": 8, "completion_tokens": 5},
                })
            elif self.path == "/v1/uploads":
                upload_started.set()
                release_upload.wait(10)
                self._json({"upload_id": str(uuid4()), "bytes": length, "file_name": "paper.pdf"})
            elif self.path == "/v1/translations":
                self._json({"id": str(uuid4()), "status": "queued", "source": {"file_name": "paper.pdf"}})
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
    try:
        page.goto(url)
        page.locator("#translation-btn").click()

        def open_paper(paper_id, title):
            page.evaluate("""([id, title]) => document.dispatchEvent(new CustomEvent('acp:translate-open', {
              detail: {paper: {id, title, abstract: `Abstract for ${title}`, pdf_url: 'https://papers.example.test/paper.pdf'}}
            }))""", [paper_id, title])

        open_paper("latex-title", r"\texttt{FEROM}")
        expect(page.locator("#translation-paper-context")).to_have_text("FEROM")

        open_paper("neurips-2026-paper-a", "Paper A")
        page.locator("#services-url").fill("http://127.0.0.1:8000")
        page.locator("#services-token").fill("token-one")
        page.locator("#services-connect").click()
        expect(page.locator("#translation-workbench")).to_be_visible()
        expect(page.locator("#translation-paper-source")).to_have_text("将下载当前论文的 PDF 原文。")
        open_paper("latex-title", r"\texttt{FEROM}")
        expect(page.locator("#translation-paper-context")).to_have_text("FEROM")
        expect(page.locator("#translation-paper-source")).to_have_text("将下载当前论文的 PDF 原文。")
        open_paper("neurips-2026-paper-a", "Paper A")
        assert not page.locator("#services-connection-details").evaluate("element => element.open")
        expect(page.locator("#translation-tasks-section")).to_be_hidden()
        page.locator("#provider-url").fill("https://model.example.test/v1")
        page.locator("#provider-model").fill("fixture-model")
        page.locator("#provider-key").fill("fixture-key-one")
        page.locator("#translation-text-rights").check()

        page.locator("#translate-text").click()
        assert old_text_started.wait(5), "the first model request did not reach Services"
        open_paper("neurips-2026-paper-b", "Paper B")
        release_old_text.set()
        expect(page.locator("#translate-text")).to_be_enabled(timeout=5000)
        expect(page.locator("#translation-text-output")).to_be_hidden()
        assert "Stale result for Paper A" not in page.locator("#translation-dialog").inner_text()

        page.locator("#translate-text").click()
        expect(page.locator("#translation-text-output")).to_be_visible()
        expect(page.locator("#translation-text-title")).to_have_text("Translated: Paper B")
        expect(page.locator("#translation-source-title")).to_have_text("Paper B")
        expect(page.locator("#translation-source-abstract")).to_have_text("Abstract for Paper B")
        assert not page.locator("#model-settings-details").evaluate("element => element.open")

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
        assert not any(client == "client-two" and path in {"/v1/uploads", "/v1/translations"}
                       for client, path, _authorization in requests)
        assert not errors, errors
    finally:
        release_old_text.set()
        release_upload.set()
        context.close()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=3)
