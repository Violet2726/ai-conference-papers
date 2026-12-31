"""Local block provider for the shared reader. A session belongs to one Catalog."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from ._core import Session
from .codec import CONTRACT, encode
from .errors import CatalogError, IntegrityError, InvalidQuery, NotFound

if TYPE_CHECKING:
    from .snapshot import Store


def reply(data: dict) -> Any:
    if "result" in data:
        return data["result"]
    code, details = data["code"], data.get("details", {})
    if code == "INVALID_QUERY":
        raise InvalidQuery(**details)
    if code == "INTEGRITY_FAILED":
        raise IntegrityError(**details)
    if code == "NOT_FOUND":
        raise NotFound()
    raise CatalogError(code, **details)


def scalar(op: str, **fields: Any) -> Any:
    # A fresh stateless handle is cheap and avoids contention between the
    # compiler, concurrent SDK users and independent snapshot sessions.
    return reply(json.loads(Session().run(encode(dict(op=op, **fields)), b"")))


VERSION = scalar("version")
if VERSION["abi"] != 2 or VERSION["contract"] != CONTRACT:
    raise CatalogError("CONTRACT_UNSUPPORTED")


class Reader:
    def __init__(self, store: Store):
        self.store = store
        self.session = Session()
        self.call(
            "open", store.manifest_bytes, snapshot=store.snapshot, synthetic=store.manifest["synthetic"]
        )

    def call(self, op: str, body: bytes = b"", **fields: Any) -> Any:
        command = encode(dict(op=op, **fields))
        while True:
            data = json.loads(self.session.run(command, body))
            if "need" not in data:
                if data.get("code") == "AMBIGUOUS_ID":
                    choices = [self.store.record(n)["id"] for n in data["details"]["ordinals"]]
                    raise CatalogError("AMBIGUOUS_ID", candidates=choices)
                return reply(data)
            for block in data["need"]:
                payload = self.store.raw(block)
                reply(
                    json.loads(self.session.run(encode({"op": "feed", "path": block["path"]}), payload))
                )
