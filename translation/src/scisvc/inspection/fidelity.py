"""Verify that identifiers and translated Han text survive final rendering."""

import re
import unicodedata
from collections import Counter

from scisvc.classification.surface import (
    DocumentVocabulary,
)
from scisvc.errors import ServiceError
from scisvc.inspection.rows import (
    _restore_babeldoc_placeholders,
    _restored_validation_source,
    _translation_source_key,
)
from scisvc.paragraph_validation import validate_paragraph
from scisvc.text_normalization import comparison_surface

# High-confidence identifier shapes only: arXiv numbers (new style
# is the long dotted number, old style needs its label), DOIs, and
# URLs. Ordinary numbers, decimals, years, section numbers and
# digit-bearing names are deliberately excluded -- figure tick
# labels, headers and reflowed tables make their absence in the
# output text layer weak evidence, and a safety net that cries wolf
# on every page protects nothing. These shapes, by contrast, are
# protected or retained verbatim by construction, so a missing or
# deformed one in the final PDF is upstream damage made visible
# (Adam gen-1925: layout glyph assignment dropped the dot from
# arXiv:1207.0580 inside a retained reference entry, and no check
# compared the identifier against the source).
_IDENTIFIER_FIDELITY_PATTERN = re.compile(
    r"https?://[^\s<>\[\](){}，。；：、）】》」』]+"
    r"|(?:doi:\s*)?10\.\d{4,9}/[^\s<>\[\](){}，。；：、）】》」』]+"
    r"|arxiv:\s*[a-z][a-z-]*(?:\.[a-z]{2})?/\d{7}"
    r"|(?<![\d.])\d{4,}\.\d{4,}(?!\d)",
    re.IGNORECASE,
)


_IDENTIFIER_TRAILING_PUNCTUATION = ".,;:!?)]}>'\"-"


def _identifier_tokens(text: str) -> Counter:
    tokens: Counter = Counter()
    for match in _IDENTIFIER_FIDELITY_PATTERN.finditer(unicodedata.normalize("NFKC", text)):
        token = match.group().rstrip(_IDENTIFIER_TRAILING_PUNCTUATION)
        # A DOI or URL truncated by extraction at a line break still
        # prefixes the intact identifier, so the trimmed token is
        # what the output must contain; a token with no alphanumeric
        # suffix after trimming was punctuation, not an identifier.
        if not re.search(r"[A-Za-z0-9]", token.split(":", 1)[-1]):
            continue
        tokens[_squash_identifier_text(token)] += 1
    return tokens


def _squash_identifier_text(text: str) -> str:
    # Extraction whitespace is layout, not content: an identifier
    # wrapped across lines ("1308\n.0850") is present, while one
    # whose dot became a space ("1206 1106") or vanished
    # ("12070580") is not, and squashing keeps exactly that
    # distinction. Case folds because DOI and arXiv labels are
    # case-insensitive in practice and extraction case is not
    # fidelity evidence worth flagging.
    normalized = unicodedata.normalize("NFKC", comparison_surface(text)).casefold()
    return re.sub(r"[\s\u00ad]+", "", normalized).replace("\u2212", "-")


def identifier_fidelity_records(
    source_pages: list[str],
    output_pages_by_kind: dict[str, list[str]],
) -> list[dict]:
    """Pages whose output lost or deformed a source identifier.

    Detection only, reported for review: the damage happens upstream
    (layout glyph assignment, retention reflow), and flagging it
    must not become a substitute for fixing that, nor a hard failure
    that withholds an otherwise complete translation. Records carry
    counts and pages, never identifier text. The bilingual kind is
    judged on its translation region alone -- the preserved original
    region would mask exactly the damage this check exists to show.
    """
    records = []
    for kind, output_pages in output_pages_by_kind.items():
        for index, (source_text, output_text) in enumerate(
            zip(source_pages, output_pages, strict=False)
        ):
            expected = _identifier_tokens(source_text)
            if not expected:
                continue
            squashed = _squash_identifier_text(output_text)
            # A hyphen at a source line break may be typesetting, not
            # part of a DOI/URL, so those two shapes also match with
            # hyphens removed on both sides; dotted numbers get no
            # such allowance -- their punctuation is the identifier.
            squashed_unhyphenated = squashed.replace("-", "")
            missing = 0
            for token, count in expected.items():
                present = squashed.count(token)
                if present < count and ("/" in token or "://" in token):
                    present = max(
                        present,
                        squashed_unhyphenated.count(token.replace("-", "")),
                    )
                missing += max(0, count - present)
            if missing:
                records.append(
                    {
                        "pdf_output": kind,
                        "output_page": index + 1,
                        "source_identifier_count": sum(expected.values()),
                        "missing_identifier_count": missing,
                    }
                )
    return records


