"""No external data or network: browser policy and validation through the ASGI boundary."""

import json
from uuid import uuid4

from tests.service.support import headers, pdf, summary

PATH = "/v1/translations"
ALLOWED = "http://127.0.0.1:8765"


def test_cors_and_contract_describe_actual_errors_and_preflight(local):
    client, user, _, model = local
    contract = client.get("/openapi.json").json()
    doc = contract["paths"][PATH]["post"]
    assert "HTTPBearer" in doc["security"][0]
    assert set(doc["responses"]["422"]["content"]) == {"application/problem+json"}
    assert {"Location", "Retry-After"} <= doc["responses"]["202"]["headers"].keys()
    request = {
        "Origin": ALLOWED,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": (
            "authorization,content-type,idempotency-key,x-provider-key,x-rights-confirmed"
        ),
    }
    ok = client.options(PATH, headers=request)
    assert ok.status_code == 200
    assert ok.headers["Access-Control-Allow-Origin"] == ALLOWED
    assert "Access-Control-Allow-Credentials" not in ok.headers
    for origin in (
        "https://other.example",
        "null",
        "http://localhost:1080",
        "http://localhost:8765",
        "http://127.0.0.1:5173",
    ):
        assert client.options(PATH, headers=request | {"Origin": origin}).status_code == 400
        denied = client.post(PATH, json=summary(), headers=headers(user) | {"Origin": origin})
        assert denied.status_code == 403
        assert "Access-Control-Allow-Origin" not in denied.headers
    assert not model.requests


def test_ambiguous_or_oversized_input_never_reaches_model(local):
    client, user, _, model = local
    good = json.dumps(summary())
    h = headers(user) | {"Content-Type": "application/json"}
    for payload in (
        good.replace(
            '"rights_confirmed": true', '"rights_confirmed": false, "rights_confirmed": true'
        ),
        good.replace('"requests": 8', '"requests": 4, "requests": 8'),
        good.replace('"requests": 8', '"requests": NaN'),
        b"\xff",
        "[]",
        '{"kind":"summary"',
    ):
        result = client.post(PATH, headers=h, content=payload)
        assert result.status_code == 422, result.text
        assert result.headers["content-type"].startswith("application/problem+json")
        assert result.headers["X-Request-ID"] == result.json()["request_id"]
    assert client.post(PATH, headers=h, content=b" " * 180000).status_code == 413
    assert client.post(PATH, headers=headers(user), content=good).status_code == 400
    assert (
        client.post(PATH, headers={"Authorization": "Bearer " + user}, json=summary()).status_code
        == 422
    )
    key = str(uuid4())
    duplicate = [
        ("Authorization", "Bearer " + user),
        ("Idempotency-Key", key),
        ("Idempotency-Key", key),
    ]
    assert client.post(PATH, headers=duplicate, json=summary()).status_code == 400
    assert not model.requests


def test_public_routes_and_invalid_requests_expose_no_credentials(local):
    client, user, _, model = local
    secret = str(uuid4())
    for path in ("/healthz", "/v1/capabilities", "/openapi.json"):
        assert client.get(path).status_code == 200
        response = client.get(path, headers={"X-Provider-Key": secret})
        assert response.status_code == 400
        assert secret not in response.text
    rejected = client.post(PATH, json=summary(provider_key=secret), headers=headers(user))
    assert rejected.status_code == 422
    assert secret not in rejected.text and user not in rejected.text
    unauthorized = client.get(PATH)
    assert unauthorized.headers["www-authenticate"] == "Bearer"
    assert unauthorized.headers["cache-control"] == "no-store"
    assert not model.requests


def test_page_range_and_budget_guidance_is_safe_and_precedes_dispatch(local):
    client, user, _, model = local
    poison = "PRIVATE USER INPUT"
    for body, reason in (
        (pdf(uuid4(), pages={"first": 2, "last": 2**31}), "INVALID_PAGE_RANGE"),
        (pdf(uuid4(), pages={"first": poison, "last": 1}), "INVALID_PAGE_RANGE"),
        (pdf(uuid4(), pages={"first": 3, "last": 2}), "INVALID_PAGE_RANGE"),
        (summary(limits={poison: 1}), "INVALID_LIMITS"),
        (pdf(uuid4(), limits=client.get("/v1/capabilities").json()["limits"]), "INVALID_LIMITS"),
    ):
        key = uuid4()
        response = client.post(PATH, headers=headers(user, key), json=body)
        assert response.status_code == 422
        problem = response.json()
        assert problem["code"] == reason
        assert problem["action"] == "correct_request" and not problem["retryable"]
        assert poison not in response.text and user not in response.text
        assert client.get(f"/v1/operations/{key}", headers=headers(user)).status_code == 404
    assert not model.requests
