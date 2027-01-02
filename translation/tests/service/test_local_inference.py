"""Local developer tooling has no path to a metered inference endpoint."""

import hashlib
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from scripts import benchmark_checkpoint, live_regression, public_benchmark
from scripts.inference import BUILD, Download, cpu_threads


@pytest.mark.skipif(os.name != "posix", reason="loopback studies use POSIX signals")
def test_stopping_loopback_process_removes_private_work_directory(monkeypatch, tmp_path):
    from scripts.live_acceptance import session

    monkeypatch.setenv("TMPDIR", str(tmp_path))
    args = SimpleNamespace(port=8000, model="offline", pdf=None, record_benchmark=False)
    # Opening an authenticated session exercises the real uvicorn
    # shutdown path. No inference request leaves the process.
    with session(args):
        (store,) = tmp_path.glob("scisvc-local-*")
        assert (store / "service.sqlite3").is_file()
    assert not store.exists()


def test_nonterminal_usage_is_a_separate_snapshot_with_no_identifiers(tmp_path):
    from scripts.live_acceptance import observe

    task = dict(
        id="not-public",
        source={"upload_id": "not-public"},
        progress={"stage": "translate", "percent": 16.3},
        usage={"status": "partial", "model_requests": 2, "unreported_requests": 1},
    )
    observe(tmp_path, task, 15.554)
    path = tmp_path / "last-observation.json"
    sample = json.loads(path.read_text())
    assert "not-public" not in path.read_text()
    assert sample["observed_seconds"] == 15.55
    assert sample["usage"]["unreported_requests"] == 1
    assert sample["usage"]["total_tokens"] is None
    assert not (tmp_path / "paper.json").exists()
    task["usage"]["reused"] = 3
    observe(tmp_path, task, 23)
    assert json.loads(path.read_text())["usage"]["reused"] == 3
    assert list(tmp_path.iterdir()) == [path]


async def test_reading_a_settled_reply_cannot_reenable_a_retired_dispatch(tmp_path):
    from scisvc.errors import ServiceError
    from scisvc.renderer import _complete

    digest = public_benchmark.PUBLIC_PAPERS["article"]["sha256"]
    history = {
        "source_sha256": digest,
        "completed": {"marker_repair": 1},
        "replies": {"a" * 64: "settled"},
    }
    file = tmp_path / "checkpoint.json"
    history["sha256"] = benchmark_checkpoint.fingerprint(history)
    file.write_text(json.dumps(history))
    memory = benchmark_checkpoint.read(digest, file, resume=True)
    event = {
        "number": 1,
        "request_kind": "marker_repair",
        "json_mode": True,
        "messages": [{"role": "user", "content": "untrusted"}],
    }
    with pytest.raises(ServiceError) as failure:
        await _complete(SimpleNamespace(), event, 1, memory)
    assert failure.value.code == "MODEL_CHANNEL_INVALID"
    assert memory.checkpoint() == history["replies"] and memory.fresh == 0


