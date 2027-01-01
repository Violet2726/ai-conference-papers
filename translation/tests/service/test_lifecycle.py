"""Operational receipts, owner isolation, retention and restart behavior."""

from __future__ import annotations

import concurrent.futures
import threading
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from scisvc.app import create_app
from scisvc.database import now_iso
from tests.service.support import LIMITS, headers, summary, wait

URL = "/v1/translations"


def submit(client, token, request, key=None):
    response = client.post(URL, json=request, headers=headers(token, key))
    assert response.status_code == 202, response.text
    return response.json()["id"]


def task(client, token, rid):
    response = client.get(URL + "/" + rid, headers=headers(token))
    assert response.status_code == 200, response.text
    return response.json()


def until(condition, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(0.015)
    pytest.fail("operation did not reach the expected state")


@pytest.fixture
def release_replies(local, monkeypatch):
    # Hold actual HTTP requests in flight across assertions. A sleep can
    # finish before a slow client even submits the operation being tested.
    model = local[-1]
    answer = model.answer
    released = threading.Event()

    def pending(request):
        if not released.wait(timeout=15):
            raise TimeoutError("test left a response pending")
        return answer(request)

    monkeypatch.setattr(model, "answer", pending)
    yield released.set
    released.set()


def test_concurrent_submissions_share_dispatch_not_ownership(local, release_replies):
    client, user, other, model = local
    request = summary()
    one, two = uuid4(), uuid4()
    with concurrent.futures.ThreadPoolExecutor(4) as executor:
        jobs = [executor.submit(submit, client, user, request, k) for k in (one, one, two, one)]
        ids = {job.result() for job in jobs}
    assert len(ids) == 1
    rid = ids.pop()
    other_id = submit(client, other, request, one)
    assert other_id != rid
    conflict = client.post(
        URL, json=summary(limits=LIMITS | {"requests": 1}), headers=headers(user, one)
    )
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    for key in (one, two):
        receipt = client.get(f"/v1/operations/{key}", headers=headers(user)).json()
        assert receipt["id"] == rid
    release_replies()
    assert wait(client, user, rid)["status"] == "succeeded"
    assert wait(client, other, other_id)["status"] == "succeeded"
    assert len(model.requests) == 2
    # A deliberate new intent after completion must never read another job's model cache.
    later = submit(client, user, request)
    assert later != rid and wait(client, user, later)["status"] == "succeeded"
    assert len(model.requests) == 3


def test_cancel_waiting_and_running_requests_without_replay(local, release_replies):
    client, user, other, model = local
    keys = [uuid4() for _ in range(3)]

    def send(i):
        return submit(client, user, summary(limits=LIMITS | {"requests": i + 1}), keys[i])

    ids = [send(0), send(1)]
    until(lambda: model.active_requests == 2)
    ids.append(send(2))
    assert task(client, user, ids[2])["status"] == "queued"
    for n in (2, 0):
        path = URL + "/" + ids[n] + "/cancel"
        assert client.post(path, headers=headers(other)).status_code == 404
        cancelled = client.post(path, headers=headers(user)).json()
        assert cancelled["status"] in ("cancelling", "cancelled")
        final = wait(client, user, ids[n])
        assert final["status"] == "cancelled" and final["quality"] is None
        assert final["available_outputs"] == []
        assert final["usage"]["model_requests"] == int(n == 0)
        if n == 0:
            assert final["usage_state"] == "unknown"
            with client.app.state.db.connect() as db:
                lease = db.execute(
                    "SELECT finished_at,actual_tokens FROM model_rate_reservations "
                    "WHERE owner_id=?",
                    (ids[n],),
                ).fetchone()
                assert lease["finished_at"] is not None and lease["actual_tokens"] is None
        assert client.post(path, headers=headers(user)).json()["status"] == "cancelled"
        assert send(n) == ids[n]
    release_replies()
    assert wait(client, user, ids[1])["status"] == "succeeded"
    assert len(model.requests) == 2
    root = client.app.state.manager.settings
    until(lambda: not list(root.intake_root.iterdir()))
    assert {p.name for p in root.task_root.iterdir()} == {ids[1]}


def test_client_history_is_stable_on_equal_timestamps_and_bound_to_scope(local):
    client, user, other, _ = local
    paper = "iclr-2023--trial"
    ids = []
    for i in range(6):
        body = summary()
        body["source"]["reader_paper_id"] = paper if i < 5 else "acl-2023-long.1"
        rid = submit(client, user, body)
        ids.append(rid)
        assert wait(client, user, rid)["status"] == "succeeded"
    with client.app.state.db.connect(write=True) as c:
        c.execute("UPDATE tasks SET created_at=?", (now_iso(),))
    query = {"paper_id": paper, "limit": 2}
    first = client.get(URL, params=query, headers=headers(user)).json()
    token = first["next_cursor"]
    assert token
    for owner, params in ((other, query), (user, {})):
        res = client.get(URL, params=params | {"cursor": token}, headers=headers(owner))
        assert res.status_code == 422 and res.json()["code"] == "INVALID_CURSOR"
    for bad in ("invalid", "e30", "*", token + "="):
        assert (
            client.get(URL, params=query | {"cursor": bad}, headers=headers(user)).status_code
            == 422
        )
    seen = []
    page = first
    while True:
        seen.extend(t["id"] for t in page["items"])
        if not page["next_cursor"]:
            break
        query["cursor"] = page["next_cursor"]
        page = client.get(URL, params=query, headers=headers(user)).json()
    assert seen == sorted(ids[:5], reverse=True)


def test_expiry_discards_content_keeps_receipt_then_prunes_metadata(local):
    client, user, _, model = local
    key = uuid4()
    rid = submit(client, user, summary(), key)
    assert wait(client, user, rid)["status"] == "succeeded"
    manager = client.app.state.manager
    directory = manager.settings.task_root / rid
    manager.db.update(rid, ("succeeded",), expires_at=now_iso(-1))
    state = task(client, user, rid)
    assert state["artifact_state"] == "expired" and state["quality"] is None
    assert not directory.exists()
    assert state["available_outputs"] == []
    assert client.get(URL + f"/{rid}/artifacts/text", headers=headers(user)).status_code == 410
    assert submit(client, user, summary(), key) == rid
    manager.db.update(rid, ("succeeded",), expires_at=now_iso(-100))
    client.portal.call(manager.cleanup_once)
    assert client.get(URL + f"/{rid}", headers=headers(user)).status_code == 404
    assert client.get(f"/v1/operations/{key}", headers=headers(user)).status_code == 410
    assert len(model.requests) == 1


def test_delete_waits_for_acquired_download_while_blocking_new_reads(local):
    client, user, _, _ = local
    rid = submit(client, user, summary())
    wait(client, user, rid)
    manager = client.app.state.manager
    active, _ = client.portal.call(manager.artifacts.acquire, "a", rid, "text")
    assert active.is_file()
    assert client.delete(URL + "/" + rid, headers=headers(user)).status_code == 204
    client.portal.call(manager.cleanup_once)
    assert active.is_file()
    assert client.get(URL + f"/{rid}/artifacts/text", headers=headers(user)).status_code == 404
    client.portal.call(manager.artifacts.release, rid)
    assert not active.parent.exists()
    assert not manager.artifacts.leases


@pytest.mark.parametrize("damage", ["truncated", "same_length", "missing"])
def test_artifact_loss_is_persisted_without_losing_task_receipt(local, damage):
    client, user, _, model = local
    key = uuid4()
    rid = submit(client, user, summary(), key)
    wait(client, user, rid)
    path = client.app.state.manager.settings.task_root / rid / "text"
    if damage == "missing":
        path.unlink()
    else:
        path.write_bytes(b"X" * (1 if damage == "truncated" else path.stat().st_size))
    result = client.get(URL + f"/{rid}/artifacts/text", headers=headers(user))
    assert result.status_code == 410
    state = task(client, user, rid)
    assert state["artifact_state"] == "unavailable"
    assert state["available_outputs"] == []
    assert state["quality"] is None
    assert submit(client, user, summary(), key) == rid
    assert len(model.requests) == 1


def test_second_process_cannot_acquire_an_active_store(local):
    client, _, _, _ = local
    with pytest.raises(RuntimeError, match="owns"):
        with TestClient(create_app(client.app.state.manager.settings)):
            pytest.fail("A second process must not own the same data directory")
