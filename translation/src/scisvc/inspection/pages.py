"""Inspect the actual text layer, region coverage, fonts and geometry of rendered pages."""

from __future__ import annotations

import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from itertools import groupby
from pathlib import Path

import pymupdf

from scisvc.errors import SAFE_ERRORS, ServiceError
from scisvc.inspection.fidelity import han_sequence
from scisvc.inspection.rendered import (
    _embedded_cjk_fonts,
    _page_text_searchable,
    rule_collision_pages,
)
from scisvc.inspection.words import _token_coverage
from scisvc.translation.accents import wide_accents
from scisvc.translation.formula_boxes import accent_groups, glyph_lines, script_groups
from scisvc.translation.graphics import Label, labels, unpainted

type TextBlock = tuple[str, float, float, float, float]


def _pdf_text_block_with_geometry(block) -> TextBlock:
    return (str(block[4]), float(block[0]), float(block[1]), float(block[2]), float(block[3]))


def _unrotated_page_width(page) -> float:
    """Text blocks use the unrotated crop-box frame, even when the page has a rotation."""
    return float(page.cropbox.width)


def hidden_blocks(blocks):
    """Exact text of wholly unpainted blocks, independent of inferred word spaces."""
    for block in blocks:
        spans = [s for line in block.get("lines", ()) for s in line["spans"] if s["text"].strip()]
        if spans and all(map(unpainted, spans)):
            yield block["number"], "".join("".join(s["text"] for s in spans).split())


def within(parent: Path, child: Path) -> bool:
    return child.resolve().is_relative_to(parent.resolve())


def invalid(code: str, **details) -> ServiceError:
    message, status = SAFE_ERRORS[code]
    return ServiceError(code, message, status, details=details)


def _numeric_comma(chars, i):
    """An upright equation result can have a math comma and a thin TeX gap.

    Retain the printed glyph without guessing whether it separates
    thousands or decimals. A list of prose numbers does not qualify.
    """
    from babeldoc.format.pdf.document_il.utils.formular_helper import is_formulas_font

    comma, face = chars[i]
    if i < 2 or i + 2 >= len(chars) or not is_formulas_font(face["font"], None):
        return False
    gap = chars[i + 1][0]
    if gap["c"] != " " or not gap.get("synthetic"):
        return False
    a, left = chars[i - 1]
    b, right = chars[i + 2]
    em = face["size"]
    x, y = comma["origin"]
    if not (
        a["c"].isdecimal()
        and b["c"].isdecimal()
        and left["font"] == right["font"] != face["font"]
        and abs(left["size"] - right["size"]) < 0.02
        and abs(left["size"] - em) < em * 0.04
        and abs(a["origin"][1] - y) < 0.02
        and abs(b["origin"][1] - y) < 0.02
        and 0 < x - a["origin"][0] < em
        and 0 < b["origin"][0] - x < em
        and 0 < gap["bbox"][2] - gap["bbox"][0] < em * 0.3
    ):
        return False
    start = i - 1
    while start and chars[start - 1][0]["c"].isdecimal():
        start -= 1
    if start and chars[start - 1][0]["c"] == " ":
        start -= 1
    if not start:
        return False
    op = chars[start - 1][0]
    return (
        op["c"] in "=≈≤≥"
        and abs(op["origin"][1] - y) < 0.02
        and 0 < chars[start][0]["origin"][0] - op["origin"][0] < 1.6 * em
    )


def _notation_comma(chars, i):
    """A script face can also delimit tight mathematical or affiliation indices.

    These do not qualify a font by themselves. A single prose comma still
    disqualifies the entire face regardless of page or occurrence order.
    """
    from babeldoc.format.pdf.document_il.utils.formular_helper import is_formulas_font

    ch, face = chars[i]
    if not 0 < i < len(chars) - 1 or not is_formulas_font(face["font"], None):
        return False
    x, y = ch["origin"]
    em = face["size"]
    for side in (-1, 1):
        other, font = chars[i + side]
        # In a tuple of indexed variables the left neighbour can
        # itself be a subscript. Require its base at the comma's
        # baseline, with both glyphs in a mathematical face.
        if (
            side == -1
            and i >= 2
            and other["c"].isalnum()
            and is_formulas_font(font["font"], None)
            and 0.45 * em < font["size"] < 0.9 * em
            and 0 < x - other["origin"][0] < em
            and 0.07 * em < other["origin"][1] - y < 0.55 * em
        ):
            base, style = chars[i - 2]
            if (
                base["c"].isalpha()
                and is_formulas_font(style["font"], None)
                and abs(style["size"] - em) < 0.02
                and abs(base["origin"][1] - y) < 0.02
                and 0 < other["origin"][0] - base["origin"][0] < 1.2 * em
            ):
                continue
        if not (
            other["c"].isalnum()
            and abs(font["size"] - em) < 0.02
            and abs(other["origin"][1] - y) < 0.02
            and 0 < (other["origin"][0] - x) * side < em
        ):
            return False
    return True