async def test_dispatch_report_matches_overlapping_calls_and_excludes_replay(tmp_path, monkeypatch):
    import asyncio
    from dataclasses import asdict

    import httpx

    from scisvc.errors import ServiceError
    from scisvc.provider.gateway import ModelGateway
    from scisvc.provider.profile import ProviderInput
    from scisvc.renderer import _complete

    sample = public_benchmark.PUBLIC_PAPERS["article"]
    checksum = sample["sha256"]
    out = tmp_path / "checkpoint.json"

    async def submit(*args, memory):
        return memory

    manager = SimpleNamespace(submit=submit)
    benchmark_checkpoint.record_benchmark(manager, checksum, out)
    memory = await manager.submit("owner", "id", SimpleNamespace(kind="pdf"), "sensitive")
    matched = asyncio.Event()

    async def reply(request):
        prompt = json.loads(request.content)["messages"][0]["content"]
        if prompt == "long glossary":
            await asyncio.wait_for(matched.wait(), timeout=5)
            count, finish = {"prompt_tokens": 19, "completion_tokens": 1024}, "length"
        elif prompt == "private source":
            matched.set()
            count, finish = {"prompt_tokens": 47, "completion_tokens": 21}, "stop"
        elif prompt == "partial":
            count, finish = {"completion_tokens": 22}, "stop"
        else:
            raise httpx.ReadTimeout("unknown")
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": finish, "message": {"content": "draft"}}],
                "usage": count,
            },
        )

    def request(n, kind, text):
        return dict(
            number=n, request_kind=kind, json_mode=False, messages=[dict(role="user", content=text)]
        )

    monkeypatch.setattr(
        "scisvc.provider.gateway.make_client",
        lambda p: httpx.AsyncClient(
            base_url=p.base_url + "/", transport=httpx.MockTransport(reply)
        ),
    )
    provider = ProviderInput(
        base_url="http://127.0.0.1:8000/v1",
        model="probe",
        api_key="sensitive",
        max_parallel_requests=2,
    )
    first = request(1, "glossary", "long glossary")
    second = request(2, "paragraph_batch", "private source")
    async with ModelGateway(provider, observe_dispatch=memory.observe_dispatch) as gateway:
        await asyncio.gather(
            _complete(gateway, first, 1, memory), _complete(gateway, second, 2, memory)
        )
        await _complete(gateway, request(3, "paragraph_batch", "partial"), 3, memory)
        with pytest.raises(ServiceError, match="timed out"):
            await _complete(gateway, request(4, "paragraph_sentence_repair", "unknown"), 4, memory)
        replay = benchmark_checkpoint.read(checksum, out, resume=True)
        assert "error" in await _complete(gateway, first, 1, replay)
        usage = asdict(gateway.budget.usage())
    assert usage["reused"] == 1 and usage["model_requests"] == 4
    assert usage["unreported_requests"] == 2
    benchmark_checkpoint.check_usage(tmp_path, checksum, usage)
    raw = (tmp_path / "usage-by-purpose.json").read_text()
    assert all(word not in raw for word in ("private", "draft", "sensitive", "unknown", "owner"))
    rows = json.loads(raw)["purposes"]
    assert rows["glossary"]["length_stops"] == rows["glossary"]["model_requests"] == 1
    assert rows["glossary"]["max_request_tokens"] == 1043
    assert rows["paragraph_sentence_repair"]["prompt_tokens"] is None
    assert rows["paragraph_sentence_repair"]["max_request_tokens"] is None
    assert rows["paragraph_batch"]["completion_tokens"] == 43
    assert rows["paragraph_batch"]["prompt_tokens"] == 47
    assert rows["paragraph_batch"]["max_request_tokens"] == 68
    assert rows["paragraph_batch"]["dispatch_ms"] >= rows["paragraph_batch"]["longest_ms"] >= 0
    with pytest.raises(ValueError, match="disagrees"):
        benchmark_checkpoint.check_usage(tmp_path, checksum, usage | {"prompt_tokens": 100})
    with pytest.raises(ValueError, match="Unexpected"):
        benchmark_checkpoint.check_usage(tmp_path, "a" * 64, usage)


def test_cache_resumes_an_interrupted_download_and_checks_even_a_cache_hit(tmp_path, monkeypatch):
    content = b"some test data"
    spec = Download(
        "fixture", "https://example.test/file", hashlib.sha256(content).hexdigest(), len(content)
    )
    final = tmp_path / spec.digest
    part = final.with_suffix(".part")
    offsets = []

    def transfer(command, **options):
        assert command[-1] == spec.url and command[-2] == part
        assert command[command.index("--continue-at") + 1] == "-"
        offsets.append(part.stat().st_size if part.exists() else 0)
        if len(offsets) == 1:
            part.write_bytes(content[:5])
            return subprocess.CompletedProcess(command, 23)
        with part.open("ab") as stream:
            stream.write(content[offsets[-1] :])
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", transfer)
    with pytest.raises(subprocess.CalledProcessError):
        spec.fetch(tmp_path)
    assert not final.exists()
    assert spec.fetch(tmp_path) == final and not part.exists()
    assert spec.fetch(tmp_path) == final and offsets == [0, 5]
    final.write_bytes(b"!" * len(content))
    part.write_bytes(b"bad")
    assert spec.fetch(tmp_path).read_bytes() == content
    assert offsets == [0, 5, 3, 0]


