"""Non-interactive interface. stdout is a single envelope unless exporting raw bytes."""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from contextlib import suppress
from typing import BinaryIO, Never

from paperdata.codec import CONTRACT, encode
from paperdata.errors import CatalogError

from . import Catalog, Query, __version__, sync
from .query import MULTI
from .schema import REQUESTS, command


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise CatalogError(field="arguments", reason="see_command_help")


def parser() -> Parser:
    root = Parser(
        prog="confpapers",
        description="Offline AI conference catalog. Full data included. No initialization needed.",
        allow_abbrev=False,
    )
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument("--root", help="Installation directory (or CONFPAPERS_HOME)")
    subs = root.add_subparsers(dest="cmd", required=True)
    schema = subs.add_parser("schema", help="Discover a JSON request and response contract")
    schema.add_argument("command")
    for name in REQUESTS:
        p = subs.add_parser(name, argument_default=argparse.SUPPRESS, allow_abbrev=False)
        p.add_argument(
            "--input", choices=["-"], help="Read a single JSON request on stdin instead of arguments"
        )
        p.add_argument("--snapshot", help="Lowercase SHA-256 of the exact manifest bytes")
        if name == "status":
            p.add_argument("--detail", action="store_true")
        if name == "sync":
            p.add_argument(
                "--from", dest="source", help="Local catalog directory or ZIP. Requires --snapshot"
            )
            p.add_argument("--max-bytes", type=int)
        elif name in ("search", "export", "link"):
            search = p.add_mutually_exclusive_group()
            search.add_argument("--title", help="A copied paper title, treated as a title phrase.")
            search.add_argument(
                "q", nargs="?", help='Space means AND. Use "quoted phrases", OR, -terms or title:word.'
            )
            for group in MULTI:
                p.add_argument(
                    "--" + group[:-1],
                    dest=group,
                    action="append",
                    type=int if group == "years" else str,
                )
            p.add_argument("--sort", choices=("title", "relevance", "year", "oldest"))
            p.add_argument("--author")
            p.add_argument(
                "--expand", action="store_true", help="Also match registered acronym expansions."
            )
            p.add_argument(
                "--explore",
                action="store_true",
                help="Find related papers from a free-text question or topic. Partial matches, no query operators.",
            )
            p.add_argument("--include-inactive", action="store_true")
            p.add_argument(
                "--with-abstract",
                action="store_true",
                help="Require an abstract in this offline snapshot",
            )
            if name == "search":
                p.add_argument("--limit", type=int)
                p.add_argument("--facets")
            if name == "link":
                p.add_argument("--paper")
                p.add_argument("--base")
            if name == "export":
                p.add_argument("--output")
                p.add_argument("--format")
                p.add_argument("--select", action="append", dest="selected_ids")
                p.add_argument("--reason")
        elif name == "get":
            p.add_argument("ids", nargs="*")
        elif name == "resolve":
            p.add_argument("text", nargs="?")
        if name in ("get", "search"):
            p.add_argument("--fields")
            p.add_argument("--cursor")
            p.add_argument("--max-bytes", type=int)
        if name != "export":
            p.add_argument("--format", dest="display", choices=("json", "text"))
    return root


def _unique(pairs: list) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate key")
    return data


def _request(name: str, options: dict) -> dict:
    if options.pop("input", None):
        if options:
            raise CatalogError(field="input", reason="exclusive")
        raw = sys.stdin.buffer.read(2**20 + 1)
        if len(raw) > 2**20:
            raise CatalogError(field="input", maximum=2**20)
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, UnicodeError, RecursionError):
            raise CatalogError(field="input", reason="invalid_json") from None
    else:
        data = options
        if name in ("search", "export", "link"):
            query = {k: data.pop(k) for k in list(data) if k in Query.__dataclass_fields__}
            data["query"] = Query.for_title(data.pop("title"), **query) if "title" in data else query
        for k in ("fields", "facets"):
            if k in data:
                data[k] = [v.strip() for v in data[k].split(",")]
    return data


