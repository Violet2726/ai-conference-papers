"""Inspect the actual text layer, region coverage, fonts and geometry of rendered pages."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from scisvc.errors import SAFE_ERRORS, ServiceError
from scisvc.inspection.annotations import _split_reference_blocks
from scisvc.inspection.fidelity import han_sequence
from scisvc.inspection.rendered import (
    _embedded_cjk_fonts,
    _page_text_searchable,
    rule_collision_pages,
)
from scisvc.inspection.words import _token_coverage

type TextBlock = tuple[str, float, float, float, float]


def _pdf_text_block_with_geometry(block) -> TextBlock:
    return (str(block[4]), float(block[0]), float(block[1]), float(block[2]), float(block[3]))


def _unrotated_page_width(page) -> float:
    """Text blocks use the unrotated crop-box frame, even when the page has a rotation."""
    return float(page.cropbox.width)


def within(parent: Path, child: Path) -> bool:
    return child.resolve().is_relative_to(parent.resolve())


def invalid(code: str, **details) -> ServiceError:
    message, status = SAFE_ERRORS[code]
    return ServiceError(code, message, status, details=details)


@dataclass(slots=True)
class PageText:
    texts: list[str] = field(default_factory=list)
    blocks: list[list[str]] = field(default_factory=list)
    geometry: list[list[TextBlock]] = field(default_factory=list)
    widths: list[float] = field(default_factory=list)

    def add(self, page, text: str, blocks: list) -> None:
        self.texts.append(text)
        self.widths.append(_unrotated_page_width(page))
        self.blocks.append([str(block[4]) for block in blocks])
        self.geometry.append([_pdf_text_block_with_geometry(block) for block in blocks])


@dataclass(slots=True)
class SourcePages(PageText):
    references: list[set[int]] = field(default_factory=list)

    @classmethod
    def read(cls, source: Path, bibliography_spans: list[tuple[int, int | None]]) -> SourcePages:
        pages = cls()
        with pymupdf.open(source) as document:
            for number, page in enumerate(document, start=1):
                blocks = page.get_text("blocks")
                pages.add(page, page.get_text("text"), blocks)
                pages.references.append(_split_reference_blocks(blocks, number, bibliography_spans))
        return pages


@dataclass(slots=True)
class OutputPages(PageText):
    original_coverage: list[float] = field(default_factory=list)
    width_ratios: list[float] = field(default_factory=list)
    embedded_fonts: list[str] = field(default_factory=list)
    searchable: int = 0
    unsearchable: list[int] = field(default_factory=list)
    collisions: list[int] = field(default_factory=list)

    def _bilingual(self, source: SourcePages, page, index: int) -> None:
        width = _unrotated_page_width(page)
        midpoint = width / 2
        ratio = width / max(1.0, source.widths[index])
        words = page.get_text("words")
        original = " ".join(w[4] for w in words if (w[0] + w[2]) / 2 < midpoint)
        coverage = _token_coverage(source.texts[index], original)
        self.width_ratios.append(round(ratio, 4))
        self.original_coverage.append(round(coverage, 4))
        if not 1.8 <= ratio <= 2.2 or coverage < 0.9:
            raise invalid(
                "OUTPUT_COVERAGE_FAILED",
                failed_output_page=index + 1,
                original_region_token_coverage=round(coverage, 4),
                dual_to_source_page_width_ratio=round(ratio, 4),
            )
        text = " ".join(w[4] for w in words if (w[0] + w[2]) / 2 >= midpoint)
        blocks = [b for b in page.get_text("blocks") if (b[0] + b[2]) / 2 >= midpoint]
        self.add(page, text, blocks)

    @classmethod
    def read(cls, path: Path, source: SourcePages, kind: str, parse_only: bool) -> OutputPages:
        pages = cls()
        try:
            with pymupdf.open(path) as document:
                if not document.is_pdf or document.is_encrypted or document.is_repaired:
                    raise invalid("OUTPUT_INVALID")
                if document.page_count != len(source.texts):
                    raise invalid("OUTPUT_COVERAGE_FAILED")
                for index, page in enumerate(document):
                    text = page.get_text("text")
                    if kind == "bilingual":
                        pages._bilingual(source, page, index)
                    else:
                        pages.add(page, text, page.get_text("blocks"))
                    # A bilingual source may itself contain Han characters. Test the
                    # translated region, not a match in the original half alone.
                    translated = pages.texts[index]
                    if not parse_only and han_sequence(translated):
                        if _page_text_searchable(page, translated):
                            pages.searchable += 1
                        else:
                            pages.unsearchable.append(index + 1)
                if not parse_only:
                    if pages.unsearchable and not pages.searchable:
                        raise invalid("OUTPUT_INVALID", pdf_unsearchable_pages=pages.unsearchable)
                    if pages.searchable:
                        pages.embedded_fonts = _embedded_cjk_fonts(document)
                        if not pages.embedded_fonts:
                            raise invalid("OUTPUT_INVALID")
                    pages.collisions = rule_collision_pages(document)
        except ServiceError:
            raise
        except Exception:
            raise invalid("OUTPUT_INVALID") from None
        return pages


def read_outputs(
    source: SourcePages,
    outputs: list[str],
    paths: dict[str, Path],
    output_dir: Path,
    max_output_bytes: int,
    parse_only: bool,
) -> dict[str, OutputPages]:
    if not outputs or set(paths) != set(outputs):
        raise invalid("OUTPUT_MISSING")
    rendered = {}
    total = 0
    for kind in outputs:
        path = paths[kind]
        if not within(output_dir, path) or not path.is_file() or path.stat().st_size < 8:
            raise invalid("OUTPUT_INVALID")
        total += path.stat().st_size
        if total > max_output_bytes:
            raise invalid("OUTPUT_TOO_LARGE")
        rendered[kind] = OutputPages.read(path, source, kind, parse_only)
    return rendered
