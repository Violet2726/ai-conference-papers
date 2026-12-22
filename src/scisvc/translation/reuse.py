"""Reuse validated rows and title fragments within one paper only."""

import re
import threading
from collections.abc import Callable

from scisvc.classification.rows import layout_label, terminal_formula_prose_source
from scisvc.classification.surface import rejoin_line_break_hyphens
from scisvc.errors import ServiceError
from scisvc.paragraph_validation import validate_paragraph

_LIMIT = 20_000


def _title_key(text: str) -> str:
    value = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text)
    return re.sub(r"\s+", " ", value).strip()


def _continuation_key(rows: list[dict]) -> tuple[tuple[str, str], ...]:
    return tuple((row["input"], layout_label(row)) for row in rows)


class DocumentTranslations:
    """A repeated row can carry a new label. Validate the cached value under that label."""

    def __init__(self, restore_spaces: Callable[[str], str]):
        self._restore_spaces = restore_spaces
        self._lock = threading.Lock()
        self._rows: dict[str, tuple[str, str]] = {}
        self._titles: dict[str, str] = {}
        self._groups: dict[tuple[tuple[str, str], ...], tuple[str, ...]] = {}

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
        """A snapshot deduplicated by source text for the glossary check."""
        with self._lock:
            entries = {source: value for source, (_, value) in self._rows.items()}
            for group, parts in self._groups.items():
                entries[" ".join(source for source, _ in group)] = "".join(parts)
            return list(entries.items())

    def lookup(self, source: str, label: str) -> str | None:
        with self._lock:
            entry = self._rows.get(source)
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
            restored = self._restore_spaces(source)
            validate_paragraph(
                restored,
                translated,
                layout_label=label,
                minimum_han_source=terminal_formula_prose_source(restored),
            )
        except ServiceError:
            return None
        return translated

    def remember(self, source: str, label: str, translated: str) -> None:
        with self._lock:
            existing = self._rows.get(source)
            if existing is None and len(self._rows) >= _LIMIT:
                return
            if (
                existing is not None
                and existing[1] != rejoin_line_break_hyphens(source)
                and translated == rejoin_line_break_hyphens(source)
            ):
                # A retained-source result under an optional label
                # must not evict a real translation of the same text;
                # alternating labels would otherwise re-pay for the
                # translation on every cycle.
                return
            if existing == (label, translated):
                return
            self._rows[source] = (label, translated)