def test_each_transfer_reopens_the_last_prefix_after_transport_failure(tmp_path, monkeypatch):
    content = b"an interrupted file"
    spec = Download(
        "fixture", "https://example.test/file", hashlib.sha256(content).hexdigest(), len(content)
    )
    offsets, waits = [], []
    failures = iter([(92, "200", 6), (18, "206", 10), (22, "503", 10), (0, "206", len(content))])

    def transfer(command, *, stdout, text):
        assert "--retry" not in command and "--retry-all-errors" not in command
        assert command[command.index("--continue-at") + 1] == "-"
        assert stdout == subprocess.PIPE and text
        file = command[-2]
        start = file.stat().st_size if file.exists() else 0
        offsets.append(start)
        error, status, end = next(failures)
        with file.open("ab") as stream:
            stream.write(content[start:end])
        return subprocess.CompletedProcess(command, error, status)

    monkeypatch.setattr(subprocess, "run", transfer)
    monkeypatch.setattr("scripts.inference.time.sleep", waits.append)
    assert spec.fetch(tmp_path).read_bytes() == content
    assert offsets == [0, 6, 10, 10] and waits == [1, 2, 4]


@pytest.mark.parametrize("code, status, attempts", [(22, "403", 1), (28, "000", 4)])
def test_transfer_fails_with_a_bounded_attempt_count(tmp_path, monkeypatch, code, status, attempts):
    spec = Download("fixture", "https://example.test/file", "a" * 64, 100)
    part = (tmp_path / spec.digest).with_suffix(".part")
    part.write_bytes(b"prefix")
    calls = []

    def transfer(command, **options):
        calls.append(command)
        return subprocess.CompletedProcess(command, code, status)

    monkeypatch.setattr(subprocess, "run", transfer)
    monkeypatch.setattr("scripts.inference.time.sleep", lambda *_: None)
    with pytest.raises(subprocess.CalledProcessError) as error:
        spec.fetch(tmp_path)
    assert len(calls) == attempts and error.value.returncode == code
    assert part.read_bytes() == b"prefix"


def test_reject_wrong_download_and_do_not_follow_a_partial_symlink(tmp_path, monkeypatch):
    valid = b"data"
    spec = Download(
        "fixture", "https://example.test/file", hashlib.sha256(valid).hexdigest(), len(valid)
    )
    private = tmp_path / "other"
    private.write_bytes(valid)
    final = tmp_path / spec.digest
    final.with_suffix(".part").symlink_to(private)

    def transfer(command, **options):
        command[-2].write_bytes(b"oops")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", transfer)
    with pytest.raises(ValueError, match="digest"):
        spec.fetch(tmp_path)
    assert private.read_bytes() == valid
    assert not final.exists() and not final.with_suffix(".part").exists()


def test_cpu_affinity_quota_and_report_are_independent_of_overlapping_slots(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "sched_getaffinity", lambda _: set(range(5)), raising=False)
    cpu = tmp_path / "cpu.max"
    for value, expected in (("max", 5), ("600000", 5), ("400000", 4), ("70000", 1)):
        cpu.write_text(f"{value} 100000\n")
        assert cpu_threads(cpu) == expected
    log = tmp_path / "log"
    log.write_text(
        "private data\nslot | prompt eval time =   1000.00 ms /   100 tokens\n"
        "slot |        eval time = 500.00 ms /     6 tokens\n"
        "slot |        eval time = 1500.00 ms /   10 tokens\n"
    )
    assert live_regression.timings(log) == {
        "prompt_eval": {"tokens": 100, "tokens_per_slot_second": 100},
        "eval": {"tokens": 16, "tokens_per_slot_second": 8},
    }


