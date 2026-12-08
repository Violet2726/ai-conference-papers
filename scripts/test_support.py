"""Local-only fixtures for deterministic service and container acceptance tests.

The model returns Chinese-prefixed source text to verify API protocol, budgeting,
placeholder round-trips, and PDF generation. It does not evaluate translation quality.
"""

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pymupdf


def paper_pdf() -> bytes:
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((40, 45), "A Bayesian Method for Robust Classification", fontsize=16)
    left = (
        "We study uncertainty in image classification and test a two-column layout. "
        "The method does not establish causality. The observed rate is 95% at 3 ms. "
        "The objective is $L_{total}=0.05$ and the cited baseline is [12]."
    )
    right = (
        "Our experiments report 1.25 J per sample and 10^3 observations. "
        "The conclusion remains uncertain and does not imply a causal effect. "
        "We compare the result with a calibrated neural network and dataset benchmark."
    )
    page.insert_textbox((40, 90, 280, 700), left, fontsize=10)
    page.insert_textbox((320, 90, 570, 700), right, fontsize=10)
    payload = document.tobytes()
    document.close()
    return payload


class LocalOpenAIModel:
    """Deterministic protocol fixture; it is deliberately not a translator."""

    _MARKER = re.compile(r"⟪SVC(?:[0-9a-f]+-\d{4}|[a-z]{12})⟫")

    @classmethod
    def _fixture_translation(cls, source: str) -> str:
        markers = cls._MARKER.findall(source)
        suffix = " " + " ".join(markers) if markers else ""
        plain_length = len(cls._MARKER.sub("", source))
        target_length = max(8, int(plain_length * 0.25))
        text = "确定性测试译文。"
        while len(text) < target_length:
            text += "语义内容占位。"
        return text + suffix

    def __init__(
        self,
        delay_seconds: float = 0,
        bind_host: str = "127.0.0.1",
        advertised_host: str | None = None,
        echo_source: bool = False,
    ):
        self.requests: list[dict] = []
        self.responses: list[str] = []
        self.lock = threading.Lock()
        self.delay_seconds = delay_seconds
        self.echo_source = echo_source
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["content-length"])))
                with owner.lock:
                    owner.requests.append(request)
                if owner.delay_seconds:
                    time.sleep(owner.delay_seconds)
                answer = owner.answer(request)
                with owner.lock:
                    owner.responses.append(answer)
                response = {
                    "id": f"local-{len(owner.requests)}",
                    "object": "chat.completion",
                    "created": 1,
                    "model": request["model"],
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": answer},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": max(1, len(json.dumps(request)) // 4),
                        "completion_tokens": max(1, len(answer) // 3),
                        "total_tokens": max(2, len(json.dumps(request)) // 4 + len(answer) // 3),
                    },
                }
                data = json.dumps(response, ensure_ascii=False).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, _format, *_args):
                return

        self.server = ThreadingHTTPServer((bind_host, 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host = advertised_host or bind_host
        self.base_url = f"http://{host}:{self.server.server_port}/v1"

    def answer(self, request: dict) -> str:
        messages = request["messages"]
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = next((m["content"] for m in messages if m["role"] == "user"), "")
        if "Translate titles and abstracts faithfully" in system:
            source = json.loads(user)
            return json.dumps(
                {
                    "title": LocalOpenAIModel._fixture_translation(source["title"]),
                    "abstract": LocalOpenAIModel._fixture_translation(source["abstract"]),
                },
                ensure_ascii=False,
            )
        if "Translate the source sentence faithfully" in system:
            return json.dumps(
                {
                    "translation": "该结果没有证明因果关系，证据仍存在不确定性。 "
                    "SERVICE-CHECK-UNCERTAINTY"
                },
                ensure_ascii=False,
            )
        if "previous candidate failed" in system.casefold():
            repair = json.loads(user)
            return json.dumps({"translation": repair["candidate"]}, ensure_ascii=False)
        if "Repair protected markers only" in system:
            repair = json.loads(user)
            candidate = repair["candidate"]
            if isinstance(candidate, dict):
                return json.dumps(candidate, ensure_ascii=False)
            return json.dumps({"output": candidate}, ensure_ascii=False)
        if "Return ONLY a valid JSON array." in user and "Input Text:" in user:
            return "[]"
        if "## Here is the input:" in user:
            source = json.loads(user.rsplit("## Here is the input:", 1)[1])
            return json.dumps(
                [
                    {
                        "id": item["id"],
                        "output": (
                            "简体中文译文：" + item["input"]
                            if self.echo_source
                            else self._fixture_translation(item["input"])
                        ),
                    }
                    for item in source
                ],
                ensure_ascii=False,
            )
        if "Now translate the following text:\n\n" in user:
            source = user.rsplit("Now translate the following text:\n\n", 1)[1]
            if self.echo_source:
                return "简体中文译文：" + source
            return LocalOpenAIModel._fixture_translation(source)
        return "确定性测试译文。"

    def close(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()