def _validate(name: str, data: dict) -> None:
    spec = REQUESTS[name]
    if set(data) - set(spec["properties"]) or set(spec["required"]) - set(data):
        raise CatalogError(field="input", reason="unknown_or_missing_field")
    for field, value in data.items():
        kind = spec["properties"][field].get("type")
        if (
            value is None
            or (kind == "boolean" and type(value) is not bool)
            or (
                kind == "string"
                and (not isinstance(value, str) or any(0xD800 <= ord(c) <= 0xDFFF for c in value))
            )
            or (kind == "integer" and type(value) is not int)
        ):
            raise CatalogError(field=field)
    if "query" in data:
        data["query"] = Query.parse(data["query"])


def _run(name: str, data: dict, root: str | None) -> dict:
    if name == "sync":
        return sync(root=root, **data)
    try:
        db = Catalog.open(root=root, snapshot=data.pop("snapshot", None))
    except CatalogError as e:
        if name == "status" and e.code == "SNAPSHOT_MISSING":
            return dict(ok=False, installed=False, error=e.as_dict())
        raise
    with db:
        if name == "status":
            return db.describe(**data)
        if name == "verify":
            return db.verify()
        if name == "resolve":
            return dict(ok=True, snapshot=db.snapshot, contract=CONTRACT, item=db.resolve(**data))
        if name == "get":
            return db.get_many(**data).as_dict()
        if name == "search":
            return db.search(**data).as_dict()
        if name == "link":
            return dict(ok=True, snapshot=db.snapshot, contract=CONTRACT, link=db.review_link(**data))
        return db.export(**data)


def _render(response: dict, display: str) -> bytes:
    if display == "json":
        return encode(response)
    if "items" in response:
        lines = [f"{response['returned']} of {response['total']} · {response['snapshot']}"]
        for item in response["items"]:
            row = item.get("record", item)
            lines.append(f"{row['id']}\t{row.get('title', row.get('status', ''))}")
        if response.get("next_cursor"):
            lines.append("--cursor " + response["next_cursor"])
        return "\n".join(lines).encode()
    return json.dumps(response, ensure_ascii=False, indent=2).encode()


def _emit(stream: BinaryIO, data: bytes) -> bool:
    try:
        stream.write(data + b"\n")
        stream.flush()
        return True
    except OSError:
        # A second flush at interpreter shutdown would replace exit 5
        # with 120 and append a traceback to the JSON diagnostic.
        with suppress(OSError):
            stream.close()
        return False


def main(argv: list[str] | None = None) -> int:
    # Even an argument parser failure must not turn a redirected bibliography
    # into an apparently successful file containing a JSON error.
    args = sys.argv[1:] if argv is None else argv
    raw = "export" in args and (
        "--output=-" in args
        or any(a == "--output" and b == "-" for a, b in zip(args, args[1:], strict=False))
    )
    try:
        options = vars(parser().parse_args(args))
        name = options.pop("cmd")
        root = options.pop("root")
        display = options.pop("display", "json")
        if name == "schema":
            response = command(options["command"])
        else:
            raw = name == "export" and options.get("output") == "-"
            data = _request(name, options)
            raw = name == "export" and data.get("output") == "-"
            _validate(name, data)
            response = _run(name, data, root)
        if not raw and not _emit(sys.stdout.buffer, _render(response, display)):
            raw = True
            raise CatalogError("IO_ERROR")
        return 0 if response.get("ok") else CatalogError(response["error"]["code"]).exit_code
    except CatalogError as exc:
        error = exc
    except KeyboardInterrupt:
        error = CatalogError("INTERRUPTED")
    except OSError:
        error = CatalogError("IO_ERROR")
    except Exception:
        error = CatalogError("UNEXPECTED", diagnostic=secrets.token_hex(6))
    if raw and error.code == "IO_ERROR" and not sys.stdout.closed:
        try:
            sys.stdout.buffer.flush()
        except OSError:
            with suppress(OSError):
                sys.stdout.buffer.close()
    stream = sys.stderr if raw else sys.stdout
    if not _emit(stream.buffer, encode(dict(ok=False, error=error.as_dict()))):
        return CatalogError("IO_ERROR").exit_code
    return error.exit_code
