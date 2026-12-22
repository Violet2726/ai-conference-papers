"""Reopen a complete local synthetic corpus run and summarize repeatable checks as JSON."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from statistics import median

from scripts.corpus.evaluate import assess
from scripts.corpus.features import layout_checks
from scripts.corpus.specimens import DEVELOPMENT_COUNT, HEADINGS, LAYOUTS, TOTAL, make_specimen


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _durations(values):
    ordered = sorted(values)
    return dict(
        median=round(median(values), 3),
        p95=ordered[math.ceil(len(ordered) * 0.95) - 1],
        max=ordered[-1],
    )


def summarize(root: Path) -> dict:
    raw = (root / "measurements.jsonl").read_bytes()
    rows = [json.loads(line) for line in raw.splitlines()]
    if sorted(r["number"] for r in rows) != list(range(1, TOTAL + 1)):
        raise ValueError(f"Expected each specimen from 1 through {TOTAL} exactly once")
    if len(set(r["input_sha256"] for r in rows)) != TOTAL:
        raise ValueError("Duplicate source material")
    splits = Counter()
    counts = Counter()
    stages = {}
    checks = Counter()
    failed = []
    levels = Counter()
    reasons = Counter()
    for row in rows:
        n = row["number"]
        specimen = make_specimen(n)
        prefix = "development" if n <= DEVELOPMENT_COUNT else "reserved"
        if (
            row["split"] != prefix
            or row["family"] != specimen.family
            or row["input_sha256"] != _sha(specimen.data)
            or row["backend"] != "fixed_local_response"
            or row["semantic_review"] != "not_performed"
        ):
            raise ValueError(f"Wrong input, split or run type for {n}")
        sub = root / f"{n:02d}-{specimen.family}"
        if not row["passed"] or set(row["outputs"]) != {"monolingual", "bilingual"}:
            failed.append(dict(number=n, issue="service"))
            continue
        for kind, meta in row["outputs"].items():
            data = (sub / f"{kind}.pdf").read_bytes()
            if len(data) != meta["bytes"] or _sha(data) != meta["sha256"]:
                raise ValueError(f"Output altered after measurement for {n} {kind}")
            counts["verified_files"] += 1
            for p, results in layout_checks(specimen, data, kind):
                for name, ok in results.items():
                    checks[name] += 1
                    if not ok:
                        failed.append(dict(number=n, output=kind, page=p, issue=name))
        replay = row.copy()
        if not assess(replay, specimen, sub) or replay["files"] != row["files"]:
            failed.append(dict(number=n, issue="recheck"))
            continue
        counts["matched_number_cue_pairs"] += sum(
            page["paired"] for file in replay["files"].values() for page in file["pages"]
        )
        counts["mapped_source_pages"] += len(HEADINGS)
        counts["tracked_rows"] += row["quality"]["coverage"]["verified"]
        counts["retained_rows"] += row["quality"]["coverage"]["retained"]
        counts["observed_fixed_requests"] += row["calls_observed"]
        counts["cleanup"] += row["cleanup"]
        counts["same_task_on_replay"] += row["replay_same_task"]
        counts["monotone_progress"] += row["progress_monotone"]
        if not row["progress_monotone"]:
            failed.append(dict(number=n, issue="progress"))
        for phase, elapsed in row["observed_stages"]:
            stages.setdefault(phase, []).append(elapsed)
        splits[prefix] += 1
        levels[row["quality"]["level"]] += 1
        reasons.update(item["code"] for item in row["quality"]["reasons"])
    return dict(
        backend="fixed_local_response",
        semantic_review="not_performed",
        measurements_sha256=_sha(raw),
        families=len(LAYOUTS),
        documents=len(rows),
        basic_checks_passed=splits,
        counts=counts,
        additional_checks=checks,
        observed_stage_start_seconds={
            phase: dict(observed=len(values), **_durations(values))
            for phase, values in stages.items()
        },
        levels=levels,
        reasons=reasons,
        seconds={
            k: _durations([r[k] for r in rows])
            for k in ("upload_s", "task_s", "total_s", "response_seconds")
        },
        memory_sample="process RSS sum sampled every 200 ms, including shared mappings",
        peak={k: max(row["peak"][k] for row in rows) for k in ("rss_sum_bytes", "workspace_bytes")},
        failures_by_type=Counter(err["issue"] for err in failed),
        failures=failed,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    report = summarize(parser.parse_args().directory)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(int(bool(report["failures"])))
