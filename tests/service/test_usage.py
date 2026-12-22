"""Check authorization, input and output reservations, reported usage and local quotas."""

from __future__ import annotations

import json
import secrets
import threading
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from scripts.test_support import LocalOpenAIModel

from scisvc import storage
from scisvc.app import create_app
from tests.service.support import LIMITS, TITLE, configure, headers, summary, wait

PATH = "/v1/translations"


def test_provider_key_is_needed_for_new_work_and_never_for_receipt_lookup(tmp_path):
    model = LocalOpenAIModel()
    key = secrets.token_urlsafe(32)
    op = str(uuid4())
    try:
        settings, (token, other) = configure(
            tmp_path / "store",
            model,
            providers=[
                dict(
                    id="local",
                    label="Local",
                    models=["reference"],
                    base_url=model.base_url,
                    requires_key=True,
                    input_usd_per_million_tokens=5.0,
                    output_usd_per_million_tokens=15.0,
                )
            ],
        )
        with TestClient(create_app(settings)) as client:
            body = summary(limits=LIMITS | {"max_cost_usd": 1})
            assert client.post(PATH, headers=headers(token, op), json=body).status_code == 422
            accepted = client.post(
                PATH, headers=headers(token, op) | {"X-Provider-Key": key}, json=body
            )
            rid = accepted.json()["id"]
            final = wait(client, token, rid)
            assert final["status"] == "succeeded"
            usage = final["usage"]
            assert usage["estimated_cost_usd"] == round(
                (5 * usage["prompt_tokens"] + 15 * usage["completion_tokens"]) / 1e6, 8
            )
            assert usage["cost_estimate_source"] == "operator_rates"
            assert final["limits"]["requests"] == 4
            replay = client.post(PATH, headers=headers(token, op), json=body)
            assert replay.json()["id"] == rid and len(model.requests) == 1
            for url in (PATH, PATH + "/" + rid, "/v1/session", "/v1/operations/" + op):
                result = client.get(url, headers=headers(token))
                assert key not in result.text and token not in result.text
                assert TITLE not in result.text
            assert key not in json.dumps(model.requests)
            assert client.get(PATH + "/" + rid, headers=headers(other)).status_code == 404
        for file in settings.data_dir.rglob("*"):
            if file.is_file():
                data = file.read_bytes()
                assert not any(value.encode() in data for value in [token, key, op, TITLE])
    finally:
        model.close()


@pytest.mark.parametrize("scenario", ["cost", "prompt", "owner_rate", "store", "queue"])
def test_admission_and_budget_exhaustion_never_dispatch_extra_requests(tmp_path, scenario):
    model = LocalOpenAIModel(delay_seconds=0.25)
    try:
        options = {
            "cost": dict(
                max_cost_usd=0.0001,
                providers=[
                    dict(
                        id="local",
                        label="Local",
                        models=["reference"],
                        base_url=model.base_url,
                        input_usd_per_million_tokens=5,
                        output_usd_per_million_tokens=15,
                    )
                ],
            ),
            "prompt": dict(max_input_tokens=128),
            "owner_rate": dict(max_text_requests_per_minute=1),
            "store": dict(max_task_output_bytes=1024, max_client_artifact_bytes=1024),
            "queue": dict(max_active_jobs=1),
        }[scenario]
        settings, (token, _) = configure(tmp_path / "store", model, **options)
        with TestClient(create_app(settings)) as client:
            first = client.post(PATH, headers=headers(token), json=summary())
            assert first.status_code == 202, first.text
            rid = first.json()["id"]
            if scenario == "queue":
                later = client.post(
                    PATH, headers=headers(token), json=summary(limits=LIMITS | {"requests": 2})
                )
                assert later.status_code == 429 and later.json()["code"] == "QUEUE_FULL"
            final = wait(client, token, rid)
            if scenario in ("cost", "prompt"):
                assert final["status"] == "failed"
                assert final["error"]["code"] == (
                    "MODEL_COST_BUDGET_EXCEEDED" if scenario == "cost" else "MODEL_BUDGET_EXCEEDED"
                )
                assert final["usage"]["model_requests"] == 0
                assert not model.requests
            else:
                assert final["status"] == "succeeded"
                if scenario != "queue":
                    code = 429 if scenario == "owner_rate" else 507
                    assert (
                        client.post(PATH, headers=headers(token), json=summary()).status_code
                        == code
                    )
                assert len(model.requests) == 1
    finally:
        model.close()


@pytest.mark.parametrize(
    "mode", ["auth", "timeout", "missing_usage", "partial_usage", "unavailable"]
)
def test_unresolved_provider_responses_are_not_silently_retried(local, mode):
    client, user, _, model = local
    if mode == "auth":
        model.authentication_error = True
    if mode == "timeout":
        model.delay_seconds = 1.4
    if mode == "unavailable":
        model.response_status = 503
    model.usage_reporting = mode
    key = uuid4()
    body = summary(limits=LIMITS | {"seconds": 1 if mode == "timeout" else 10})
    first = client.post(PATH, headers=headers(user, key), json=body)
    final = wait(client, user, first.json()["id"])
    if mode in ("missing_usage", "partial_usage"):
        assert final["status"] == "succeeded"
    else:
        assert final["status"] == "failed" and final["quality"] is None
        assert (
            final["error"]["code"]
            == {
                "auth": "PROVIDER_AUTHENTICATION_FAILED",
                "timeout": "TASK_TIMEOUT",
                "unavailable": "PROVIDER_ERROR",
            }[mode]
        )
    assert final["usage_state"] == ("partial" if mode == "partial_usage" else "unknown")
    assert final["usage"]["estimated_cost_usd"] is None
    assert final["usage"]["unreported_requests"] == 1
    replay = client.post(PATH, headers=headers(user, key), json=body)
    assert replay.json()["id"] == final["id"]
    assert len(model.requests) == 1


def test_cancel_during_publication_cannot_leave_late_files(local, monkeypatch):
    client, user, _, model = local
    started, release = threading.Event(), threading.Event()
    original = storage._stage

    def delayed(*args):
        started.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(storage, "_stage", delayed)
    result = client.post(PATH, headers=headers(user), json=summary())
    rid = result.json()["id"]
    try:
        assert started.wait(4)
        res = client.post(f"{PATH}/{rid}/cancel", headers=headers(user))
        assert res.json()["status"] == "cancelling"
    finally:
        release.set()
    task = wait(client, user, rid)
    assert task["status"] == "cancelled" and task["usage_state"] == "known"
    assert task["usage"]["model_requests"] == len(model.requests) == 1
    root = client.app.state.manager.settings
    assert not list(root.task_root.iterdir())
    assert not list(root.intake_root.iterdir())
