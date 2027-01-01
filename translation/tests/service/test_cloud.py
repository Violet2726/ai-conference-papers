"""Cloud entry: no operator capabilities or untrusted provider responses cross the boundary."""

import base64
import json
import socket

import httpx
import pytest
from pydantic import SecretStr

from scisvc.cloud import dispatch, profile
from scisvc.errors import ServiceError
from scisvc.provider.gateway import ModelGateway, list_models
from scisvc.provider.profile import ProviderInput
from scisvc.security import PinnedTransport

PROFILE = {"base_url": "https://api.example.org/v1", "model": "a", "id": "test", "reasoning": False}
KEY = "test-for-isolation"
P = ProviderInput(model="a", api_key=SecretStr(KEY), base_url=PROFILE["base_url"])


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000",
        "https://127.0.0.1",
        "https://[::1]",
        "https://127.1",
        "https://localhost",
        "https://x.localhost",
        "https://x.internal",
        "https://a.b:80",
        "https://legal.org@evil.org",
        "https://legal.org#fragment",
        "https://legal.org/?q",
        "https://legal.org/%2e%2e/x",
        "https://legal.org/../x",
        "https://foo.test/chat/completions",
    ],
)
def test_no_local_or_ambiguous_profile(url):
    with pytest.raises((ValueError, ServiceError)):
        profile(dict(PROFILE, base_url=url), KEY)


async def test_no_synthetic_dns_or_mixed_answers(monkeypatch):
    item = profile(dict(PROFILE, synthetic_dns=True, requires_key=False), KEY)
    assert not item.synthetic_dns and item.requires_key
    for ip in ["192.168.1.1", "127.0.0.1", "::1", "169.254.169.254", "198.18.0.1", "fc00::2"]:
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda *_a, address=ip, **_k: [
                (None, None, None, None, (x, 443)) for x in ["1.1.1.1", address]
            ],
        )
        async with PinnedTransport(api_base=item.base_url) as transport:
            with pytest.raises(ServiceError, match=".*") as exc:
                await transport.handle_async_request(
                    httpx.Request("POST", item.base_url + "/chat/completions")
                )
            assert exc.value.code == "EGRESS_DENIED"


async def test_discovery_is_opt_in_pinned_and_filtered(monkeypatch):
    calls = []

    async def handler(self, req):
        calls.append(req)
        return httpx.Response(
            200, json={"data": [{"id": "b"}, {"id": "a"}, {"id": "b"}, {"id": KEY}, {}]}
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handler)
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("1.1.1.1", 443))]
    )
    assert await list_models(P) == ["a", "b"]
    assert len(calls) == 1 and calls[0].method == "GET"
    assert str(calls[0].url) == "https://1.1.1.1/v1/models"
    assert calls[0].extensions["sni_hostname"] == "api.example.org"
    assert calls[0].headers["authorization"] == "Bearer " + KEY
    for discovery, method, path in [
        (False, "GET", "models"),
        (True, "POST", "chat/completions"),
        (True, "GET", "other"),
    ]:
        async with PinnedTransport(api_base=P.base_url, list_models=discovery) as transport:
            with pytest.raises(ServiceError):
                await transport.handle_async_request(httpx.Request(method, P.base_url + "/" + path))
    assert len(calls) == 1


async def test_upstream_redirect_and_secret_echo_are_not_forwarded(monkeypatch):
    calls = []

    async def redirect(self, req):
        calls.append(req)
        if req.method == "GET":
            return httpx.Response(302, headers={"Location": "https://example.net"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "row: " + KEY}}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", redirect)
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("1.1.1.1", 443))]
    )
    data = {"action": "models", "profile": PROFILE, "key": KEY}
    async with httpx.AsyncClient() as client:
        result = await dispatch(data, client)
    assert result == {"code": "PROVIDER_REQUEST_REJECTED"} and "key" not in data
    async with ModelGateway(P) as gateway:
        with pytest.raises(ServiceError) as exc:
            await gateway.complete([{"role": "user", "content": "hello"}], request_kind="summary")
        assert KEY not in str(exc.value)
    assert len(calls) == 2


