"""Blind, source-based comparison of two trusted public study artifacts, entirely offline."""

import argparse
import json
import random
from collections import Counter
from pathlib import Path

from scripts import benchmark_checkpoint as history
from scripts.inference import SERVER, WEIGHTS
from scripts.public_benchmark import attribution, original
from scripts.test_support import PUBLIC_PAPERS

DIMENSIONS = {
    "omission",
    "meaning",
    "quantity",
    "assignment",
    "direction",
    "terminology",
    "references",
    "math",
    "figures",
    "layout",
    "extraction",
}
VERDICTS = {"pass", "minor", "major", "uncertain"}
SIDES = ("A", "B")


def _load(path):
    return json.loads(path.read_bytes())


def _save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _study(sample, root):
    """Keep metering, model identity, page coverage and warnings out of the review packet."""
    replay = (root / "replay.json").is_file()
    if replay == (root / "paper.json").is_file():
        raise ValueError("Provide one unambiguous study per directory")
    if replay:
        receipt = _load(root / "replay.json")
        if (
            receipt["mode"] != "offline-replay"
            or receipt["source_sha256"] != sample["sha256"]
            or receipt["paper"] != sample["paper"]
            or receipt["reused"] < 1
        ):
            raise ValueError("Incorrect offline replay")
        info = dict(
            mode=receipt["mode"],
            checkpoint=receipt["checkpoint_sha256"],
            usage=dict(reused=receipt["reused"], model_requests=0, total_tokens=0),
        )
        hashes = receipt["pdf_sha256"]
        prefix = "replay"
    else:
        receipt = history.receipt(sample, root)
        profile = _load(root / "inference.json")
        usage = receipt["usage"]
        history.check_usage(root, sample["sha256"], usage)
        checkpoint = root / "checkpoint.json"
        stored = history.read(sample["sha256"], checkpoint)
        mode = profile.get("mode", "legacy")
        inherited = mode in {"comparison", "continuation"}
        if (
            profile["source_sha256"] != sample["sha256"]
            or profile["pages"] != sample["pages"]
            or profile["model"] != receipt["model"]
            or profile["binary_sha256"] != SERVER.digest
            or not any(
                v.name == profile["model"] and v.digest == profile["model_sha256"]
                for v in WEIGHTS.values()
            )
            or mode not in {"fresh", "comparison", "continuation", "legacy"}
            or inherited != bool(profile.get("parent_checkpoint_sha256"))
            or mode == "fresh"
            and (
                profile["resumed"] is not False
                or usage["reused"]
                or not usage["model_requests"]
                or usage["model_requests"] < len(stored.previous)
            )
            or inherited
            and (
                profile["resumed"] is not (mode == "continuation")
                or usage["reused"] > profile["imported_replies"]
            )
        ):
            raise ValueError("Conflicting inference profile")
        info = dict(
            mode=mode,
            model=profile["model"],
            binary_sha256=profile["binary_sha256"],
            threads=profile["threads"],
            slots=profile["slots"],
            tokens_per_slot=profile["tokens_per_slot"],
            model_sha256=profile["model_sha256"],
            study=profile["study_sha256"],
            checkpoint=history.file_digest(checkpoint),
            parent=profile.get("parent_checkpoint_sha256"),
            usage=usage,
            pdf_seconds=receipt["seconds"],
        )
        if (root / "timings.json").is_file():
            times = _load(root / "timings.json")
            info["study_seconds"] = times["study_seconds"]
            info["study_max_child_rss_kib"] = times["max_child_rss_kib"]
        hashes = {k: v["sha256"] for k, v in receipt["files"].items()}
        prefix = "paper"
    for kind in ("monolingual", "bilingual"):
        if history.file_digest(root / f"{prefix}-{kind}.pdf") != hashes[kind]:
            raise ValueError("Reviewed PDF differs from its receipt")
    pages = sample["pages"]
    first, last = (1, sample["source_pages"]) if pages == "all" else (pages["first"], pages["last"])
    mapping = [{"source_page": n, "output_page": n - first + 1} for n in range(first, last + 1)]
    quality = receipt["quality"]
    if quality["page_mapping"] != mapping:
        raise ValueError("Inconsistent source page mapping")
    info.update(
        pdf_sha256=hashes,
        coverage=quality["coverage"],
        level=quality["level"],
        warnings=[dict(code=r["code"], pages=r["source_pages"]) for r in quality["reasons"]],
        semantic_review=quality["semantic_review"],
    )
    return root / f"{prefix}-monolingual.pdf", mapping, info


