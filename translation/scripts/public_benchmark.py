"""Run credited, pinned PDF samples against the isolated loopback test server."""

import argparse
import json
import shutil
import tempfile
from pathlib import Path

from scripts.benchmark_checkpoint import check_usage
from scripts.edition_checks import compare_editions, editions_match
from scripts.inference import BUILD, Download
from scripts.live_acceptance import run
from scripts.test_support import HOLDOUT_PAPERS, PUBLIC_PAPERS, READER_PAPERS, reference_papers

LICENSE = "https://creativecommons.org/licenses/by/4.0/"


def original(name: str) -> Download:
    sample = PUBLIC_PAPERS[name]
    if name in HOLDOUT_PAPERS and sample["license"] != LICENSE:
        raise ValueError("Review the distribution terms before evaluation")
    size = sample["source_bytes"]
    if type(size) is not int or not 0 < size <= 32 << 20:
        raise ValueError("Expected a public PDF up to 32 MiB")
    url = sample.get("pdf_url") or sample["url"].rstrip("/") + ".pdf"
    return Download(name, url, sample["sha256"], size, timeout=120)


def sources(names: list[str], cache: Path, scratch: Path) -> dict[str, Path]:
    """Keep a verified snapshot for the whole study, independent of cache eviction."""
    pdfs = {}
    for name in names:
        spec = original(name)
        path = scratch / f"{name}.pdf"
        shutil.copyfile(spec.fetch(cache), path)
        if not spec.verified(path):
            raise ValueError("The paper no longer matches the authorized edition")
        pdfs[name] = path
    return pdfs


def attribution(name: str) -> list[str]:
    sample = PUBLIC_PAPERS[name]
    if name in READER_PAPERS:
        year = sample["paper"].split("-")[1]
        rights = f"© {year} Association for Computational Linguistics"
    else:
        rights = sample["copyright"]
    lines = [
        "Unreviewed automatic Chinese translations for evaluation. Errors may be present.",
        sample["title"],
        sample["authors"],
        f"{rights}. {sample['url']}",
        f"CC BY 4.0 {LICENSE}",
        "Changes include machine translation, reflow and a side-by-side layout.",
    ]
    if (pages := sample["pages"]) != "all":
        lines.append(f"Translated source pages {pages['first']}–{pages['last']}.")
    if "pdf_url" in sample:
        lines.append("Publisher PDF " + sample["pdf_url"])
    if "license_notice" in sample:
        lines.append(sample["license_notice"])
    return lines


def prepare(name: str, directory: Path, model: str, *, summaries: bool = True) -> None:
    directory.mkdir(parents=True, exist_ok=False)
    lines = attribution(name) + [
        "checkpoint.json records unreviewed replies and acknowledged glossary length stops.",
        "It may include rejected translations and incomplete phrases.",
        "usage-by-purpose.json counts this run's PDF model dispatches. Timings can overlap.",
        f"{model}. No model weights included.",
    ]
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


def evaluate(args, pdfs, *, frozen=None, model_key=None, profile=None, previous=None) -> int:
    """Return the number of new requests made by all successful tasks."""
    if not pdfs or args.output.exists():
        raise ValueError("Provide a new output directory and a nonempty study")
    grouped = len(pdfs) > 1
    failed = []
    requests = 0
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
        requests += review["usage"]["model_requests"]
        if not job.only_pdf:
            for index, _ in enumerate(reference_papers(), 1):
                summary = json.loads((out / f"summary-{index}.json").read_bytes())
                if summary["status"] != "succeeded":
                    raise ValueError(f"Unexpected summary receipt for {name}")
                requests += summary["usage"]["model_requests"]
        first, last = job.pages or (1, sample["source_pages"])
        checks = compare_editions(
            pdf,
            out / "paper-monolingual.pdf",
            out / "paper-bilingual.pdf",
            first,
        )
        (out / "page-checks.json").write_text(json.dumps(checks, indent=2))
        if not editions_match(checks, range(first, last + 1), review["quality"]):
            failed.append(name)
    if failed:
        raise SystemExit(f"Failed public cases: {', '.join(failed)}")
    return requests


def main(args) -> None:
    if args.output.exists():
        raise ValueError("Provide a new output directory")
    with tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        pdfs = sources(cases([args.sample]), scratch, scratch)
        evaluate(args, pdfs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", choices=[*PUBLIC_PAPERS, "holdout"], required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--port", type=int, default=18847)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--bwrap", type=Path, required=True)
    main(parser.parse_args())
