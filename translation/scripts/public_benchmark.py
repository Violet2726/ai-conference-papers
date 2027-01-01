"""Run credited, pinned PDF samples against the isolated loopback test server."""

import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from scripts.edition_checks import compare_editions
from scripts.live_acceptance import run
from scripts.test_support import HOLDOUT_PAPERS, PUBLIC_PAPERS, READER_PAPERS, reference_papers

LICENSE = "https://creativecommons.org/licenses/by/4.0/"


def download(sample: dict, destination: Path) -> None:
    url = sample["url"].rstrip("/") + ".pdf"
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


def prepare(name: str, directory: Path, model: str) -> None:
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
        "checkpoint.json contains unreviewed model replies keyed by digest for offline diagnosis.",
        "It includes rejected translations and incomplete phrases.",
        f"{model}, llama.cpp b13852. No model weights included.",
    ]
    if name in READER_PAPERS:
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


def evaluate(args) -> None:
    grouped = args.sample == "holdout"
    names = list(HOLDOUT_PAPERS) if grouped else [args.sample]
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
        for name, pdf in pdfs.items():
            sample = PUBLIC_PAPERS[name]
            out = args.output / name if grouped else args.output
            prepare(name, out, args.model)
            pages = sample["pages"]
            print(f"Evaluating {name} ({sample['source_pages']} pages)", flush=True)
            job = argparse.Namespace(
                model=args.model,
                port=args.port,
                assets=args.assets,
                bwrap=args.bwrap,
                pdf=pdf,
                output=out,
                only_pdf=name not in READER_PAPERS,
                paper_id=sample["paper"] if name in READER_PAPERS else None,
                pages=None if pages == "all" else (pages["first"], pages["last"]),
                record_benchmark=True,
            )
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
            checks = compare_editions(
                pdf,
                out / "paper-monolingual.pdf",
                out / "paper-bilingual.pdf",
                1 if pages == "all" else pages["first"],
            )
            (out / "page-checks.json").write_text(json.dumps(checks, indent=2))
            if any(
                face["blank"] or not face["text_equal"]
                for page in checks
                for face in (page["original"], page["translation"])
            ):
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
