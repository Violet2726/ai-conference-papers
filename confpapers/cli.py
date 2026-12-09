"""Command line interface: ``python -m confpapers <command>`` (or ``confpapers`` when installed)."""
from __future__ import annotations

import argparse
import contextlib
import gzip
import json
import shutil
import sys
from pathlib import Path
from typing import Optional

from . import dataset, formats, index, schema, stats

EPILOG = """examples:
  python -m confpapers search "retrieval augmented generation" -v ACL -y 2024-2026
  python -m confpapers search retrieval -v "ACM MM,WWW,SIGIR" -y 2023-2026
  python -m confpapers search agent memory --any -n 50 -f md -o reading-list.md
  python -m confpapers search diffusion --topic "Computer Vision" --presentation oral -f bib
  python -m confpapers search -v NeurIPS -y 2025 --track "Datasets" -n 0 -f csv -o dnb.csv
  python -m confpapers topics -v ICML -y 2026
  python -m confpapers show acl-2024-long.1
"""


def _venues(value: str) -> list[str]:
    try:
        return dataset.parse_venues(value) or []
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _years(value: str) -> list[int]:
    try:
        return dataset.parse_years(value) or []
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"invalid year(s) {value!r}") from error


def _add_filters(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-v", "--venue", type=_venues, action="append", metavar="VENUE",
                        help=f"{', '.join(dataset.VENUES.values())} (repeat or comma-separate)")
    parser.add_argument("-y", "--year", type=_years, action="append", metavar="YEARS",
                        help="2025, 2024-2026 or 2023,2025")


def _flatten(values) -> Optional[list]:
    if not values:
        return None
    return sorted({item for group in values for item in group})


@contextlib.contextmanager
def _output(path: Optional[str], newline: Optional[str] = None):
    if path:
        with open(path, "w", encoding="utf-8", newline=newline) as fh:
            yield fh
    else:
        yield sys.stdout


def cmd_search(args) -> int:
    results = index.search(
        args.terms, venue=_flatten(args.venue), year=_flatten(args.year), track=args.track, topic=args.topic,
        author=args.author, presentation=args.presentation, any_term=args.any, raw=args.raw,
        sort=args.sort, limit=args.limit,
    )
    with _output(args.output, newline="" if args.format == "csv" else None) as out:
        formats.write(results, args.format, out)
    sys.stdout.flush()
    if args.output or args.format == "text":
        where = f" -> {args.output}" if args.output else ""
        print(f"{len(results)} result(s){where}", file=sys.stderr)
    return 0


def cmd_show(args) -> int:
    status = 0
    records = []
    for pid in args.ids:
        record = dataset.get(pid)
        if record is None:
            print(f"not found: {pid}", file=sys.stderr)
            status = 1
        else:
            records.append(record)
    if args.format == "json":
        formats.write(records, "json", sys.stdout)
        return status
    for record in records:
        for name in dataset.FIELDS:
            value = record[name]
            if name == "authors":
                value = "; ".join(value)
            print(f"{name:>13}: {'' if value is None else value}")
        print()
    return status


def cmd_stats(args) -> int:
    root = dataset.local_data_dir()
    if args.write:
        if root is None:
            print("--write needs a checkout with a data/ directory", file=sys.stderr)
            return 1
        manifest = stats.compute_manifest(root, stats.load_manifest(root))
        stats.write_manifest(root, manifest)
        if root.resolve() == (dataset.REPO_DIR / "data").resolve():
            for path in stats.update_readmes(manifest):
                print(f"updated {path.name}", file=sys.stderr)
    else:
        manifest = dataset.manifest()
    if args.format == "json":
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
    else:
        print(stats.render_table(manifest, args.lang), end="")
    return 0


def cmd_topics(args) -> int:
    rows = index.facets(args.field, venue=_flatten(args.venue), year=_flatten(args.year))
    for value, count in rows:
        print(f"{count:7,}  {value}")
    return 0


def cmd_validate(args) -> int:
    from .validate import main

    return main(Path(args.data) if args.data else None, complete=args.complete)


