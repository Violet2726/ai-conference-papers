"""Local-only protocol server and fixed PDF reference specimens."""

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from scisvc.classification.annotations import _is_legal_notice, is_code_fragment
from scisvc.classification.people import has_readable_prose, is_affiliation_line, is_author_line
from scisvc.protection import protect
from scisvc.text_shape import MARKER_PATTERN


def paper_pdf() -> bytes:
    import pymupdf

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
        "The results include, e.g., calibration quality and uncertainty estimates. "
        "The conclusion remains uncertain and does not imply a causal effect. "
        "We compare the result with a calibrated neural network and dataset benchmark."
    )
    page.insert_textbox((40, 90, 280, 700), left, fontsize=10)
    page.insert_textbox((320, 90, 570, 700), right, fontsize=10)
    payload = document.tobytes()
    document.close()
    return payload


def reference_papers() -> list[dict]:
    fixture = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "reference_papers.json"
    return json.loads(fixture.read_text(encoding="utf-8"))["papers"]


def reference_paper_pdf(paper: dict) -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_textbox(
        (20, 34, 592, 102), paper["title"], fontsize=12, align=pymupdf.TEXT_ALIGN_CENTER
    )
    page.insert_textbox(
        (42, 108, 570, 132),
        ", ".join(paper["authors"]),
        fontsize=10,
        align=pymupdf.TEXT_ALIGN_CENTER,
    )
    page.insert_textbox((42, 150, 570, 174), "Abstract", fontsize=12, fontname="hebo")
    page.insert_textbox((42, 180, 570, 652), paper["abstract"], fontsize=10)
    footer = pymupdf.Rect(42, 680, 570, 758)
    page.insert_textbox(
        footer,
        f"{paper['publication_line']} Source: {paper['source_url']}",
        fontsize=7,
    )
    page.insert_link({"kind": pymupdf.LINK_URI, "from": footer, "uri": paper["source_url"]})
    payload = document.tobytes()
    document.close()
    return payload