def _prose_blocks(blocks, chars, paired, left):
    """Mask exact attached glyphs only in the prose scan, not in the PDF text or math checks.

    The extractor joins adjacent indexed products and can print a variable
    like an English word. Equal lengths alone do not establish ownership:
    verify the actual letters and the containing block for every occurrence.
    """
    glyphs = [
        (i, c) for i, (c, _) in enumerate(chars) if c["origin"][0] >= left and not c["c"].isspace()
    ]
    if len(glyphs) != sum(len("".join(text.split())) for text, *_ in blocks):
        return blocks
    out = []
    pos = 0
    for text, *box in blocks:
        letters = list(text)
        offsets = [j for j, c in enumerate(text) if not c.isspace()]
        rect = pymupdf.Rect(box)
        for j in range(len(offsets)):
            if name := paired.get(glyphs[pos + j][0]):
                indices = offsets[j : j + len(name)]
                segment = glyphs[pos + j : pos + j + len(name)]
                if (
                    "".join(text[k] for k in indices) == name
                    and "".join(g["c"] for _, g in segment) == name
                    and all(rect.contains(pymupdf.Point(g["origin"])) for _, g in segment)
                ):
                    for k in indices:
                        letters[k] = " "
        pos += len(offsets)
        out.append(("".join(letters), *box))
    return out


@dataclass(slots=True)
class PageText:
    texts: list[str] = field(default_factory=list)
    blocks: list[list[str]] = field(default_factory=list)
    geometry: list[list[TextBlock]] = field(default_factory=list)
    widths: list[float] = field(default_factory=list)

    script_names: dict[int, Counter[str]] = field(default_factory=dict)
    math_symbols: dict[int, Counter[str]] = field(default_factory=dict)

    def read_marks(
        self,
        page,
        left: float = 0.0,
        *,
        comma_faces: dict[str, bool] | None = None,
        symbol_faces: dict[str, set[str]] | None = None,
        original_scripts: Counter[str] | None = None,
    ) -> Counter[tuple[str, str]]:
        """Index attached marks and spelled-out subscripts from the same printed lines."""
        marks = wide_accents(page, left)
        names = Counter()
        chars = []
        for line in glyph_lines(page):
            marks.update(pair for pair, _ in accent_groups(line, left))
            chars.extend(line)
        # Compare painted math, counting every repetition. Greek prose,
        # punctuation and ASCII operators also used as hyphens in body text
        # are not reliable witnesses. The target font may have changed.
        from babeldoc.format.pdf.document_il.utils.formular_helper import is_formulas_font

        symbols = Counter()
        for glyph, style in chars:
            c = glyph["c"]
            if len(c) != 1 or c.isascii() or glyph["origin"][0] < left:
                continue
            if not ((0x370 <= ord(c) <= 0x3FF and c.isalpha()) or unicodedata.category(c) == "Sm"):
                continue
            if symbol_faces is not None:
                face = style["font"]
                if not is_formulas_font(face, None):
                    continue
                symbol_faces.setdefault(face, set()).add(c)
            symbols[c] += 1
        if symbols:
            self.math_symbols[len(self.texts)] = symbols
        # A PDF can put a raised and a lowered index into separate extraction
        # lines. Use the same physical script groups as the layout pass.
        indices = []
        positions = {}
        for rect, name, start in script_groups(chars):
            if rect.x0 < left:
                continue
            if len(name) >= 2 and (name.replace(",", "").isalnum() or name[:2].isalpha()):
                names[name] += 1
                if (
                    original_scripts
                    and name in original_scripts
                    and any(c.isalpha() for c in name[1:])
                ):
                    positions[start] = name
            if "," in name and not name.endswith(","):
                indices.append(rect)
        if comma_faces is not None:
            for i, (glyph, style) in enumerate(chars):
                if glyph["c"] != ",":
                    continue
                face = style["font"]
                if any(r.contains(pymupdf.Rect(glyph["bbox"])) for r in indices) or _numeric_comma(
                    chars, i
                ):
                    comma_faces.setdefault(face, True)
                elif not _notation_comma(chars, i):
                    comma_faces[face] = False
        if names:
            self.script_names[len(self.texts)] = names
        if positions:
            paired = {i: v for i, v in positions.items() if names[v] == original_scripts[v]}
            self.geometry[-1] = _prose_blocks(self.geometry[-1], chars, paired, left)
        return marks

    def add(self, page, text: str, blocks: list) -> None:
        self.texts.append(text)
        self.widths.append(_unrotated_page_width(page))
        self.blocks.append([str(block[4]) for block in blocks])
        self.geometry.append([_pdf_text_block_with_geometry(block) for block in blocks])


