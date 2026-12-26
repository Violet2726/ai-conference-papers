"""Parse engine rows, layout labels and title context."""

import json
import re
import unicodedata

from scisvc.classification.people import is_author_line, is_contact_block
from scisvc.classification.surface import plain_text
from scisvc.protection import protect
from scisvc.vocabulary import COMMON_HEADINGS, FUNCTION_WORDS

# --- Engine row protocol -------------------------------------------------
# Rows arrive from BabelDOC as JSON inside its prompt; the adapter and
# the output inspection must read the same rows the same way, so the
# parsing and the row-level judgments live with classification rather
# than in the engine adapter (inspection must not import the adapter).

_INPUT_ROWS_DELIMITER = "## Here is the input:"


_FORMULA_PLACEHOLDER = re.compile(r"\{\s*v\s*\d+\s*\}", re.IGNORECASE)


_ENGINE_LAYOUT_PLACEHOLDER = re.compile(
    r"\{\s*v\s*\d+\s*\}|<style\s+id\s*=\s*['\"]\s*\d+\s*['\"]\s*>|</style\s*>",
    re.IGNORECASE,
)


def normalize_text(value: str) -> str:
    """Canonical form for comparing row/term text across modules."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip().casefold()


def paragraph_input(prompt: str) -> tuple[str, list[dict], str] | None:
    """Read BabelDOC's trailing paragraph array by schema, not its prose instructions."""
    positions = []
    cursor = 0
    while (position := prompt.find(_INPUT_ROWS_DELIMITER, cursor)) >= 0:
        positions.append(position)
        cursor = position + len(_INPUT_ROWS_DELIMITER)
    for position in reversed(positions):
        suffix = prompt[position + len(_INPUT_ROWS_DELIMITER) :]
        candidate = suffix.lstrip()
        leading = len(suffix) - len(candidate)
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
                return prompt[:position], rows, suffix[:leading]
    return None


def layout_label(row: dict) -> str:
    value = row.get("layout_label")
    return value.strip().casefold() if isinstance(value, str) else ""


def terminal_formula_prose_source(source: str) -> str | None:
    """Return prose before BabelDOC's terminal formula block, if it has one."""
    markers = list(_FORMULA_PLACEHOLDER.finditer(source))
    if not markers:
        return None
    suffix = source[markers[-1].end() :]
    suffix = re.sub(r"<[^>]*>", " ", _FORMULA_PLACEHOLDER.sub(" ", suffix))
    if re.search(r"[A-Za-z]{2,}", suffix):
        return None
    prefix = source[: markers[0].start()]
    prefix = re.sub(r"<[^>]*>", " ", _FORMULA_PLACEHOLDER.sub(" ", prefix))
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
        if _ENGINE_LAYOUT_PLACEHOLDER.search(prefix) or _ENGINE_LAYOUT_PLACEHOLDER.search(
            continuation
        ):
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
