"""Contract discovery. CLI requests, responses and release definitions share these schemas."""

from __future__ import annotations

from paperdata.codec import CONTRACT, PAPER_FIELDS, ROOT_ROLES
from paperdata.codec import PAGE as PAGE_SIZE
from paperdata.errors import RULES, CatalogError

from .export import FORMATS
from .query import FACETS, MULTI, SORTS

SCHEMA = "https://json-schema.org/draft/2020-12/schema"
TEXT = {"type": "string"}
NUM = {"type": "integer", "minimum": 0}
YES = {"type": "boolean"}
PIN = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
ID = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9]{1,15}-[0-9]{4}-[A-Za-z0-9_-][A-Za-z0-9._-]*$"}
NULLABLE = {"type": ["string", "null"]}
URL = {"type": "string", "pattern": r"^https://[^\s]+$"}
ONE = {"type": "integer", "minimum": 1}
CURSOR = {**TEXT, "maxLength": 512, "pattern": "^[A-Za-z0-9_-]+$"}


def arr(item: dict, **constraints) -> dict:
    return {"type": "array", "items": item, **constraints}


def obj(values: dict, required: tuple | None = None, *, extra: bool = False) -> dict:
    return {
        "type": "object",
        "properties": values,
        "required": list(values if required is None else required),
        "additionalProperties": extra,
    }


