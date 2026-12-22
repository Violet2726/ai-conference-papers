"""Recover English annotations in pseudocode, reference blocks and formula layouts."""

import re

from scisvc.classification.annotations import _is_pseudocode_block
from scisvc.classification.bibliography import (
    is_bibliography_heading,
    is_section_heading_row,
)
from scisvc.classification.decision import classify_row
from scisvc.inspection.words import _english_words

_NUMBERED_PSEUDOCODE_STEP = re.compile(r"(?m)^\s*\d{1,2}\s*:")


_PSEUDOCODE_STRUCTURE = re.compile(
    r"\b(?:require|input|output|ensure|return)\s*:|"
    r"\b(?:for|while)\b[^\n]{0,80}\bdo\b|"
    r"\bend\s+(?:for|while|if)\b",
    re.IGNORECASE,
)


def _pseudocode_prose_lines(block: str) -> list[str]:
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    pseudocode_block = _is_pseudocode_block(block)
    numbered_algorithm = (
        len(_NUMBERED_PSEUDOCODE_STEP.findall(block)) >= 2
        and _PSEUDOCODE_STRUCTURE.search(block) is not None
    )
    if not pseudocode_block and not numbered_algorithm:
        return []
    prose_lines = [line for line in lines if classify_row(line, "fallback_line").should_translate]
    if prose_lines:
        return prose_lines
    return [block] if pseudocode_block else []


# A display formula's under/overbrace annotation ("higher weight when
# reward estimate is wrong" under a braced term, DPO p.5) is typeset
# inside the formula region: the layout engine never extracts it as a
# paragraph, so no translation row ever carries it and the rendered
# PDF necessarily keeps the English. Extraction leaves the brace as
# its own glyph lines ("|", "{z", "}" from CMEX; a single U+23DF /
# U+FE38-style glyph from other engines) beside the math line and the
# short annotation line. That structure -- brace glyph lines, math,
# and only a short non-sentence prose line -- is the retention
# evidence; a real paragraph merged with a formula carries sentence
# punctuation and long lines and does not match.
_BRACE_GLYPH_LINE = re.compile(r"^[|{}z⏟⏞︸︷\s]+$")


_BRACE_GLYPH = re.compile(r"[⏟⏞︸︷]|\{z")


def _formula_annotation_lines(block: str) -> list[str]:
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    if not 3 <= len(lines) <= 10:
        return []
    brace_lines = [line for line in lines if _BRACE_GLYPH_LINE.match(line)]
    if len(brace_lines) < 2 and not any(_BRACE_GLYPH.search(line) for line in brace_lines):
        return []
    if not any(_BRACE_GLYPH.search(line) for line in lines):
        return []
    prose_lines = []
    has_math_line = False
    for line in lines:
        if _BRACE_GLYPH_LINE.match(line):
            continue
        if classify_row(line).should_translate:
            prose_lines.append(line)
        else:
            has_math_line = True
    if not prose_lines or not has_math_line and len(brace_lines) < 3:
        return []
    # The annotation is a short label, never a sentence: a prose line
    # with sentence punctuation or paragraph length means this block
    # is body text that happens to contain a brace, and it must stay
    # under the unchanged-English gate.
    if any(len(line) > 100 or re.search(r"[.!?;]", line) for line in prose_lines):
        return []
    if sum(len(_english_words(line, retained=True)) for line in prose_lines) > 16:
        return []
    return prose_lines


def _retained_annotation_lines(block: str) -> list[str]:
    """Natural-language lines retained by policy inside a block.

    Pseudocode steps and formula brace annotations stay in the source
    language because the engine cannot reflow them; both are reported
    for human review instead of failing the translation.
    """
    return _pseudocode_prose_lines(block) or _formula_annotation_lines(block)


def _has_retained_english_annotation(source_blocks: list[str], output_blocks: list[str]) -> bool:
    """Detect exact English annotation prose still present in the output."""
    candidates = []
    for block in source_blocks:
        for line in _retained_annotation_lines(block):
            words = _english_words(line, retained=True)
            # Formula identifiers are filtered above; a three-word phrase
            # can still be a complete natural-language step.
            if len(words) >= 3:
                candidates.append(words)
    if not candidates:
        return False

    output_words = [
        word
        for block in output_blocks
        for line in _retained_annotation_lines(block)
        for word in _english_words(line, retained=True)
    ]
    for candidate in candidates:
        width = len(candidate)
        if any(
            output_words[index : index + width] == candidate
            for index in range(len(output_words) - width + 1)
        ):
            return True
    return False


def _split_reference_blocks(
    blocks: list[tuple], page: int, spans: list[tuple[int, int | None]]
) -> set[int]:
    """Mark source blocks inside the bibliography for final-PDF checking."""
    starts_or_closes_here = any(start == page or end == page for start, end in spans)
    closes_here = any(end == page for _start, end in spans)
    continuous = any(start < page and (end is None or page < end) for start, end in spans)
    if continuous and not starts_or_closes_here:
        # A page strictly inside a full-document span has no section boundary;
        # its English reference entries are retained by policy.
        return set(range(len(blocks)))
    if not starts_or_closes_here:
        return set()

    result = set()
    inside = any(start < page and end == page for start, end in spans)
    for i, block in enumerate(blocks):
        lines = block[4].splitlines()
        if any(is_bibliography_heading(line) for line in lines):
            inside = True
            continue
        if closes_here and inside and any(is_section_heading_row(line) for line in lines):
            inside = False
            continue
        if inside:
            result.add(i)
    return result
