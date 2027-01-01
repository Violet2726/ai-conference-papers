"""Parse engine rows, layout labels and title context."""

import json
import re
import unicodedata

from scisvc.classification.people import is_author_line, is_contact_block
from scisvc.classification.surface import plain_text
from scisvc.protection import protect
from scisvc.text_shape import ENGINE_PLACEHOLDER_PATTERN, LAYOUT_TOKEN_PATTERN, RICH_TAG_PATTERN
from scisvc.vocabulary import COMMON_HEADINGS, FUNCTION_WORDS

# --- Engine row protocol -------------------------------------------------
# Rows arrive from BabelDOC as JSON inside its prompt; the adapter and
# the output inspection must read the same rows the same way, so the
# parsing and the row-level judgments live with classification rather
# than in the engine adapter (inspection must not import the adapter).

INPUT_ROWS_DELIMITER = "## Here is the input:"


def normalize_text(value: str) -> str:
    """Canonical form for comparing row/term text across modules."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip().casefold()


def paragraph_input(prompt: str) -> tuple[str, list[dict]] | None:
    """Read BabelDOC's trailing paragraph array by schema, not its prose instructions."""
    positions = []
    cursor = 0
    while (position := prompt.find(INPUT_ROWS_DELIMITER, cursor)) >= 0:
        positions.append(position)
        cursor = position + len(INPUT_ROWS_DELIMITER)
    for position in reversed(positions):
        suffix = prompt[position + len(INPUT_ROWS_DELIMITER) :]
        candidate = suffix.lstrip()
        try:
            rows, consumed = json.JSONDecoder().raw_decode(candidate)
        except json.JSONDecodeError:
            continue
        if candidate[consumed:].strip() or not isinstance(rows, list) or not rows:
            continue
        ids = []
        for row in rows:
            if (
                not isinstance(row, dict)
                or type(row.get("id")) is not int
                or row["id"] < 0
                or not isinstance(row.get("input"), str)
            ):
                break
            ids.append(row["id"])
        else:
            if len(ids) == len(set(ids)):
                return prompt[:position], rows
    return None


def layout_label(row: dict) -> str:
    value = row.get("layout_label")
    return value.strip().casefold() if isinstance(value, str) else ""


def terminal_formula_prose_source(source: str) -> str | None:
    """Return prose before BabelDOC's terminal formula block, if it has one."""
    markers = list(ENGINE_PLACEHOLDER_PATTERN.finditer(source))
    if not markers:
        return None
    suffix = source[markers[-1].end() :]
    suffix = RICH_TAG_PATTERN.sub(" ", suffix)
    if re.search(r"[A-Za-z]{2,}", suffix):
        return None
    prefix = source[: markers[0].start()]
    prefix = RICH_TAG_PATTERN.sub(" ", prefix)
    return prefix if re.search(r"[A-Za-z]{2,}", prefix) else None


def preserve_document_label(text: str, label: str, labels: set[str]) -> bool:
    plain = plain_text(text)
    normalized = normalize_text(plain)
    if label == "title":
        author_name = re.sub(r"[0-9¹²³⁴⁵⁶⁷⁸⁹∗*†‡§¶]+$", "", normalized).strip()
        return author_name in labels and is_author_line(text, allow_single=True)
    if label == "plain text" and "@" in plain and is_contact_block(plain, labels):
        return True
    return normalized in labels


def title_fragment_context(rows: list[dict]) -> tuple[list[dict], set[int]]:
    """Join a broken title word or an unfinished title across visual rows.

    Separate headings stay in the normal batch. A word split across a
    fallback row and a heading rejoins without a space. Consecutive title
    lines can also split at a grammatical dependency. Translating each
    alone can silently lose the predicate when Chinese changes word order.
    """
    contexts = []
    required_ids: set[int] = set()
    for prefix_row, title_row in zip(rows, rows[1:], strict=False):
        if layout_label(title_row) != "title" or prefix_row["id"] in required_ids:
            continue
        prefix = prefix_row["input"]
        continuation = title_row["input"]
        if LAYOUT_TOKEN_PATTERN.search(prefix) or LAYOUT_TOKEN_PATTERN.search(continuation):
            continue
        label = layout_label(prefix_row)
        if label == "fallback_line":
            if not re.search(r"[A-Za-z]{2,}$", prefix) or not re.match(r"[a-z]", continuation):
                continue
            separator = ""
        elif label == "title":
            words = prefix.split()
            if (
                len(words) < 3
                or words[-1].casefold() not in FUNCTION_WORDS
                or not re.match(r"[A-Za-z]", continuation)
                or normalize_text(continuation).rstrip(":") in COMMON_HEADINGS
            ):
                continue
            separator = " "
        else:
            continue
        title = separator.join((prefix, continuation))
        _, markers = protect(title)
        if markers:
            continue
        contexts.append(
            {
                "ids_in_reading_order": [prefix_row["id"], title_row["id"]],
                "source_title": title,
                "separator": separator,
            }
        )
        required_ids.update((prefix_row["id"], title_row["id"]))
    return contexts, required_ids