async def test_original_precedes_extraction(tmp_path):
    import hashlib

    from scisvc.cloud import _CloudCatalog
    from scisvc.config import Settings

    original = b"%PDF-1.7 full original bytes"
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=original))
    cfg = Settings(_env_file=None, data_dir=tmp_path, paper_pdf_host_allowlist="docs.example.org")
    catalog = _CloudCatalog(cfg, transport)
    workspace = tmp_path / "work.pdf"
    checksum, size = await catalog.download(
        {"pdf_url": "https://docs.example.org/paper.pdf"}, workspace
    )
    workspace.write_bytes(b"%PDF-1.7 re-rendered selection")
    assert catalog.original.read_bytes() == original
    assert (checksum, size) == (hashlib.sha256(original).hexdigest(), len(original))


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        ("connect", 2),
        ("limited", 2),
        ("timeout", 1),
        ("bad-gateway", 1),
        ("refused", 1),
        ("long-wait", 1),
    ],
)
async def test_safe_model_retry_boundaries(monkeypatch, condition, expected):
    import json

    calls = []

    async def handler(req):
        calls.append(json.loads(req.content))
        if len(calls) == 1:
            if condition == "connect":
                raise httpx.ConnectTimeout("private")
            if condition == "timeout":
                raise httpx.ReadTimeout("private")
            status = {"limited": 429, "bad-gateway": 502, "refused": 401, "long-wait": 429}[
                condition
            ]
            return httpx.Response(
                status,
                headers={"retry-after": "120" if condition == "long-wait" else "0"},
                text="private",
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": "完成"}}]})

    config = P.model_copy(update={"legacy_max_tokens": True, "json_mode": False})
    monkeypatch.setattr(
        "scisvc.provider.gateway.make_client",
        lambda _: httpx.AsyncClient(
            base_url=config.base_url + "/", transport=httpx.MockTransport(handler)
        ),
    )
    async with ModelGateway(config) as g:
        request = g.complete(
            [{"role": "user", "content": "abc"}], request_kind="glossary", json_mode=True
        )
        if expected == 1:
            with pytest.raises(ServiceError) as error:
                await request
            assert "private" not in repr(error.value)
        else:
            assert (await request)[0] == "完成"
        assert g.budget.usage().retries == expected - 1
        assert len(calls) == expected
        assert "max_tokens" in calls[0] and "response_format" not in calls[0]


async def test_explicit_resume_replays_only_exact_completed_inputs(tmp_path):
    from scisvc.cloud import checkpoint, restore
    from scisvc.provider.budget import CompletionUsage, RequestBudget
    from scisvc.renderer import SavedCompletions, _complete

    class TestGateway:
        budget = RequestBudget(P)
        calls = 0

        async def complete(self, *_, **kw):
            self.calls += 1
            return "译文", CompletionUsage(30, 10)

    g = TestGateway()
    state = SavedCompletions(None, {}, {})
    event = {
        "number": 1,
        "request_kind": "paragraph_batch",
        "json_mode": True,
        "messages": [{"role": "user", "content": "Private original"}],
    }
    assert (await _complete(g, event, 1, state))["content"] == "译文"
    blob = tmp_path / "cache"

    def storage(req):
        if req.method == "PUT":
            blob.write_bytes(req.content)
            return httpx.Response(201)
        return httpx.Response(200, content=blob.read_bytes())

    url = "https://blob.example.org/test"
    async with httpx.AsyncClient(transport=httpx.MockTransport(storage)) as c:
        saved = await checkpoint(c, url, state)
        assert not blob.exists()
        payload = base64.b64decode(saved["content"]).decode()
        assert "Private original" not in payload and KEY not in payload
        ref = dict(saved, source_sha256="a" * 64)
        loaded = await restore(c, ref)
        assert (await _complete(g, event, 1, loaded))["output"] == 0
        assert g.calls == 1 and g.budget.usage().reused == 1
        assert (await _complete(g, {**event, "json_mode": False}, 1, loaded))["output"] == 10
        assert g.calls == 2
        other = await restore(c, ref)
        with pytest.raises(ServiceError) as mismatch:
            await _complete(g, {**event, "json_mode": False}, 1, other)
        assert mismatch.value.code == "RESUME_MISMATCH" and g.calls == 2
        glossary = {
            **event,
            "request_kind": "glossary",
            "messages": [
                {"role": "system", "content": "Build terms"},
                {"role": "user", "content": "A B"},
            ],
        }
        first = SavedCompletions(None, {}, {})
        await _complete(g, glossary, 1, first)
        second = SavedCompletions("a" * 64, first.saved, {})
        glossary["messages"][1]["content"] = "B A"
        assert (await _complete(g, glossary, 1, second))["output"] == 0
        assert g.calls == 3
        with pytest.raises(ServiceError):
            await restore(c, {**ref, "content": "corrupt"})
        with pytest.raises(ServiceError):
            await restore(c, {**ref, "count": ref["count"] + 1})
        with pytest.raises(ServiceError):
            await restore(c, {**ref, "url": url})

        state.saved["b" * 64] = "word" * (512 * 1024 // 4)
        large = await checkpoint(c, url, state)
        assert "content" not in large and blob.stat().st_size == large["bytes"]
        ref = dict(large, url=url, source_sha256="a" * 64)
        assert (await restore(c, ref)).previous == state.saved
        blob.write_bytes(b"corrupt")
        with pytest.raises(ServiceError) as err:
            await restore(c, ref)
        assert err.value.code == "RESUME_UNAVAILABLE"


def test_ranges_are_continuous_and_ordered():
    from scisvc.models import PageRange

    assert PageRange(first=2, last=801).last == 801
    for first, last in [(1, 2**31), (3, 1), (0, 4), (True, 3), (3.1, 9)]:
        with pytest.raises(ValueError):
            PageRange(first=first, last=last)


async def test_checkpoint_boundary_never_reissues_completed_or_uncertain_calls():
    from scisvc.provider.budget import CompletionUsage, RequestBudget
    from scisvc.renderer import SavedCompletions, _complete

    class Gateway:
        budget = RequestBudget(P)
        calls = 0

        async def complete(self, *_, **kwargs):
            self.calls += 1
            if self.calls == 3:
                raise ServiceError("PROVIDER_TIMEOUT", "Timeout", 504)
            return f"result {self.calls}", CompletionUsage(10, 5)

    gateway = Gateway()
    recorded = []
    state = SavedCompletions(None, {}, {}, persist=recorded.append)

    def event(n):
        return {
            "number": n,
            "request_kind": "paragraph_repair",
            "json_mode": False,
            "messages": [{"role": "user", "content": "identical"}],
        }

    for n in (1, 2):
        assert (await _complete(gateway, event(n), n, state))["content"] == f"result {n}"
    assert [len(d) for d in recorded] == [1, 2]
    state.pause_at = 0
    with pytest.raises(ServiceError) as pause:
        await _complete(gateway, event(3), 3, state)
    assert pause.value.code == "CHECKPOINT_READY"
    assert gateway.calls == 2
    restored = SavedCompletions("0" * 64, recorded[-1], {})
    for n in (1, 2):
        reused = await _complete(gateway, event(n), n, restored)
        assert reused["content"] == f"result {n}" and reused["output"] == 0
    with pytest.raises(ServiceError) as unknown:
        await _complete(gateway, event(3), 3, restored)
    assert unknown.value.code == "PROVIDER_TIMEOUT"
    assert gateway.calls == 3 and restored.fresh == 0 and len(restored.checkpoint()) == 2


async def test_uncertain_parallel_request_takes_priority_over_a_clean_pause():
    import asyncio

    from scisvc.renderer import _reply
    from scisvc.sandbox import failure

    async def abort(code):
        await asyncio.sleep(0)
        raise failure(code)

    pending = [asyncio.create_task(abort(c)) for c in ("CHECKPOINT_READY", "PROVIDER_TIMEOUT")]
    with pytest.raises(ServiceError) as error:
        await _reply(pending, None)
    assert not pending
    assert error.value.code == "PROVIDER_TIMEOUT"


async def test_channel_waits_for_an_already_billed_neighbour():
    import asyncio

    from scisvc.renderer import _reply
    from scisvc.sandbox import failure

    saved = []

    async def pause():
        raise failure("CHECKPOINT_READY")

    async def completed():
        await asyncio.sleep(0.01)
        saved.append(1)
        return {"number": 2}

    pending = [asyncio.create_task(pause()), asyncio.create_task(completed())]
    with pytest.raises(ServiceError) as error:
        await _reply(pending, None)
    assert not pending and saved == [1]
    assert error.value.code == "CHECKPOINT_READY"


def test_progress_uses_actual_selected_pages_in_an_uneven_final_part():
    from scisvc.renderer import PageSelection, part_progress

    pages = PageSelection(6, 27)
    first, detail = part_progress(
        {"part": 1, "percent": 51, "blocks_done": 30, "blocks_total": 60}, pages
    )
    assert 44 < first < 46
    assert detail == dict(
        part_first=6, part_last=25, page_count=22, blocks_done=30, blocks_total=60
    )
    final, detail = part_progress({"part": 2, "percent": 15}, pages)
    assert 86 < final < 88
    assert detail == dict(part_first=26, part_last=27, page_count=22)
    with pytest.raises(ServiceError):
        part_progress({"part": 3, "percent": 0}, pages)


def test_native_parser_diagnostics_do_not_corrupt_worker_frames():
    import subprocess
    import sys

    script = """
import os
from scisvc.channel import protocol_output
with protocol_output() as stream:
    os.write(1,b'native parser warning')
    print('another diagnostic')
    print('frame',file=stream)
"""
    output = subprocess.check_output([sys.executable, "-c", script])
    assert output == b"frame\n"


def test_renderer_routes_replies_by_number_and_releases_the_ready_callback(monkeypatch):
    import sys
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue
    from types import SimpleNamespace

    from scisvc.channel import WorkerChannel

    incoming, outgoing = Queue(), Queue()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(readline=lambda _: incoming.get(timeout=4)))
    channel = WorkerChannel(outgoing.put)

    def answer(n):
        incoming.put(json.dumps(dict(number=n, content=f"result {n}", input=n, output=n * 2)))

    with ThreadPoolExecutor(2) as pool:
        slow = pool.submit(channel.complete, [], request_kind="paragraph_batch")
        assert outgoing.get(timeout=2)["number"] == 1
        for n in (2, 3):
            fast = pool.submit(channel.complete, [], request_kind="paragraph_batch")
            assert outgoing.get(timeout=2)["number"] == n
            answer(n)
            text, usage = fast.result(timeout=2)
            assert text == f"result {n}" and usage.total_tokens == n * 3 and not slow.done()
        answer(1)
        assert slow.result(timeout=2)[0] == "result 1"
        assert not channel.pending


@pytest.mark.parametrize("reply", ['{"number":1}', '{"number":false}', '{"number":5}', "", "[]"])
def test_bad_channel_reply_releases_all_waiters(monkeypatch, reply):
    import io
    import sys

    from scisvc.channel import WorkerChannel

    monkeypatch.setattr(sys, "stdin", io.StringIO(reply))
    sent = []
    channel = WorkerChannel(sent.append)
    for _ in range(2):
        with pytest.raises(ServiceError) as error:
            channel.complete([], request_kind="paragraph_batch")
        assert error.value.code == "MODEL_CHANNEL_INVALID"
    assert len(sent) == 1


async def test_fast_batch_reaches_renderer_while_first_batch_is_in_flight():
    import asyncio
    from types import SimpleNamespace

    from scisvc.renderer import _reply

    gate = asyncio.Event()

    async def deliver(n):
        if n == 1:
            await gate.wait()
        return {"number": n}

    buffer = bytearray()
    pipe = SimpleNamespace(write=buffer.extend, drain=lambda: asyncio.sleep(0))
    pending = [asyncio.create_task(deliver(n)) for n in (1, 2)]
    await asyncio.wait_for(_reply(pending, pipe), 2)
    assert json.loads(buffer) == {"number": 2} and len(pending) == 1
    gate.set()
    buffer.clear()
    await _reply(pending, pipe)
    assert json.loads(buffer) == {"number": 1} and not pending


async def test_ambiguous_request_also_wins_over_an_unrelated_rejection():
    import asyncio

    from scisvc.renderer import _reply
    from scisvc.sandbox import failure

    async def abort(code):
        await asyncio.sleep(0)
        raise failure(code)

    pending = [
        asyncio.create_task(abort(c))
        for c in ("CHECKPOINT_READY", "MODEL_OUTPUT_INVALID", "PROVIDER_TIMEOUT")
    ]
    with pytest.raises(ServiceError) as error:
        await _reply(pending, None)
    assert not pending and error.value.code == "PROVIDER_TIMEOUT"


def test_blank_completions_cannot_be_resumed():
    from scisvc.renderer import SavedCompletions

    with pytest.raises(ValueError, match="Incomplete response checkpoint"):
        SavedCompletions.from_checkpoint("digest", {"a" * 64: " \n"}, 1)


@pytest.mark.parametrize("response", ["metered", "unreported", "timeout", "refusal"])
async def test_glossary_stops_once_and_replays_only_acknowledged_truncation(monkeypatch, response):
    from scisvc.renderer import SavedCompletions, _complete

    sent = []

    async def handler(req):
        sent.append(json.loads(req.content)["max_completion_tokens"])
        if response == "timeout":
            raise httpx.ReadTimeout("unknown after dispatch")
        message = {"content": "untrusted partial text"}
        if response == "refusal":
            message["refusal"] = "declined"
        body = {"choices": [{"finish_reason": "length", "message": message}]}
        if response == "metered":
            body["usage"] = {"prompt_tokens": 5078, "completion_tokens": sent[-1]}
        return httpx.Response(200, json=body)

    monkeypatch.setattr(
        "scisvc.provider.gateway.make_client",
        lambda _: httpx.AsyncClient(
            base_url=P.base_url + "/", transport=httpx.MockTransport(handler)
        ),
    )
    event = {
        "number": 1,
        "messages": [
            {"role": "system", "content": "Choose recurring terms."},
            {"role": "user", "content": "Extract from a long document. " * 700},
        ],
        "json_mode": False,
        "request_kind": "glossary",
    }
    checkpoints = []
    memory = SavedCompletions("digest", {}, {}, persist=checkpoints.append)
    async with ModelGateway(P) as gw:
        if response in {"timeout", "refusal"}:
            with pytest.raises(ServiceError) as err:
                await _complete(gw, event, 1, memory)
            assert err.value.code == (
                "MODEL_REFUSED" if response == "refusal" else "PROVIDER_TIMEOUT"
            )
            assert not checkpoints and not memory.saved
        else:
            reply = {"number": 1, "error": "MODEL_OUTPUT_TRUNCATED"}
            assert await _complete(gw, event, 1, memory) == reply
            assert memory.by_kind == {"glossary": 1}
            assert "untrusted" not in str(checkpoints)
            assert gw.budget.usage().unreported_requests == (response == "unreported")
            if response == "metered":
                assert gw.budget.reserved_tokens == (5078, 4096)
            else:
                assert gw.budget.reserved_tokens[0] > 20000
                assert gw.budget.usage().completion_tokens is None
            restored = SavedCompletions.from_checkpoint("digest", checkpoints[0], 1)
            assert await _complete(gw, event, 1, restored) == reply
            assert gw.budget.usage().reused == 1
        assert sent == [4096]
        assert gw.budget.usage().model_requests == 1
        assert gw.budget.usage().retries == 0


async def test_provider_retry_after_pauses_sibling_rows_before_reserving_usage(monkeypatch):
    import asyncio
    from time import monotonic

    calls = []
    refused = asyncio.Event()

    async def reply(req):
        calls.append((json.loads(req.content)["messages"][0]["content"], monotonic()))
        if len(calls) == 1:
            refused.set()
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr(
        "scisvc.provider.gateway.make_client",
        lambda p: httpx.AsyncClient(
            base_url=p.base_url + "/", transport=httpx.MockTransport(reply)
        ),
    )
    async with ModelGateway(P) as gateway:

        def send(value):
            return gateway.complete(
                [{"role": "user", "content": value}], request_kind="paragraph_batch"
            )

        first = asyncio.create_task(send("first"))
        await asyncio.wait_for(refused.wait(), 2)
        second = asyncio.create_task(send("second"))
        try:
            await asyncio.sleep(0.1)
            pending = gateway.budget.usage().model_requests
            await asyncio.wait_for(asyncio.gather(first, second), 3)
        finally:
            for task in (first, second):
                task.cancel()
            await asyncio.gather(first, second, return_exceptions=True)
        assert pending == 1
        assert gateway.budget.usage().model_requests == 2
        assert gateway.budget.usage().retries == 1
    assert sorted(x for x, _ in calls) == ["first", "first", "second"]
    assert min(t for _, t in calls[1:]) - calls[0][1] >= 0.98


@pytest.mark.parametrize(
    "case",
    [
        "expanded",
        "again",
        "legacy",
        "unknown usage",
        "blank reply",
        "unused space",
        "disconnect",
        "partial bill",
        "request budget",
        "output budget",
        "small ceiling",
        "cost budget",
        "rate ceiling",
    ],
)
async def test_only_metered_size_exhaustion_can_expand_an_estimate_once(monkeypatch, case):
    from scisvc.renderer import SavedCompletions, _complete

    sent = []
    limits = {
        "request budget": {"max_model_requests": 1},
        "output budget": {"max_completion_tokens": 8100},
        "small ceiling": {"max_output_tokens_per_request": 3450},
        "cost budget": {
            "input_usd_per_million_tokens": 1,
            "output_usd_per_million_tokens": 1,
            "max_cost_usd": 0.006,
        },
        "rate ceiling": {"max_tokens_per_minute": 4096 + 32 + len("abc")},
        "legacy": {"legacy_max_tokens": True},
    }
    config = P.model_copy(update=limits.get(case, {}))
    field = "max_tokens" if config.legacy_max_tokens else "max_completion_tokens"

    async def handler(req):
        limit = json.loads(req.content)[field]
        sent.append(limit)
        if case == "blank reply":
            message = {"finish_reason": "stop", "message": {"content": " \n"}}
            usage = {"completion_tokens": 2, "prompt_tokens": 11}
            return httpx.Response(200, json={"choices": [message], "usage": usage})
        if len(sent) == 1 or case == "again":
            msg = {"content": "partial"}
            usage = {"completion_tokens": limit - int(case == "unused space"), "prompt_tokens": 17}
            if case == "unknown usage":
                del usage["prompt_tokens"]
            return httpx.Response(
                200, json={"choices": [{"finish_reason": "length", "message": msg}], "usage": usage}
            )
        if case == "disconnect":
            raise httpx.ReadTimeout("unknown after dispatch")
        usage = {} if case == "partial bill" else {"completion_tokens": 20, "prompt_tokens": 18}
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": "whole"}}],
                "usage": usage,
            },
        )

    monkeypatch.setattr(
        "scisvc.provider.gateway.make_client",
        lambda _: httpx.AsyncClient(
            base_url=config.base_url + "/", transport=httpx.MockTransport(handler)
        ),
    )
    event = {
        "number": 1,
        "messages": [{"role": "user", "content": "abc"}],
        "json_mode": False,
        "request_kind": "paragraph_batch",
    }
    first = min(4096, config.max_output_tokens_per_request)
    memory = SavedCompletions("digest", {}, {})
    async with ModelGateway(config) as gw:
        if case in {"expanded", "legacy", "partial bill"}:
            result = await _complete(gw, event, 1, memory)
            assert result["content"] == "whole"
            assert list(memory.saved.values()) == ["whole"]
            if case == "partial bill":
                assert gw.budget.usage().status == "partial" and result["output"] is None
            else:
                assert result["input"] == 35 and result["output"] == first + 20
                assert gw.budget.reserved_tokens == (35, first + 20)
            restored = SavedCompletions("digest", memory.checkpoint(), {})
            assert (await _complete(gw, event, 1, restored))["content"] == "whole"
            assert gw.budget.usage().reused == 1
        else:
            with pytest.raises(ServiceError) as err:
                await _complete(gw, event, 1, memory)
            expected = {
                "disconnect": "PROVIDER_TIMEOUT",
                "blank reply": "MODEL_OUTPUT_INVALID",
            }.get(case, "MODEL_OUTPUT_TRUNCATED")
            assert err.value.code == expected
            assert not memory.saved
            if case == "blank reply":
                assert gw.budget.reserved_tokens == (11, 2)
        expanded = case in {"expanded", "again", "legacy", "disconnect", "partial bill"}
        assert sent == ([first, 8192] if expanded else [first])
        assert gw.budget.usage().model_requests == len(sent)
        assert gw.budget.usage().retries == len(sent) - 1