class LocalOpenAIModel:
    """Local protocol endpoint containing only fixed reference translations."""

    _MARKER = MARKER_PATTERN
    _REFERENCE_TRANSLATIONS = {
        "A Bayesian Method for Robust Classification": "一种用于稳健分类的贝叶斯方法",
        "A Bayesian method": "一种贝叶斯方法",
        "Abstract": "摘要",
        (
            "We study uncertainty in classification and show that it does not establish "
            "causality in the observed experiment."
        ): "我们研究分类任务中的不确定性，并表明在所观察的实验中，结果并未确立因果关系。",
        (
            "We study uncertainty in image classification and test a two-column layout. "
            "The method does not establish causality. The observed rate is ⟪M0⟫ at ⟪M1⟫ "
            "⟪M2⟫. The objective is ⟪M3⟫ and the cited baseline is ⟪M4⟫."
        ): (
            "我们研究图像分类中的不确定性，并测试双栏排版。该方法并不能证明因果关系。"
            "观测到的速率为⟪M0⟫，对应时间为⟪M1⟫ ⟪M2⟫。目标函数为⟪M3⟫，"
            "所比较的基线方法见引文⟪M4⟫。"
        ),
        (
            "Our experiments report ⟪M0⟫ ⟪M1⟫ per sample and ⟪M2⟫ observations. "
            "The results include, e.g., calibration quality and uncertainty estimates. "
            "The conclusion remains uncertain and does not imply a causal effect. "
            "We compare the result with a calibrated neural network and dataset benchmark."
        ): (
            "我们的实验报告每个样本的能量消耗为⟪M0⟫ ⟪M1⟫，并基于⟪M2⟫次观测进行评估。"
            "结果还包括校准质量和不确定性估计。"
            "结论仍存在不确定性，且这些结果并不意味着存在因果效应。我们将该结果与经过"
            "校准的神经网络以及数据集基准进行了比较。"
        ),
    }

    @classmethod
    def _canonical_text(cls, source: str) -> str:
        index = 0

        def replace_marker(_match):
            nonlocal index
            marker = f"⟪M{index}⟫"
            index += 1
            return marker

        value = cls._MARKER.sub(replace_marker, source)
        value = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", value)
        return re.sub(r"\s+", " ", value).strip()

    def _reference_translation(self, source: str) -> str:
        if self._MARKER.fullmatch(source.strip()):
            return source.strip()
        markers = self._MARKER.findall(source)
        if (
            len(markers) == 8
            and "The observed rate is" in source
            and "The objective is" in source
            and "the cited baseline is" in source
        ):
            return (
                "我们研究图像分类中的不确定性，并测试双栏排版。"
                "该方法并未证明因果关系。观测到的速率为"
                f"{markers[0]}，对应时间为{markers[1]} {markers[2]}。"
                f"目标函数为${markers[3]}{markers[4]}{{total}}{markers[5]}.{markers[6]}$，"
                f"所比较的基线方法见引文{markers[7]}。"
            )
        key = self._canonical_text(source)
        try:
            translated = self.reference_translations[key]
        except KeyError:
            if (
                is_author_line(source)
                or is_affiliation_line(source)
                or is_code_fragment(source)
                or _is_legal_notice(source)
                or not has_readable_prose(source)
            ):
                if is_author_line(source):
                    return f"作者：{source.strip()}"
                return source
            with self.lock:
                self.unmatched_sources.append(key)
            raise ValueError(
                "No fixed reference translation is registered for this passage"
            ) from None
        for index, marker in enumerate(self._MARKER.findall(source)):
            translated = translated.replace(f"⟪M{index}⟫", marker)
        if re.search(r"⟪M\d+⟫", translated):
            raise ValueError("The fixed reference map has an unmatched protected marker")
        return translated

    def __init__(
        self,
        delay_seconds: float = 0,
        bind_host: str = "127.0.0.1",
        advertised_host: str | None = None,
        echo_source: bool = False,
        reference_papers: list[dict] | None = None,
        authentication_error: bool = False,
    ):
        self.requests: list[dict] = []
        self.responses: list[str] = []
        self.lock = threading.Lock()
        self.unmatched_sources: list[str] = []
        self.delay_seconds = delay_seconds
        self.echo_source = echo_source
        self.authentication_error = authentication_error
        self.reference_translations = dict(self._REFERENCE_TRANSLATIONS)
        for paper in reference_papers or []:
            self._register_reference(paper["title"], paper["title_zh"])
            self._register_reference("Abstract", "摘要")
            self._register_reference(paper["abstract"], paper["abstract_zh"])
            if paper.get("publication_line"):
                footer = paper["publication_line"]
                if paper.get("source_url"):
                    footer += f" Source: {paper['source_url']}"
                # Publication and rights lines are preserved verbatim in the
                # fixed-reference PDF; they are not translation samples.
                self._register_reference(footer, footer)
        self.response_status = 200
        self.usage_reporting = "complete"
        self.active_requests = 0
        self.peak_active_requests = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["content-length"])))
                with owner.lock:
                    owner.requests.append(request)
                    owner.active_requests += 1
                    owner.peak_active_requests = max(
                        owner.peak_active_requests, owner.active_requests
                    )
                try:
                    if owner.delay_seconds:
                        time.sleep(owner.delay_seconds)
                    if owner.response_status != 200:
                        self.send_response(owner.response_status)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    if owner.authentication_error:
                        data = json.dumps(
                            {
                                "error": {
                                    "message": "Invalid API key",
                                    "type": "authentication_error",
                                    "code": "invalid_api_key",
                                }
                            }
                        ).encode()
                        self.send_response(401)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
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
                            "total_tokens": max(
                                2, len(json.dumps(request)) // 4 + len(answer) // 3
                            ),
                        },
                    }
                    if owner.usage_reporting == "missing_usage":
                        response.pop("usage")
                    elif owner.usage_reporting == "partial_usage":
                        response["usage"] = {"prompt_tokens": response["usage"]["prompt_tokens"]}
                    data = json.dumps(response, ensure_ascii=False).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    # The recovery test terminates its own API while a response is pending.
                    return
                finally:
                    with owner.lock:
                        owner.active_requests -= 1

            def log_message(self, _format, *_args):
                return

        self.server = ThreadingHTTPServer((bind_host, 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host = advertised_host or bind_host
        self.base_url = f"http://{host}:{self.server.server_port}/v1"

    def _register_reference(self, source: str, translated: str) -> None:
        protected, spans = protect(source)
        template = translated
        for index, original in enumerate(spans.values()):
            if original not in template:
                raise ValueError("A manual reference changed a protected source span")
            template = template.replace(original, f"⟪M{index}⟫", 1)
        self.reference_translations[self._canonical_text(protected)] = template

    def answer(self, request: dict) -> str:
        messages = request["messages"]
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = next((m["content"] for m in messages if m["role"] == "user"), "")
        try:
            source = json.loads(user)
        except json.JSONDecodeError:
            source = None
        if isinstance(source, dict) and source.keys() == {"title", "abstract"}:
            return json.dumps(
                {
                    "title": self._reference_translation(source["title"]),
                    "abstract": self._reference_translation(source["abstract"]),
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
        if "checking glossary renderings" in system:
            return "[]"
        if "paper terminology glossary" in system:
            terms = []
            if "Bayesian method" in user:
                terms.append({"src": "Bayesian method", "tgt": "贝叶斯方法"})
            if "calibration quality" in user:
                terms.append({"src": "calibration quality", "tgt": "校准质量"})
            return json.dumps(terms, ensure_ascii=False)
        if "## Here is the input:" in user:
            source = self._trailing_rows(user)
            return json.dumps(
                [
                    {
                        "id": item["id"],
                        "output": (
                            "简体中文译文：" + item["input"]
                            if self.echo_source
                            else self._reference_translation(item["input"])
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
            return self._reference_translation(source)
        return "受控协议检查响应。"

    @staticmethod
    def _trailing_rows(prompt: str) -> list[dict]:
        delimiter = "## Here is the input:"
        for start in reversed(
            [match.start() for match in re.finditer(re.escape(delimiter), prompt)]
        ):
            candidate = prompt[start + len(delimiter) :].lstrip()
            try:
                rows, consumed = json.JSONDecoder().raw_decode(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(rows, list) and candidate[consumed:].strip() == "":
                return rows
        raise ValueError("The request did not end in a paragraph array")

    def close(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()
