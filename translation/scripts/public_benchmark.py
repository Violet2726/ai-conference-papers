"""Run credited, pinned PDF samples against the isolated loopback test server."""

import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from scripts.benchmark_checkpoint import check_usage
from scripts.edition_checks import compare_editions, editions_match
from scripts.inference import BUILD
from scripts.live_acceptance import run
from scripts.test_support import HOLDOUT_PAPERS, PUBLIC_PAPERS, READER_PAPERS, reference_papers

LICENSE = "https://creativecommons.org/licenses/by/4.0/"


def download(sample: dict, destination: Path) -> None:
    url = sample.get("pdf_url") or sample["url"].rstrip("/") + ".pdf"
    subprocess.run(
        [
            "curl",
            "--fail",
            "--silent",
            "--show-error",
            "--location",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--max-time",
            "120",
            "--max-filesize",
            str(32 << 20),
            "--retry",
            "3",
            "--output",
            destination,
            url,
        ],
        check=True,
    )
    with destination.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sample["sha256"]:
            raise ValueError("The paper no longer matches the authorized edition")


def prepare(name: str, directory: Path, model: str, *, summaries: bool = True) -> None:
    sample = PUBLIC_PAPERS[name]
    if name in READER_PAPERS:
        year = sample["paper"].split("-")[1]
        rights = f"© {year} Association for Computational Linguistics"
    else:
        if sample["license"] != LICENSE:
            raise ValueError("Review the distribution terms before evaluation")
        rights = sample["copyright"]
    directory.mkdir(parents=True, exist_ok=False)
    lines = [
        "Unreviewed automatic Chinese translations for evaluation. Errors may be present.",
        sample["title"],
        sample["authors"],
        f"{rights}. {sample['url']}",
        f"CC BY 4.0 {LICENSE}",
        "Changes include machine translation, reflow and a side-by-side layout.",
        "checkpoint.json records unreviewed replies and acknowledged glossary length stops.",
        "It may include rejected translations and incomplete phrases.",
        "usage-by-purpose.json counts this run's PDF model dispatches. Timings can overlap.",
        f"{model}. No model weights included.",
    ]
    if (pages := sample["pages"]) != "all":
        lines.append(f"Translated source pages {pages['first']}–{pages['last']}.")
    if "pdf_url" in sample:
        lines.append("Publisher PDF " + sample["pdf_url"])
    if "license_notice" in sample:
        lines.append(sample["license_notice"])
    if summaries and name in READER_PAPERS:
        references = [
            {key: record[key] for key in ("paper_id", "authors", "source_url", "title", "abstract")}
            for record in reference_papers()
        ]
        (directory / "references.json").write_text(
            json.dumps(references, ensure_ascii=False, indent=2)
        )
        lines.append(
            "The summary sources and their authors are listed in references.json in test order."
        )
    (directory / "SOURCES.txt").write_text("\n".join(lines) + "\n")


def cases(selections):
    names = []
    for selection in selections:
        names.extend(HOLDOUT_PAPERS if selection == "holdout" else [selection])
    if len(names) != len(set(names)) or not set(names) <= PUBLIC_PAPERS.keys():
        raise ValueError("Each paper must have one unambiguous selection")
    return names


def evaluate(args, *, also=(), frozen=None, model_key=None, profile=None, previous=None) -> None:
    names = cases([args.sample, *also])
    grouped = len(names) > 1 or args.sample == "holdout"
    if not names or args.output.exists():
        raise ValueError("Provide a new output directory and a nonempty study")
    # Check every authorized input before the first request. No submitted
    # translation is automatically retried, even after a partial study.
    with tempfile.TemporaryDirectory() as tmp:
        pdfs = {}
        for name in names:
            pdfs[name] = Path(tmp) / f"{name}.pdf"
            download(PUBLIC_PAPERS[name], pdfs[name])
        failed = []
        need_summaries = not previous
        for name, pdf in pdfs.items():
            sample = PUBLIC_PAPERS[name]
            out = args.output / name if grouped else args.output
            prepare(name, out, args.model, summaries=need_summaries)
            pages = sample["pages"]
            if profile:
                record = dict(profile, llama_cpp=BUILD, source_sha256=sample["sha256"], pages=pages)
                (out / "inference.json").write_text(json.dumps(record, indent=2))
            extent = "all" if pages == "all" else f"{pages['first']}–{pages['last']}"
            print(f"Evaluating {name} (pages {extent} of {sample['source_pages']})", flush=True)
            job = argparse.Namespace(
                model=args.model,
                port=args.port,
                assets=args.assets,
                bwrap=args.bwrap,
                pdf=pdf,
                output=out,
                only_pdf=name not in READER_PAPERS or not need_summaries,
                paper_id=sample["paper"] if name in READER_PAPERS else None,
                pages=None if pages == "all" else (pages["first"], pages["last"]),
                record_benchmark=True,
                frozen=frozen,
                model_key=model_key,
                previous=previous,
            )
            if not job.only_pdf:
                need_summaries = False
            if not run(job):
                # A terminal task failure doesn't prevent the next independent
                # paper from running, but must fail the study at the end.
                failed.append(name)
                continue
            review = json.loads((out / "paper.json").read_bytes())
            if (
                review["source_sha256"] != sample["sha256"]
                or review["source_pages"] != sample["source_pages"]
                or review["pages"] != pages
                or review["status"] != "succeeded"
                or set(review["files"]) != {"monolingual", "bilingual"}
            ):
                raise ValueError(f"Unexpected output for {name}")
            check_usage(out, sample["sha256"], review["usage"])
            first, last = job.pages or (1, sample["source_pages"])
            checks = compare_editions(
                pdf,
                out / "paper-monolingual.pdf",
                out / "paper-bilingual.pdf",
                first,
            )
            (out / "page-checks.json").write_text(json.dumps(checks, indent=2))
            if not editions_match(checks, range(first, last + 1)):
                failed.append(name)
        if failed:
            raise SystemExit(f"Failed public cases: {', '.join(failed)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", choices=[*PUBLIC_PAPERS, "holdout"], required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--port", type=int, default=18847)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--bwrap", type=Path, required=True)
    evaluate(parser.parse_args())
