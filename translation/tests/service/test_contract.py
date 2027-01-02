import hashlib
import json
from uuid import uuid4

from tests.service.support import LIMITS, TITLE, headers, summary, wait


def test_summary(local):
    client, user, other, model = local
    caps = client.get("/v1/capabilities").json()
    assert caps["summary"] and not caps["pdf"], caps
    key = uuid4()
    req = summary()
    answer = client.post("/v1/translations", headers=headers(user, key), json=req)
    assert answer.status_code == 202, answer.text
    rid = answer.json()["id"]
    assert answer.headers["Location"] == f"/v1/translations/{rid}"
    result = wait(client, user, rid)
    assert result["status"] == "succeeded", result
    assert result["usage_state"] == "known" and result["usage"]["model_requests"] == 1
    assert result["usage"]["estimated_cost_usd"] is None
    assert result["quality"]["semantic_review"] == "not_performed"
    text = client.get(f"/v1/translations/{rid}/artifacts/text", headers=headers(user))
    assert text.status_code == 200, text.text
    assert text.json()["title"] == "一种贝叶斯方法"
    assert hashlib.sha256(text.content).hexdigest() == text.headers["X-Content-SHA256"]
    assert text.headers["Cache-Control"] == "no-store"
    assert client.post("/v1/translations", headers=headers(user, key), json=req).json()["id"] == rid
    assert len(model.requests) == 1
    assert client.get(f"/v1/operations/{key}", headers=headers(user)).json()["task"]["id"] == rid
    assert client.get("/v1/translations", headers=headers(user)).json()["items"][0]["id"] == rid
    assert client.get("/v1/translations", headers=headers(other)).json()["items"] == []
    for u in (
        f"/v1/translations/{rid}",
        f"/v1/operations/{key}",
        f"/v1/translations/{rid}/artifacts/text",
    ):
        assert client.get(u, headers=headers(other)).status_code == 404
    assert client.delete(f"/v1/translations/{rid}", headers=headers(user)).status_code == 204
    assert client.get(f"/v1/operations/{key}", headers=headers(user)).status_code == 410
    assert client.post("/v1/translations", headers=headers(user, key), json=req).status_code == 410
    assert len(model.requests) == 1


def test_public_permissions(local):
    client, user, _, model = local
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200
    assert client.get("/v1/session").status_code == 401
    session = client.get("/v1/session", headers=headers(user)).json()
    assert session["providers"][0]["models"] == ["reference"]
    assert model.base_url not in json.dumps(session)
    for body, status in [
        (summary(model="other"), 403),
        (summary(provider_id="other"), 403),
        (summary(rights_confirmed=False), 422),
        (summary(rights_confirmed=1), 422),
        (summary(base_url=model.base_url), 422),
        (summary(limits=LIMITS | {"max_cost_usd": 0.1}), 422),
    ]:
        response = client.post("/v1/translations", headers=headers(user), json=body)
        assert response.status_code == status, response.text
        assert response.headers["content-type"].startswith("application/problem+json")
        assert response.json()["request_id"] == response.headers["X-Request-ID"]
        assert TITLE not in response.text
    assert not model.requests


def test_summary_surfaces_unverified_result_owners_without_a_second_request(local):
    client, user, _, model = local
    request = summary()
    source = "We obtain 44.7 AP and 51.6 AP with the smaller and larger backbones, respectively."
    request["source"]["abstract"] = source
    model._register_reference(source, "采用较小和较大的骨干网络时，分别得到 44.7 AP 和 51.6 AP。")
    result = client.post("/v1/translations", json=request, headers=headers(user))
    state = wait(client, user, result.json()["id"])
    assert state["status"] == "succeeded"
    report = state["quality"]
    assert report["level"] == "review" and report["semantic_review"] == "not_performed"
    assert [(r["code"], r["fields"]) for r in report["reasons"]] == [
        ("result_assignment", ["abstract"])
    ]
    assert "51.6" not in json.dumps(report)
    assert len(model.requests) == 1


def test_summary_names_the_field_without_copying_its_contents(local):
    client, user, _, model = local
    request = summary()
    model._register_reference(
        request["source"]["abstract"], "我们研究了分类问题中的不确定性，实验结果证明了因果关系。"
    )
    result = client.post("/v1/translations", json=request, headers=headers(user))
    state = wait(client, user, result.json()["id"])
    assert state["status"] == "succeeded"
    report = state["quality"]
    assert report["level"] == "review" and report["semantic_review"] == "not_performed"
    assert report["reasons"][0]["fields"] == ["abstract"]
    assert report["reasons"][0]["source_pages"] == []
    assert len(model.requests) == 1