def _extract(path, prefix, pages, out):
    import pymupdf

    with pymupdf.open(path) as doc:
        for physical, number in pages.items():
            page = doc[number - 1]
            stem = out / f"p{physical}-{prefix}"
            page.get_pixmap(dpi=144, alpha=False).save(str(stem) + ".png")
            stem.with_suffix(".txt").write_text(page.get_text(), encoding="utf-8")


def _contents(packet):
    return {p.name: history.file_digest(p) for p in sorted(packet.iterdir()) if p.is_file()}


def prepare(name, source, studies, questions, output):
    """Only the packet and blank form go to the reader. Retain the key separately."""
    sample = PUBLIC_PAPERS[name]
    if not original(name).verified(source):
        raise ValueError("Review requires the exact publisher PDF")
    if len(studies) != 2 or studies[0].resolve() == studies[1].resolve():
        raise ValueError("Expected two separate studies")
    inputs = [_study(sample, path) for path in studies]
    if not questions:
        raise ValueError("Select source questions before viewing any translation")
    pages = {m["source_page"]: m["output_page"] for m in inputs[0][1]}
    selected = set()
    for q in questions:
        if (
            q["dimension"] not in DIMENSIONS
            or not q["question"].strip()
            or not q["pages"]
            or any(type(n) is not int or n not in pages for n in q["pages"])
        ):
            raise ValueError("Missing question or page outside the translated selection")
        selected.update(q["pages"])
    packet = output / "packet"
    output.mkdir(parents=True, exist_ok=False)
    packet.mkdir()
    _extract(source, "source", {p: p for p in sorted(selected)}, packet)
    order = [0, 1]
    random.SystemRandom().shuffle(order)
    key = {}
    for label, i in zip(SIDES, order, strict=True):
        pdf, _, record = inputs[i]
        _extract(pdf, label, {p: pages[p] for p in sorted(selected)}, packet)
        key[label] = dict(input=i + 1, **record)
    (packet / "SOURCES.txt").write_text("\n".join(attribution(name)) + "\n", encoding="utf-8")
    _save(packet / "questions.json", questions)
    manifest = dict(
        paper=sample["paper"],
        source_sha256=sample["sha256"],
        packet=history.fingerprint(_contents(packet)),
        studies=key,
    )
    _save(output / "key.json", manifest)
    _save(
        output / "answers.json",
        dict(
            review=history.fingerprint(manifest),
            reviewer="",
            previously_seen=None,
            findings=[
                dict(question=q, source="", **{s: dict(verdict="", evidence="") for s in SIDES})
                for q in questions
            ],
        ),
    )


def report(root, answers):
    """Reject incomplete score sheets. Never modify a product quality record."""
    key = _load(root / "key.json")
    folder = root / "packet"
    if (
        answers["review"] != history.fingerprint(key)
        or history.fingerprint(_contents(folder)) != key["packet"]
    ):
        raise ValueError("The question set, artifacts or answer sheet changed")
    if answers["reviewer"] not in {"human", "ai"} or type(answers["previously_seen"]) is not bool:
        raise ValueError("State the reviewer type and any prior exposure to the translations")
    questions = _load(folder / "questions.json")
    counts = {label: {} for label in SIDES}
    for q, finding in zip(questions, answers["findings"], strict=True):
        if finding["question"] != q:
            raise ValueError("A question was changed or answered out of order")
        if not finding["source"].strip():
            raise ValueError("Record what the original says or shows")
        for side in SIDES:
            rating = finding[side]
            verdict = rating["verdict"]
            if verdict not in VERDICTS or not rating["evidence"].strip():
                raise ValueError("Both readings require a verdict and page evidence")
            counts[side].setdefault(q["dimension"], Counter())[verdict] += 1
    return dict(
        **key,
        reviewer=answers["reviewer"],
        previously_seen=answers["previously_seen"],
        counts=counts,
        findings=answers["findings"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    build = actions.add_parser("prepare")
    build.add_argument("paper", choices=PUBLIC_PAPERS)
    build.add_argument("pdf", type=Path)
    build.add_argument("studies", type=Path, nargs=2)
    build.add_argument("--questions", type=Path, required=True)
    build.add_argument("--output", type=Path, required=True)
    read = actions.add_parser("report")
    read.add_argument("folder", type=Path)
    read.add_argument("--answers", type=Path)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.paper, args.pdf, args.studies, _load(args.questions)[args.paper], args.output)
    else:
        result = report(args.folder, _load(args.answers or args.folder / "answers.json"))
        print(json.dumps(result, ensure_ascii=False, indent=2))
