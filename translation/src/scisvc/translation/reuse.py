"""Reuse validated rows and title fragments within one paper only."""

import hashlib
import json
import re
import threading
from collections.abc import Callable
from dataclasses import replace

from scisvc.classification.rows import layout_label, terminal_formula_prose_source
from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph
from scisvc.text_shape import LIST_GLYPHS, NUMERIC_CITATION
from scisvc.translation.roles import formula_values

_LIMIT = 20_000
_REPAIR_WINDOW = 128


def repair_key(*inputs) -> bytes:
    """Bind a local repair to all its evidence without storing the prompt."""
    return hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode()).digest()


def _title_key(text: str) -> str:
    value = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text)
    return re.sub(r"\s+", " ", value).strip()


type RowKey = tuple[str, tuple[tuple[str, str], ...]]
type GroupKey = tuple[tuple[RowKey, str], ...]


def row_key(source: str, formulas: dict[str, str] | None) -> RowKey:
    # The engine restarts slot numbering for each row. Identical text
    # containing {v1} can represent different formulas even on one page.
    # The numeric IDs of citations are restored per-row, including
    # their own punctuation. The wording around them is reusable.
    if not formulas:
        return source, ()
    return source, tuple(
        sorted(
            (slot, glyphs)
            for slot, glyphs in formulas.items()
            if not NUMERIC_CITATION.fullmatch(glyphs.rstrip(" .,;:"))
        )
    )


def _continuation_key(rows: list[dict]) -> GroupKey:
    return tuple((row_key(row["input"], formula_values(row)), layout_label(row)) for row in rows)


class DocumentTranslations:
    """A repeated row can carry a new label. Validate the cached value under that label."""

    def __init__(self, restore_spaces: Callable[[str, dict[str, str] | None], str]):
        self._restore_spaces = restore_spaces
        self._lock = threading.Lock()
        self._rows: dict[RowKey, tuple[str, str]] = {}
        self._titles: dict[str, str] = {}
        self._groups: dict[GroupKey, tuple[str, ...]] = {}
        # Valid fragments of an incomplete row are not glossary evidence.
        # Keep only a short window for this document's fallback callbacks.
        self._pieces: dict[bytes, str] = {}
        self._rejected_edits: dict[bytes, ServiceError] = {}

    def rejected_edit(self, key: bytes) -> ServiceError | None:
        with self._lock:
            if error := self._rejected_edits.get(key):
                return replace(
                    error, details=None if error.details is None else error.details.copy()
                )
        return None

    def reject_edit(self, key: bytes, error: ServiceError) -> None:
        # Only a local structural verdict. Never retain a response,
        # traceback, provider error or a decision from a different job.
        with self._lock:
            if key not in self._rejected_edits and len(self._rejected_edits) >= _REPAIR_WINDOW:
                self._rejected_edits.pop(next(iter(self._rejected_edits)))
            self._rejected_edits[key] = replace(
                error, details=None if error.details is None else error.details.copy()
            )

    def piece(self, key: bytes) -> str | None:
        with self._lock:
            return self._pieces.get(key)

    def remember_piece(self, key: bytes, translated: str) -> None:
        with self._lock:
            if key not in self._pieces and len(self._pieces) >= _REPAIR_WINDOW:
                self._pieces.pop(next(iter(self._pieces)))
            self._pieces[key] = translated

    def continuation(self, rows: list[dict]) -> dict[int, str] | None:
        """Chinese word order can put a neighbouring value in a different layout slice."""
        with self._lock:
            parts = self._groups.get(_continuation_key(rows))
        if parts is None:
            return None
        return {row["id"]: part for row, part in zip(rows, parts, strict=True)}

    def remember_continuation(self, rows: list[dict], parts: dict[int, str]) -> None:
        with self._lock:
            if len(self._groups) < _LIMIT:
                self._groups[_continuation_key(rows)] = tuple(parts[row["id"]] for row in rows)

    def title(self, source: str) -> str | None:
        with self._lock:
            return self._titles.get(_title_key(source))

    def remember_title(self, source: str, translated: str):
        with self._lock:
            if len(self._titles) < _LIMIT:
                self._titles[_title_key(source)] = translated

    def pairs(self) -> list[tuple[str, str]]:
        """A snapshot of validated source and translation pairs for the glossary check."""
        with self._lock:
            entries = [(source, value) for (source, _), (_, value) in self._rows.items()]
            for group, parts in self._groups.items():
                entries.append((" ".join(key[0] for key, _ in group), "".join(parts)))
            return entries

    def link_labels(self) -> dict[str, str]:
        """Yield unambiguous whole-row names, with any printed list bullet."""
        labels = {}
        with self._lock:
            for (source, values), (_, target) in self._rows.items():
                prefix = ""
                if len(values) == 1:
                    slot, glyph = values[0]
                    if glyph in LIST_GLYPHS and source.startswith(slot) and target.startswith(slot):
                        prefix = glyph
                        source, target = source[len(slot) :].strip(), target[len(slot) :].strip()
                if re.fullmatch(r"[A-Za-z]+(?: [A-Za-z]+)*", source):
                    key = prefix + source
                    if labels.setdefault(key, target) != target:
                        labels[key] = ""
        return {
            k: v for k, v in labels.items() if re.fullmatch(r"[\u3400-\u4dbf\u4e00-\u9fff]+", v)
        }

    def lookup(self, source: str, label: str, formulas: dict[str, str] | None = None) -> str | None:
        with self._lock:
            entry = self._rows.get(row_key(source, formulas))
        if entry is None:
            return None
        stored_label, translated = entry
        if stored_label == label:
            return translated
        # Cross-label reuse must pass the gate the new label imposes:
        # an optional row the model retained in English must not
        # satisfy the same text arriving where translation is
        # required, and keyword/title rows carry stricter checks.
        try:
            # The cached translation was validated against the
            # restored serialization; re-judging it against the raw
            # row would reject exactly the glued-identifier rows
            # restoration repaired.
            restored = self._restore_spaces(source, formulas)
            validate_paragraph(
                restored,
                translated,
                layout_label=label,
                minimum_han_source=terminal_formula_prose_source(restored),
            )
        except ServiceError:
            return None
        return translated

    def remember(
        self, source: str, label: str, translated: str, formulas: dict[str, str] | None = None
    ) -> None:
        key = row_key(source, formulas)
        with self._lock:
            existing = self._rows.get(key)
            if existing is None and len(self._rows) >= _LIMIT:
                return
            if existing == (label, translated):
                return
            if existing is not None and existing[1] != translated:
                # Neither an exact echo nor a row reflowed to join split
                # words may evict a real translation for another label.
                if translated == source or translated == self._restore_spaces(source, formulas):
                    return
            self._rows[key] = (label, translated)