@dataclass(slots=True)
class SourcePages(PageText):
    comma_faces: dict[str, bool] = field(default_factory=dict)
    symbol_faces: dict[str, set[str]] = field(default_factory=dict)
    overlays: dict[int, dict[int, str]] = field(default_factory=dict)
    references: list[set[int]] = field(default_factory=list)
    listings: dict[int, list[tuple[str, ...]]] = field(default_factory=dict)
    templates: set[int] = field(default_factory=set)
    strikes: dict[int, Counter] = field(default_factory=dict)
    parameters: dict[int, list[tuple[str, list[tuple[float, float, float]]]]] = field(
        default_factory=dict
    )
    fixed_blocks: dict[int, set[int]] = field(default_factory=dict)
    oblique: dict[int, Counter[Label]] = field(default_factory=dict)
    accents: dict[int, Counter[tuple[str, str]]] = field(default_factory=dict)


@dataclass(slots=True)
class OutputPages(PageText):
    retained_overlays: dict[int, set[int]] = field(default_factory=dict)
    original_coverage: list[float] = field(default_factory=list)
    width_ratios: list[float] = field(default_factory=list)
    embedded_fonts: list[str] = field(default_factory=list)
    searchable: int = 0
    unsearchable: list[int] = field(default_factory=list)
    collisions: list[int] = field(default_factory=list)
    unverified_accents: list[int] = field(default_factory=list)
    missing_symbols: list[int] = field(default_factory=list)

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
        # Retain line boundaries on both sides of a page break. Joined
        # headers would make a continued formula indistinguishable from prose.
        translated = (w for w in words if (w[0] + w[2]) / 2 >= midpoint)
        text = "\n".join(
            " ".join(w[4] for w in line) for _, line in groupby(translated, key=lambda w: w[5:7])
        )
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
                    clip = None
                    if kind == "bilingual":
                        width = _unrotated_page_width(page)
                        clip = pymupdf.Rect(width / 2, 0, width, page.cropbox.height)
                        pages._bilingual(source, page, index)
                    else:
                        pages.add(page, page.get_text("text"), page.get_text("blocks"))
                    # The source half cannot compensate for missing marks or
                    # symbols in the translation.
                    number = index + 1
                    if not parse_only and (
                        number in source.accents
                        or number in source.script_names
                        or number in source.math_symbols
                    ):
                        rendered = pages.read_marks(
                            page,
                            clip.x0 if clip is not None else 0.0,
                            original_scripts=source.script_names.get(number),
                        )
                        if (expected := source.accents.get(number)) and expected - rendered:
                            pages.unverified_accents.append(number)
                        expected_symbols = source.math_symbols.get(number)
                        if expected_symbols and expected_symbols - pages.math_symbols.get(
                            number, Counter()
                        ):
                            pages.missing_symbols.append(number)
                    if not parse_only and (number in source.oblique or number in source.overlays):
                        blocks = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT, clip=clip)[
                            "blocks"
                        ]
                        if overlays := source.overlays.get(number):
                            # Match only nonprinting blocks in this half, spending each once.
                            actual = Counter(t for _, t in hidden_blocks(blocks))
                            for position, key in overlays.items():
                                if actual[key]:
                                    pages.retained_overlays.setdefault(number, set()).add(position)
                                    actual[key] -= 1
                        if (angles := source.oblique.get(number)) and angles - labels(
                            blocks, clip.x0 if clip else 0
                        ):
                            pages.unsearchable.append(index + 1)
                    # A bilingual source may itself contain Han characters. Test the
                    # translated region, not a match in the original half alone.
                    translated = pages.texts[index]
                    if not parse_only and han_sequence(translated):
                        if _page_text_searchable(page, translated, clip=clip):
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
                    pages.collisions = rule_collision_pages(
                        document, bilingual=kind == "bilingual", strikes=source.strikes
                    )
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