QUERY = obj(
    {
        "q": {**TEXT, "maxLength": 512, "default": ""},
        **{
            k: arr(
                {"type": "integer", "minimum": 1900, "maximum": 2200}
                if k == "years"
                else {**TEXT, "minLength": 1, "maxLength": 512},
                maxItems=128,
                default=[],
            )
            for k in MULTI
        },
        "author": {**TEXT, "maxLength": 160, "default": ""},
        "sort": {"enum": list(SORTS), "default": "relevance"},
        "expand": {**YES, "default": False},
        "explore": {
            **YES,
            "default": False,
            "description": "Rank a free-text topic by partial matches in titles, abstracts and topics. No query operators.",
        },
        "include_inactive": {**YES, "default": False},
        "with_abstract": {**YES, "default": False},
    },
    (),
)
EVIDENCE = obj(
    {
        "source": TEXT,
        "publication": NULLABLE,
        "locator": URL,
        "observed_on": {**TEXT, "format": "date"},
        "metadata": TEXT,
        "doi_unresolved_on": {**TEXT, "format": "date"},
        "preprint": URL,
        "abstract": {
            "anyOf": [
                {"type": "null"},
                obj(
                    {
                        "provider": {
                            "enum": [
                                "proceedings",
                                "archive",
                                "openreview",
                                "arxiv",
                                "program",
                                "publisher_pdf",
                                "openalex",
                                "semanticscholar",
                                "synthetic",
                            ]
                        },
                        "locator": URL,
                        "observed_on": {**TEXT, "format": "date"},
                        "transform": {"const": "normalized_plain_text"},
                    }
                ),
            ]
        },
        "missing": {
            "type": "object",
            "additionalProperties": {"enum": ["not_provided", "ambiguous", "unverified"]},
        },
        "notice": NULLABLE,
        "effective_on": NULLABLE,
    },
    (
        "source",
        "publication",
        "locator",
        "observed_on",
        "metadata",
        "abstract",
        "missing",
        "notice",
        "effective_on",
    ),
)
PAPER = obj(
    {
        "id": ID,
        "title": TEXT,
        "venue": TEXT,
        "year": ONE,
        "authors": arr(TEXT),
        "abstract": NULLABLE,
        "topic": NULLABLE,
        "track": TEXT,
        "presentation": NULLABLE,
        "status": {"enum": ["published", "accepted", "withdrawn", "retracted"]},
        "doi": NULLABLE,
        "openreview_id": NULLABLE,
        "url": URL,
        "pdf_url": {"anyOf": [URL, {"type": "null"}]},
        "evidence": EVIDENCE,
        "relations": arr(obj({"kind": {"enum": ["version_of", "corrects", "replaces"]}, "id": ID})),
    }
)
REVIEW = obj(
    {
        "kind": {"const": "review"},
        "contract": {"const": CONTRACT},
        "snapshot": PIN,
        "query": QUERY,
        "selection": {"enum": ["selected", "all"]},
        "ids": arr(ID, minItems=1, maxItems=5000),
        "created_at": {**TEXT, "format": "date-time"},
        "reason": {**TEXT, "maxLength": 512},
    },
    ("kind", "contract", "snapshot", "query", "selection", "created_at"),
)
REVIEW["if"] = {"properties": {"selection": {"const": "selected"}}}
REVIEW["then"] = {"required": ["ids"]}
REVIEW["else"] = {"not": {"required": ["ids"]}}
ERROR = obj(
    {
        "code": {"enum": sorted(RULES)},
        "message": TEXT,
        "action": TEXT,
        "details": {"type": "object"},
    },
    ("code", "message", "action"),
)
DESCRIPTOR = obj(
    {
        "role": {"enum": list(ROOT_ROLES)},
        "path": {**TEXT, "pattern": r"^(?:[a-z0-9][a-z0-9_-]*/)*[a-z0-9][a-z0-9_-]*\.json\.gz$"},
        "bytes": ONE,
        "max_decoded_bytes": ONE,
        "records": ONE,
        "sha256": PIN,
        "edition": TEXT,
        "bucket": NUM,
        "first": TEXT,
        "last": TEXT,
    },
    ("role", "path", "bytes", "max_decoded_bytes", "records", "sha256"),
)
MANIFEST = obj(
    {
        "contract": {"const": CONTRACT},
        "release": TEXT,
        "records": ONE,
        "page_size": {"const": PAGE_SIZE},
        "synthetic": YES,
        "observed_on": TEXT,
        "editions": arr(
            obj(
                {
                    "key": TEXT,
                    "venue": TEXT,
                    "year": ONE,
                    "records": ONE,
                    "status": TEXT,
                    "observed_on": TEXT,
                    "gap": NULLABLE,
                    "coverage": {"type": "object", "additionalProperties": NUM},
                    "tracks": {"type": "object", "additionalProperties": ONE},
                    "inactive": NUM,
                }
            ),
            minItems=1,
        ),
        "files": arr(DESCRIPTOR, minItems=1),
    }
)
PARAMS = {"snapshot": PIN}
PAGED = {"cursor": CURSOR, "max_bytes": {**ONE, "maximum": 8388608, "default": 16384}}
FIELDS = arr({"enum": list(PAPER_FIELDS)})
REQUESTS = {
    "status": obj({**PARAMS, "detail": YES}, ()),
    "verify": obj(PARAMS, ()),
    "search": obj(
        {
            **PARAMS,
            **PAGED,
            "query": QUERY,
            "limit": {**ONE, "maximum": 50, "default": 10},
            "fields": arr({"enum": [*PAPER_FIELDS, "match"]}),
            "facets": arr({"enum": list(FACETS)}),
        },
        ("query",),
    ),
    "get": obj(
        {
            **PARAMS,
            **PAGED,
            "max_bytes": {**ONE, "maximum": 8388608, "default": 65536},
            "ids": arr({**TEXT, "maxLength": 2048}, minItems=1, maxItems=50),
            "fields": FIELDS,
        },
        ("ids",),
    ),
    "resolve": obj({**PARAMS, "text": {**TEXT, "minLength": 1, "maxLength": 2048}}, ("text",)),
    "link": obj({**PARAMS, "query": QUERY, "paper": ID, "base": TEXT}, ("query",)),
    "export": obj(
        {
            **PARAMS,
            "query": QUERY,
            "format": {"enum": list(FORMATS)},
            "output": {**TEXT, "minLength": 1},
            "selected_ids": arr(ID, minItems=1, maxItems=5000, uniqueItems=True),
            "reason": {**TEXT, "maxLength": 512},
        },
        ("query", "output", "format"),
    ),
    "sync": obj(
        {
            **PARAMS,
            "source": TEXT,
            "max_bytes": {**ONE, "maximum": 2147483648},
        },
        (),
    ),
}
REQUESTS["sync"]["dependentRequired"] = {"source": ["snapshot"]}
HEAD = {"ok": YES, "contract": {"const": CONTRACT}, "snapshot": PIN}
PROJECTED = obj(
    {**PAPER["properties"], "match": arr({"type": "object"}), "abstract_missing": TEXT}, ("id",)
)
PAGE = {
    **HEAD,
    "complete": YES,
    "total": NUM,
    "items": arr(PROJECTED),
    "returned": NUM,
    "next_cursor": {"anyOf": [CURSOR, {"type": "null"}]},
    "warnings": arr(TEXT),
}
OUTPUTS = {
    "search": obj(
        {
            **PAGE,
            "query": QUERY,
            "scope": obj({"editions": ONE, "records": NUM, "abstracts": NUM}),
            "facets": {"type": "object"},
            "expansions": {"type": "object"},
            "terms": arr(TEXT),
            "unmatched": arr(TEXT),
        },
        (*PAGE, "query", "scope"),
    ),
    "get": obj(
        {
            **PAGE,
            "items": arr(
                obj(
                    {"status": TEXT, "record": PROJECTED, "id": TEXT, "index": NUM}, ("index", "status")
                )
            ),
            "error": ERROR,
        },
        tuple(PAGE),
    ),
    "resolve": obj({**HEAD, "item": PROJECTED}),
    "link": obj({**HEAD, "link": TEXT}),
    "status": obj({"ok": YES, "installed": YES}, extra=True),
    "verify": obj({**HEAD, "records": NUM, "bytes": NUM, "files": NUM, "release": TEXT}),
    "export": obj(
        {
            **HEAD,
            "records": NUM,
            "total": NUM,
            "bytes": NUM,
            "sha256": PIN,
            "format": {"enum": list(FORMATS)},
        },
        extra=True,
    ),
}
OUTPUTS["sync"] = OUTPUTS["verify"]


def command(name: str) -> dict:
    if name not in REQUESTS:
        raise CatalogError(field="command", available=sorted(REQUESTS))
    return dict(
        ok=True,
        contract=CONTRACT,
        command=name,
        input={"$schema": SCHEMA, **REQUESTS[name]},
        output={
            "$schema": SCHEMA,
            "anyOf": [OUTPUTS[name], obj({"ok": {"const": False}, "error": ERROR})],
        },
        exit_codes={k: v[0] for k, v in RULES.items()},
    )
