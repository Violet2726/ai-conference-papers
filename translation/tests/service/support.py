"""HTTP contract tests. No remote service or human data."""

import hashlib
import time
from uuid import uuid4

from scisvc.config import Settings
from scisvc.database import Database

TITLE = "A Bayesian method"
ABSTRACT = (
    "We study uncertainty in classification and show that it "
    "does not establish causality in the observed experiment."
)
LIMITS = dict(requests=8, input_tokens=40000, output_tokens=12000, seconds=120)


def summary(**options):
    return (
        dict(
            kind="summary",
            source={"type": "text", "title": TITLE, "abstract": ABSTRACT},
            target_language="zh-CN",
            outputs=["text"],
            limits=dict(LIMITS),
            provider_id="local",
            model="reference",
            rights_confirmed=True,
        )
        | options
    )


def pdf(upload_id, **options):
    return (
        dict(
            kind="pdf",
            source={"type": "upload", "upload_id": str(upload_id)},
            pages={"first": 1, "last": 1},
            target_language="zh-CN",
            outputs=["bilingual"],
            limits=dict(LIMITS),
            provider_id="local",
            model="reference",
            rights_confirmed=True,
        )
        | options
    )


def headers(token, key=None):
    return {"Authorization": "Bearer " + token, "Idempotency-Key": str(key or uuid4())}


def wait(client, token, rid, timeout=15):
    expires = time.monotonic() + timeout
    while time.monotonic() < expires:
        answer = client.get("/v1/translations/" + rid, headers=headers(token))
        assert answer.status_code == 200, answer.text
        task = answer.json()
        if task["status"] in ("succeeded", "failed", "cancelled"):
            return task
        time.sleep(0.06)
    raise AssertionError("task did not become terminal")


def configure(root, model, **kwargs):
    defaults = dict(
        data_dir=root,
        providers=[
            dict(
                id="local",
                label="Local test",
                base_url=model.base_url,
                models=["reference"],
                max_requests_per_minute=3000,
            )
        ],
        pdf_enabled=False,
        catalog_dir=None,
        snapshot=None,
        paper_pdf_host_allowlist="",
    )
    settings = Settings(_env_file=None, **(defaults | kwargs))
    db = Database(settings.database_path)
    db.initialize()
    tokens = []
    for name in ("a", "b"):
        token = str(uuid4())
        db.create_client(name, name, hashlib.sha256(token.encode()).hexdigest())
        tokens.append(token)
    return settings, tokens
