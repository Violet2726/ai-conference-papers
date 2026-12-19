"""Render an attributed fixed-reference excerpt through the real BabelDOC engine.

This is a typography specimen, not a full-paper translation or semantic-model test.
"""

import argparse
import asyncio
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pymupdf
from babeldoc.docvision.doclayout import DocLayoutModel
from babeldoc.format.pdf.high_level import async_translate
from babeldoc.format.pdf.translation_config import TranslationConfig
from babeldoc.translator.translator import BaseTranslator, OpenAITranslator
from babeldoc.utils.atomic_integer import AtomicInteger

from scisvc.babeldoc_adapter import ACADEMIC_TRANSLATION_PROMPT
from scisvc.catalog import PaperCatalog
from scisvc.config import Settings
from scisvc.content_classification import layout_label, paragraph_input

REFERENCE_PATH = (
    Path(__file__).resolve().parents[1]
    / "tests"
    / "fixtures"
    / "pmlr_icml_2025_layout_reference.json"
)


class FixedReferenceTranslator(OpenAITranslator):
    """Return only the fixed strings in the checked-in reference fixture."""

    def __init__(self, reference: dict):
        BaseTranslator.__init__(self, lang_in="en", lang_out="zh-CN", ignore_cache=True)
        self.model = "manual-reference-fixture"
        self.token_count = AtomicInteger()
        self.prompt_token_count = AtomicInteger()
        self.completion_token_count = AtomicInteger()
        self.cache_hit_prompt_token_count = AtomicInteger()
        self.reference = reference

    @staticmethod
    def _normalized(text: str) -> str:
        text = re.sub(r"(?<=[a-z])[-\u00ad]\s*(?=[a-z])", "", text.casefold())
        return re.sub(r"\s+", " ", text).strip()

    def _translate(self, text: str, layout_label: str = "") -> str:
        value = text.strip()
        normalized = self._normalized(value)
        if normalized == "abstract":
            return self.reference["abstract_heading"]
        if normalized == "do bayesian neural networks actually behave like bayesian models?":
            return self.reference["title"]
        if normalized == "do baye":
            return self.reference["title_prefix_fragment"]
        if normalized.startswith("sian neural networks actually behave like bayesian models?"):
            return self.reference["title_suffix_fragment"]
        if normalized.endswith("introduction") and layout_label == "title":
            placeholder = re.match(r"^(\{v\d+\})\s*\.?\s*Introduction$", value, re.IGNORECASE)
            number = f"{placeholder.group(1)}. " if placeholder else "1. "
            return number + "引言"
        if normalized.startswith("we empirically investigate how well popular"):
            return self.reference["abstract"]
        # All other paper paragraphs and legal/author material stay exactly as published.
        return text

    def do_translate(self, text, rate_limit_params=None):
        if text is None:
            return None
        return self._translate(text)

    def do_llm_translate(self, text, rate_limit_params=None):
        if text is None:
            return None
        if "Return ONLY a valid JSON array." in text and "Input Text:" in text:
            return "[]"
        parsed = paragraph_input(text)
        if parsed is None:
            delimiter = "Now translate the following text:"
            position = text.find(delimiter)
            if position < 0:
                raise ValueError("unrecognized BabelDOC 0.8.1 reference request")
            source = text[position + len(delimiter) :].strip()
            return self._translate(source)
        _prefix, rows, _spacing = parsed
        translated = []
        for row in rows:
            translated.append(
                {
                    "id": row["id"],
                    "output": self._translate(row["input"], layout_label(row)),
                }
            )
        return json.dumps(translated, ensure_ascii=False)


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


