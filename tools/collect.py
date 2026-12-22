"""Explicit operator command. Acquisition is separate from compilation and installation."""

import argparse
import json
from pathlib import Path

from .acquire import build
from .validate import validate


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--venue", action="append")
    p.add_argument("--year", type=int, action="append")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--offline", action="store_true")
    p.add_argument("--refresh", action="store_true")
    args = p.parse_args()
    manifest = build(
        args.venue, args.year, data_root=args.output, offline=args.offline, refresh=args.refresh
    )
    report = validate(args.output, complete=not (args.venue or args.year))
    if not report.ok:
        raise SystemExit("Inconsistent private inputs. Check sources before compiling a release.")
    print(json.dumps(manifest["totals"]))


if __name__ == "__main__":
    main()