_STRUCTURAL_LABELS = {
    "theorem": "定理",
    "lemma": "引理",
    "proposition": "命题",
    "corollary": "推论",
    "definition": "定义",
    "proof": "证明",
    "remark": "注记",
    "example": "例",
    "exercise": "习题",
    "appendix": "附录",
    "algorithm": "算法",
    "figure": "图",
    "table": "表",
}

_LABELS = {
    "abstract": "摘要",
    "keywords": "关键词",
    "references": "参考文献",
    "bibliography": "参考文献",
    "contents": "目录",
    "where": "其中",
    "acknowledgements": "致谢",
    "acknowledgments": "致谢",
}
_STEPS = {
    "end while": "结束循环",
    "end for": "结束循环",
    "end if": "结束分支",
    "else": "否则",
    "end": "结束",
}
_QUANTIFIERS = {
    "for every": "对于每个",
    "for each": "对于每个",
    "for any": "对于任意",
    "for all": "对所有",
}

# Keep section numbers, punctuation, styles and formula slots in their
# printed positions. Only the matched words belong to the replacement.
_SECTION = rf"(?:(?:[A-Z](?:\.\d+)*|\d+(?:\.\d+)*|{ENGINE_PLACEHOLDER_PATTERN.pattern})\.?\s+)?"
_HEADING = re.compile(
    _SECTION + r"(" + "|".join(_STRUCTURAL_LABELS) + r")"
    rf"(?:\s+(?:[A-Z]|\d+(?:\.\d+)*[a-z]?|{ENGINE_PLACEHOLDER_PATTERN.pattern}))?\.?",
    re.I | re.ASCII,
)
_PROOF = re.compile(
    _SECTION + r"(proof\s+of\s+(theorem|lemma|proposition|corollary)\s+(\d+(?:\.\d+)*[a-z]?))\.?",
    re.I | re.ASCII,
)


def fixed_label(text: str, layout_label: str = "") -> str | None:
    """One exact structural rendering for the translator and its independent check."""
    visible = RICH_TAG_PATTERN.sub(lambda m: " " * len(m[0]), text)
    start = len(visible) - len(visible.lstrip())
    plain = visible.strip()
    if heading := _HEADING.fullmatch(plain):
        return (
            text[: start + heading.start(1)]
            + _STRUCTURAL_LABELS[heading[1].casefold()]
            + text[start + heading.end(1) :]
        )
    # Only an isolated formula followed by a complete quantifier is
    # deterministic. Keep a second slot or any surrounding prose intact
    # for translation, including when Chinese moves the quantifier.
    if (slot := ENGINE_PLACEHOLDER_PATTERN.match(plain)) and (
        target := _QUANTIFIERS.get(normalize_text(plain[slot.end() :]))
    ):
        end = start + len(plain)
        start = end - len(plain[slot.end() :].lstrip())
        if text[start - 1] == "}":
            target = " " + target
    elif proof := _PROOF.fullmatch(plain):
        target = f"{_STRUCTURAL_LABELS[proof[2].casefold()]} {proof[3]} 的证明"
        end = start + proof.end(1)
        start += proof.start(1)
    else:
        name = normalize_text(plain)
        target = _LABELS.get(name)
        if layout_label == "list_item" and not LAYOUT_TOKEN_PATTERN.search(text):
            target = _STEPS.get(name, target)
        end = start + len(plain)
    if not target or text[start:end] != visible[start:end]:
        return None
    return text[:start] + target + text[end:]