async def _render(output_dir: Path) -> dict:
    reference = json.loads(REFERENCE_PATH.read_text(encoding="utf-8"))
    settings = Settings()
    catalog = PaperCatalog(settings)
    paper = await catalog.resolve(reference["paper_id"])
    source = output_dir / "source.pdf"
    source_sha256, source_bytes = await catalog.download(paper, source)
    if source_sha256 != reference["source_sha256"]:
        raise RuntimeError("The pinned conference-paper PDF no longer matches the fixture digest.")
    with pymupdf.open(source) as original:
        source_pages = original.page_count

    output = output_dir / "engine-output"
    work = output_dir / "engine-work"
    output.mkdir()
    work.mkdir()
    translator = FixedReferenceTranslator(reference)
    config = TranslationConfig(
        translator=translator,
        term_extraction_translator=translator,
        input_file=source,
        lang_in="en",
        lang_out="zh-CN",
        doc_layout_model=DocLayoutModel.load_onnx(),
        pages="1-2",
        output_dir=output,
        working_dir=work,
        no_dual=False,
        no_mono=False,
        use_rich_pbar=False,
        auto_extract_glossary=False,
        save_auto_extracted_glossary=False,
        only_include_translated_page=True,
        pool_max_workers=1,
        term_pool_max_workers=1,
        custom_system_prompt=ACADEMIC_TRANSLATION_PROMPT,
    )
    started = time.monotonic()
    finished = None
    async for event in async_translate(config):
        if event.get("type") == "error":
            raise RuntimeError("BabelDOC failed to render the reference specimen.")
        if event.get("type") == "finish":
            finished = event.get("translate_result")
            break
    if finished is None or not finished.mono_pdf_path or not finished.dual_pdf_path:
        raise RuntimeError("BabelDOC did not create both reference layout PDFs.")

    monolingual = output_dir / "reference-monolingual.pdf"
    bilingual = output_dir / "reference-bilingual.pdf"
    shutil.copyfile(finished.mono_pdf_path, monolingual)
    shutil.copyfile(finished.dual_pdf_path, bilingual)
    with pymupdf.open(monolingual) as mono, pymupdf.open(bilingual) as dual:
        if mono.page_count != 2 or dual.page_count != 2:
            raise RuntimeError("The reference specimen did not retain the selected page.")
        mono_text = mono[0].get_text("text")
        dual_text = dual[0].get_text("text")
        if _compact(reference["title"]) not in _compact(mono_text):
            raise RuntimeError("The rendered PDF did not retain the complete fixed title.")
        if reference["abstract_heading"] not in mono_text or "本文通过实证研究" not in mono_text:
            raise RuntimeError("The rendered PDF did not retain the fixed abstract reference.")
        if "简体中文译文" in mono_text or "以下是翻译结果" in mono_text:
            raise RuntimeError("The rendered PDF contains an unwanted translation preface.")
        if "Copyright 2025" not in mono_text:
            raise RuntimeError("The source copyright statement was not retained.")
        if _compact(
            "Do Bayesian Neural Networks Actually Behave Like Bayesian Models?"
        ) not in _compact(dual_text):
            raise RuntimeError("The bilingual PDF did not retain the original title text.")
        if _compact(reference["title"]) not in _compact(dual_text):
            raise RuntimeError("The bilingual PDF did not retain the complete translated title.")
        source_links = len(mono[0].get_links())
        dual_links = len(dual[0].get_links())
        searchable = bool(mono[0].search_for(reference["abstract_heading"]))

    report = {
        "source": {
            "paper_id": reference["paper_id"],
            "sha256": source_sha256,
            "bytes": source_bytes,
            "pages": source_pages,
            "citation": reference["citation"],
            "paper_url": reference["paper_url"],
            "license": reference["license"],
            "license_url": reference["license_url"],
        },
        "scope": reference["scope"],
        "engine": "BabelDOC 0.8.1",
        "outputs": {
            "monolingual_pdf": str(monolingual),
            "bilingual_pdf": str(bilingual),
            "selected_pages": [1, 2],
            "page_count": 2,
            "source_links": source_links,
            "bilingual_links": dual_links,
            "reference_text_searchable": searchable,
        },
        "fixed_reference_fixture_used": True,
        "independently_human_reviewed": False,
        "semantic_quality_verified": False,
        "provider_calls": 0,
        "processing_seconds": round(time.monotonic() - started, 3),
        "peak_memory_mib": getattr(finished, "peak_memory_usage", None),
    }
    (output_dir / "layout-reference-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    renderer = shutil.which("pdftoppm")
    if renderer:
        for kind, pdf in (("mono", monolingual), ("bilingual", bilingual)):
            subprocess.run(
                [
                    renderer,
                    "-f",
                    "1",
                    "-l",
                    "2",
                    "-r",
                    "130",
                    "-png",
                    str(pdf),
                    str(output_dir / f"{kind}-pages"),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=False)
    report = asyncio.run(_render(output_dir))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