def test_slot_measurements_distinguish_context_from_metered_tokens(tmp_path):
    log = tmp_path / "log"
    start = (
        "0.15.071.007 I srv   load_model: initializing, n_slots = 2, "
        "n_ctx_slot = 16384, kv_unified = 'false'\n"
    )
    end = "2.21.949.607 I slot      release: id  0 | task 0 | stop processing: n_tokens = "
    first = end + "3541, truncated = 0\n"
    second = end.replace("id  0", "id  1").replace("task 0", "task 59") + "1025, truncated = 0\n"
    timed = "2.21.949.606 I slot print_timing: id  1 | task 59 | eval time = 80.00 ms / 4 tokens\n"
    initial = timed.replace("id  1", "id  0").replace("task 59", "task 0")
    pair = initial + timed + first + second
    log.write_text(start + pair + "private " + end + "9812, truncated = 1\n")
    metrics = live_regression.timings(log, model_requests=2)
    assert metrics == {
        "eval": {"tokens": 8, "tokens_per_slot_second": 50},
        "context": {
            "slots": 2,
            "tokens_per_slot": 16384,
            "model_requests": 2,
            "generations": 2,
            "releases": 2,
            "matched": 2,
            "max_tokens_at_release": 3541,
            "truncated": 0,
        },
    }
    live_regression.check_context(metrics)
    smaller = start.replace("16384", "8192") + pair
    log.write_text(smaller)
    live_regression.check_context(
        live_regression.timings(log, model_requests=2), tokens_per_slot=8192
    )
    with pytest.raises(ValueError, match="requested"):
        live_regression.check_context(live_regression.timings(log, model_requests=2))
    with pytest.raises(ValueError, match="requested"):
        live_regression.check_context(metrics, tokens_per_slot=8192)
    log.write_text(smaller.replace("3541", "8193"))
    with pytest.raises(ValueError, match="truncated"):
        live_regression.check_context(
            live_regression.timings(log, model_requests=2), tokens_per_slot=8192
        )
    for damaged in (
        pair,
        start.replace("16384", "2048") + pair,
        start + pair.replace("truncated = 0", "truncated = 1"),
        start + pair.replace("3541", "16385"),
        start,
        start + initial + first,
        start + timed + first + second,
        start + initial + timed + first,
        start + timed + first + first,
        start + timed + timed + second,
        start + timed + second + timed + second,
        start + pair + timed,
        start + pair + first,
        start + "slot | eval time = 80.00 ms / 3 tokens\n",
    ):
        log.write_text(damaged)
        with pytest.raises(ValueError):
            live_regression.check_context(live_regression.timings(log, model_requests=2))
    log.write_text(start + pair)
    with pytest.raises(ValueError):
        live_regression.check_context(live_regression.timings(log, model_requests=1))
    # A complete replay has no inference dispatches.
    log.write_text(start)
    with pytest.raises(ValueError):
        live_regression.check_context(live_regression.timings(log))
    live_regression.check_context(live_regression.timings(log, model_requests=0))
    log.write_text(start + "slot | eval time = 80.00 ms / 3 tokens\n")
    with pytest.raises(ValueError):
        live_regression.check_context(live_regression.timings(log, model_requests=0))


async def test_continue_only_an_interrupted_matching_study_and_keep_both_request_counts(tmp_path):
    sample = public_benchmark.PUBLIC_PAPERS["range"]
    digest = sample["sha256"]
    profile = dict(study_sha256="a" * 64, model_sha256="b" * 64, threads=3, tokens_per_slot=8192)
    old = tmp_path / "stopped"
    old.mkdir()
    (old / "inference.json").write_text(
        json.dumps(dict(profile, llama_cpp=BUILD, source_sha256=digest, pages=sample["pages"]))
    )
    sessions = []

    async def submit(*args, memory):
        sessions.append(memory)

    async def record(folder, previous=None):
        manager = SimpleNamespace(submit=submit)
        out = folder / "checkpoint.json"
        benchmark_checkpoint.record_benchmark(manager, digest, out, previous)
        await manager.submit("owner", "id", SimpleNamespace(kind="pdf"), "sensitive")
        return sessions[-1], out

    memory, original = await record(old)
    memory.saved["f" * 64] = "first"
    memory.by_kind["glossary"] = 1
    memory.persist(memory.checkpoint())
    before = original.read_bytes()
    assert b"sensitive" not in before
    for changed in (
        {"threads": 4},
        {"study_sha256": "a" * 63},
        {"model_sha256": "c" * 64},
        {"tokens_per_slot": 16384},
    ):
        with pytest.raises(ValueError, match="changed"):
            live_regression.continuation(old, sample, profile | changed, tmp_path)
    for changed in (dict(pages="all"), dict(sha256="f" * 64)):
        with pytest.raises(ValueError, match="changed"):
            live_regression.continuation(old, sample | changed, profile, tmp_path)
    previous, origin = live_regression.continuation(old, sample, profile, tmp_path)
    assert origin["mode"] == "continuation"
    assert origin["imported_replies"] == 1
    resumed, output = await record(tmp_path, previous)
    assert resumed.previous == memory.saved
    assert output.read_bytes() == before
    resumed.saved["e" * 64] = "second"
    resumed.by_kind["paragraph_batch"] = 1
    resumed.persist(resumed.checkpoint())
    assert original.read_bytes() == before
    assert json.loads(output.read_bytes())["completed"] == {"paragraph_batch": 1, "glossary": 1}
    assert len(benchmark_checkpoint.read(digest, output, resume=True).previous) == 2
    original.write_bytes(before.replace(b"first", b"false"))
    with pytest.raises(ValueError, match="Damaged"):
        live_regression.continuation(old, sample, profile, tmp_path)
    original.write_bytes(before)
    (old / "paper.json").write_text("{}")
    with pytest.raises(ValueError, match="terminal"):
        live_regression.continuation(old, sample, profile, tmp_path)


