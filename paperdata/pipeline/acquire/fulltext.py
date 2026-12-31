"""Verify abstract corrections and missing metadata against the proceedings PDF."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path

from .text import clean, title_key

_START = re.compile(r"(?mi)^\s*abstract[ \t]*\n")
_END = re.compile(r"(?mi)^\s*(?:1[. ]+)?\s*introduction\s*$")
_BREAK = re.compile(r"(\w+)-\n(\w+)")
_HYPHEN_PREFIX = frozenset("one two three four five few zero cross multi self non pre post".split())


def read_abstract(first_page: str, title: str) -> str:
    """Accept a single intact abstract delimited by the published title and first section."""
    text = unicodedata.normalize("NFKC", first_page.replace("\r", ""))
    starts = list(_START.finditer(text))
    ends = list(_END.finditer(text))
    if len(starts) != 1 or len(ends) != 1 or starts[0].end() >= ends[0].start():
        raise ValueError("Unclear abstract boundaries")
    prefix = text[: starts[0].start()]
    if not title_key(title) or title_key(title) not in title_key(prefix):
        raise ValueError("Title does not match the volume")
    content = text[starts[0].end() : ends[0].start()].strip()

    # Proceedings sometimes group material links between the abstract and
    # the first section. A separate resource line is not part of the summary.
    content = re.split(
        r"(?mi)^(?:Code|Datasets?|Extended version) +[—–-] +https?://", content, maxsplit=1
    )[0].rstrip()

    def rejoin(m: re.Match[str]) -> str:
        left, right = m.groups()
        compound = left + "-" + right
        if left.casefold() in _HYPHEN_PREFIX or compound in text:
            return compound
        return left + right

    joined = _BREAK.sub(rejoin, content)
    abstract = clean(re.sub(r"(https?:)\s+//", r"\1//", joined))
    if not 240 <= len(abstract) <= 5000 or not abstract.endswith((".", "!", "?")):
        raise ValueError("Abstract needs publisher review")
    return abstract


def from_pdf(file: Path, record: dict, source: dict) -> str:
    """Files and normalized results must both match the reviewed source inventory."""
    from pypdf import PdfReader

    if (
        source["url"] != record["pdf_url"]
        or not source["url"].startswith(
            (
                "https://aclanthology.org/",
                "https://proceedings.iclr.cc/paper_files/paper/",
                "https://ojs.aaai.org/index.php/AAAI/article/download/",
            )
        )
        or hashlib.sha256(file.read_bytes()).hexdigest() != source["sha256"]
    ):
        raise ValueError("Published PDF does not match its registration")
    first_page = PdfReader(file).pages[0].extract_text()
    printed = read_abstract(first_page, record["title"])
    # Keep a complete volume abstract. Extracted PDF text can itself lose
    # hyphens at line breaks, particularly within model names.
    edits = source.get("corrections")
    if bool(record["abstract"]) != bool(edits):
        raise ValueError("Conflicting volume and article registration")
    result = record["abstract"] or printed
    for old, new in edits or ():
        if not old or result.count(old) != 1 or not new or new not in printed:
            raise ValueError("Unconfirmed abstract correction")
        result = result.replace(old, new)
    if hashlib.sha256(result.encode()).hexdigest() != source["abstract_sha256"]:
        raise ValueError("PDF extraction differs from the reviewed abstract")
    return result