def han_sequence(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text)
    return "".join(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", normalized))


def _duplicate_page_translation(
    source: str,
    page_group: tuple[int, list[dict]],
    final_translation_pages: dict[str, list[str]],
    layout_label: str,
    document_vocabulary: DocumentVocabulary | None = None,
) -> str | None:
    source_key = _translation_source_key(source)
    if not source_key or not final_translation_pages:
        return None

    page_number, paragraphs = page_group
    for start in range(len(paragraphs)):
        source_parts = []
        output_parts = []
        for candidate in paragraphs[start : start + 16]:
            candidate_source = candidate.get("pdf_unicode")
            candidate_output = candidate.get("output")
            if (
                not isinstance(candidate_source, str)
                or not isinstance(candidate_output, str)
                or not candidate_output.strip()
            ):
                break
            try:
                restored_output = _restore_babeldoc_placeholders(
                    candidate_output, candidate.get("placeholders")
                )
            except ServiceError:
                break
            source_parts.append(candidate_source)
            output_parts.append(restored_output)
            combined_source_key = _translation_source_key(" ".join(source_parts))
            if combined_source_key == source_key:
                combined_output = "".join(output_parts)
                try:
                    validate_paragraph(
                        _restored_validation_source(source, document_vocabulary),
                        combined_output,
                        layout_label=layout_label,
                        required=True,
                    )
                except ServiceError:
                    break
                translated_han = han_sequence(combined_output)
                if translated_han and all(
                    page_number <= len(pages)
                    and translated_han in han_sequence(pages[page_number - 1])
                    for pages in final_translation_pages.values()
                ):
                    return combined_output
                break
            if len(combined_source_key) > len(source_key) or not source_key.startswith(
                combined_source_key
            ):
                break
    return None


def _compact(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split())


def _fenced_terms(text: str) -> Counter[str]:
    """Collect compact groups in a text layer, including repeated occurrences."""
    stack = []
    terms: Counter[str] = Counter()
    pairs = {"(": ")", "[": "]", "{": "}"}
    for pos, ch in enumerate(text):
        if ch in pairs:
            stack.append(pos)
        elif ch in ")]}" and stack:
            start = stack.pop()
            if pairs[text[start]] != ch:
                stack.clear()
                continue
            # Only short, inline groups have comparable text order. Ignore
            # displays and long prose; never try to flatten an entire page.
            if 2 < pos - start <= 96:
                terms[text[start : pos + 1]] += 1
    return terms


def script_delimiters(expected: Counter[str], observed: Counter[str]) -> bool:
    """Cancel matching runs first. A different index alone is not a dropped comma."""
    missing = {name.replace(",", "") for name in expected - observed if "," in name}
    return any(name.rstrip(",") in missing for name in observed - expected)


def math_delimiter_pages(source: list[str], outputs: dict[str, list[str]]) -> list[int]:
    """Require positive evidence of the same operands with different separators.

    A missing match alone says nothing about an equation: superscripts can
    change extraction order. Compare each translation layer independently,
    after cancelling exact matches, so repeats and the facing original cannot
    hide a changed tuple. Numerical thousands and prose lists are ambiguous.
    """
    separators = str.maketrans("", "", ",;、")
    pages = []
    for page, text in enumerate(source):
        original = _fenced_terms(source_text := _compact(text))
        expected = {
            term: count
            for term, count in original.items()
            if ("," in term or ";" in term)
            and (
                any(ch.isalpha() for ch in term)
                or bool(re.fullmatch(r"\[[+−.\d-]+(?:[,;][+−.\d-]+)+\]", term))
            )
            and not re.search(r"[A-Za-z]{3}|[\u3400-\u9fff]", re.sub(r"[a-zA-Z]+(?=\()", "", term))
            and not re.search(r"\d,\d{3}\b", term)
        }
        if not expected:
            continue
        for translated in outputs.values():
            actual = _fenced_terms(rendered := _compact(translated[page]))
            lost = [term for term, n in expected.items() if actual[term] < n]
            if not lost:
                continue
            missing = {term.translate(separators) for term in lost}
            # A dropped outer fence leaves no pair to enumerate. Look for
            # the exact nested expression ending one delimiter early.
            truncated = any(
                term[-2] in ")]}"
                and rendered.count(term[:-1]) - rendered.count(term)
                > source_text.count(term[:-1]) - source_text.count(term)
                for term in lost
            )
            if truncated or any(
                term.translate(separators) in missing for term in actual - original
            ):
                pages.append(page + 1)
                break
    return pages