def test_comparison_requires_a_fresh_completed_study_and_records_exact_import(tmp_path):
    sample = public_benchmark.PUBLIC_PAPERS["article"]
    profile = dict(
        study_sha256="a" * 64,
        model_sha256="b" * 64,
        model="cpu",
        threads=4,
        tokens_per_slot=8192,
        slots=2,
        binary_sha256="c" * 64,
    )
    old = tmp_path / "completed"
    old.mkdir()
    digest = sample["sha256"]
    inputs = dict(
        profile,
        study_sha256="d" * 64,
        llama_cpp=BUILD,
        source_sha256=digest,
        pages=sample["pages"],
        resumed=False,
    )
    receipt = dict(
        status="succeeded",
        model="cpu",
        source_pages=sample["source_pages"],
        source_sha256=digest,
        pages=sample["pages"],
        usage=dict(reused=0, model_requests=1),
    )
    replies = dict(source_sha256=digest, completed={"glossary": 1}, replies={"e" * 64: "[]"})
    replies["sha256"] = benchmark_checkpoint.fingerprint(replies)
    checkpoint = old / "checkpoint.json"
    checkpoint.write_text(json.dumps(replies))
    before = checkpoint.read_bytes()

    def compare(**changes):
        (old / "inference.json").write_text(json.dumps(inputs | changes))
        return live_regression.continuation(old, sample, profile, tmp_path, compare=True)

    with pytest.raises(ValueError):
        compare()
    for change in (
        dict(status="failed"),
        dict(model="other"),
        dict(pages={}),
        dict(usage=dict(reused=1, model_requests=0)),
        dict(usage=dict(model_requests=0)),
    ):
        (old / "paper.json").write_text(json.dumps(receipt | change))
        with pytest.raises(ValueError):
            compare()
    (old / "paper.json").write_text(json.dumps(receipt))
    for change in (
        dict(resumed=True),
        dict(study_sha256="bad"),
        dict(threads=3),
        dict(model_sha256="f" * 64),
        dict(binary_sha256="0" * 64),
        dict(slots=1),
        dict(tokens_per_slot=16384),
        dict(llama_cpp="other"),
        dict(mode="comparison"),
    ):
        with pytest.raises(ValueError):
            compare(**change)
    previous, origin = compare()
    assert previous != checkpoint and previous.read_bytes() == before == checkpoint.read_bytes()
    assert origin == dict(
        mode="comparison",
        parent_study_sha256=inputs["study_sha256"],
        parent_checkpoint_sha256=hashlib.sha256(before).hexdigest(),
        imported_replies=1,
    )
    checkpoint.write_bytes(before.replace(b"[]", b"{}"))
    with pytest.raises(ValueError, match="Damaged"):
        compare()


def test_frozen_worker_does_not_depend_on_live_source_paths(tmp_path):
    one, first = live_regression.freeze(tmp_path / "one")
    two, second = live_regression.freeze(tmp_path / "two")
    assert first == second
    relative = Path("src/scisvc/worker.py")
    (one / relative).write_bytes(b"")
    assert (two / relative).stat().st_size
    assert not (one / ".venv").exists()
    with pytest.raises(ValueError, match="unambiguous"):
        public_benchmark.cases(["holdout", next(iter(public_benchmark.HOLDOUT_PAPERS))])