def cmd_index(args) -> int:
    target = Path(args.output) if args.output else index.index_path()
    if args.output:
        index.build_index(target, dataset.data_files())
    else:
        index.ensure_index(target, rebuild=args.rebuild)
    print(target)
    return 0


def cmd_bundle(args) -> int:
    """Release assets: one gzipped JSONL, one gzipped CSV and the SQLite FTS index."""
    out = Path(args.directory)
    out.mkdir(parents=True, exist_ok=True)
    with gzip.open(out / "papers.jsonl.gz", "wt", encoding="utf-8", newline="\n") as fh:
        formats.write_jsonl(dataset.iter_papers(), fh)
    with gzip.open(out / "papers.csv.gz", "wt", encoding="utf-8", newline="") as fh:
        formats.write_csv(dataset.iter_papers(), fh)
    index.build_index(out / "papers.sqlite", dataset.data_files())
    root = dataset.local_data_dir()
    if root is not None:
        shutil.copyfile(root / stats.MANIFEST_NAME, out / "manifest.json")
    for path in sorted(out.iterdir()):
        print(f"{path.stat().st_size:>12,}  {path}")
    return 0


def cmd_build(args) -> int:
    from .build import BuildError, build

    try:
        build(_flatten(args.venue), _flatten(args.year), refresh=args.refresh, offline=args.offline)
    except BuildError as error:
        print(f"build finished with errors: {error}", file=sys.stderr)
        return 1
    return 0


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="confpapers",
        description="Search and maintain the CCF-A main-conference paper dataset.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("search", help="search paper metadata and abstracts (BM25) with filters", epilog=EPILOG,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("terms", nargs="*", help="words or quoted phrases; all must match unless --any; 'agent*' = prefix")
    _add_filters(p)
    p.add_argument("--track", help="substring of the track, e.g. Main, Long, Datasets, Social Impact")
    p.add_argument("--topic", help="substring of the topic, e.g. 'Large Language Models' (see `topics`)")
    p.add_argument("--author", help="substring of an author name")
    p.add_argument("--presentation", choices=[value.lower() for value in schema.PRESENTATIONS], type=str.lower)
    p.add_argument("--any", action="store_true", help="match any term instead of all terms")
    p.add_argument("--raw", action="store_true", help="pass the terms to SQLite FTS5 unchanged (NEAR, NOT, ...)")
    p.add_argument("--sort", choices=index.SORTS, default="relevance")
    p.add_argument("-n", "--limit", type=int, default=20, help="maximum results; 0 = no limit (default 20)")
    p.add_argument("-f", "--format", choices=formats.FORMATS, default="text")
    p.add_argument("-o", "--output", help="write to a file instead of stdout")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("show", help="print records by id")
    p.add_argument("ids", nargs="+")
    p.add_argument("-f", "--format", choices=["text", "json"], default="text")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("stats", help="paper counts per venue and year")
    p.add_argument("-f", "--format", choices=["table", "json"], default="table")
    p.add_argument("--lang", choices=["zh", "en"], default="en")
    p.add_argument("--write", action="store_true", help="recompute data/manifest.json and the README tables")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("topics", help="list topic/track/presentation values with counts")
    _add_filters(p)
    p.add_argument("--field", choices=["topic", "track", "presentation"], default="topic")
    p.set_defaults(func=cmd_topics)

    p = sub.add_parser("validate", help="check data files, schema and manifest")
    p.add_argument("--data", help="data directory (default: the checkout's data/)")
    p.add_argument("--complete", action="store_true", help="require all scheduled 2023–2026 editions and source provenance")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("index", help="build the local search index")
    p.add_argument("--rebuild", action="store_true")
    p.add_argument("-o", "--output", help="write a standalone index file here")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("bundle", help="write release assets (jsonl.gz, csv.gz, sqlite)")
    p.add_argument("directory")
    p.set_defaults(func=cmd_bundle)

    p = sub.add_parser("build", help="(maintainers) rebuild data/ from the official sources")
    _add_filters(p)
    cache = p.add_mutually_exclusive_group()
    cache.add_argument("--refresh", action="store_true", help="ignore the download cache")
    cache.add_argument("--offline", action="store_true", help="use cached sources only")
    p.set_defaults(func=cmd_build)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = make_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
