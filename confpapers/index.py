"""Full-text search over the dataset with SQLite FTS5 (BM25 ranking, Porter stemming).

The index is a disposable cache built from the JSONL files on first use and
rebuilt automatically when any data file changes. Python builds whose SQLite
lacks FTS5 fall back to substring matching.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Iterable, Optional, Sequence, Union

from . import dataset

INDEX_VERSION = "2"
# Relative BM25 weights of the indexed text columns.
WEIGHTS = {"title": 6.0, "abstract": 1.0, "topic": 2.0}
SORTS = ("relevance", "year", "title")
PRESENTATIONS = ("Oral", "Spotlight", "Poster")

_COLUMNS = ", ".join(f"{name} {'INTEGER' if name == 'year' else 'TEXT'}" for name in dataset.FIELDS)
_SCHEMA = f"""
CREATE TABLE papers (rowid INTEGER PRIMARY KEY, {_COLUMNS});
CREATE UNIQUE INDEX papers_id ON papers(id);
CREATE INDEX papers_venue_year ON papers(venue, year);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
_FTS = (
    "CREATE VIRTUAL TABLE papers_fts USING fts5(title, abstract, topic, content='papers', "
    "content_rowid='rowid', tokenize='porter unicode61 remove_diacritics 2')"
)


def index_path() -> Path:
    return dataset.cache_dir() / "index.sqlite"


def fts5_available() -> bool:
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        return True
    except sqlite3.OperationalError:
        return False


def _fingerprint(files: Sequence[Path]) -> str:
    digest = hashlib.sha256(INDEX_VERSION.encode())
    for path in files:
        stat = path.stat()
        digest.update(f"{path.parent.name}/{path.name}|{stat.st_size}|{stat.st_mtime_ns}\n".encode())
    return digest.hexdigest()


def build_index(target: Path, files: Sequence[Path]) -> Path:
    """Write a fresh index for ``files`` to ``target`` atomically."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix="index-", suffix=".sqlite", dir=target.parent)
    os.close(handle)
    fts = fts5_available()
    placeholders = ", ".join("?" for _ in dataset.FIELDS)
    try:
        with closing(sqlite3.connect(temp)) as db:
            db.executescript(_SCHEMA)
            for path in files:
                with path.open(encoding="utf-8") as fh:
                    rows = []
                    for number, line in enumerate(fh, 1):
                        if not line.strip():
                            continue
                        try:
                            record = json.loads(line)
                            row = [record[name] for name in dataset.FIELDS]
                        except (ValueError, KeyError) as error:
                            raise ValueError(f"{path}:{number}: {error}") from error
                        row[dataset.FIELDS.index("authors")] = json.dumps(record["authors"], ensure_ascii=False)
                        rows.append(row)
                db.executemany(f"INSERT INTO papers ({', '.join(dataset.FIELDS)}) VALUES ({placeholders})", rows)
            if fts:
                db.execute(_FTS)
                db.execute("INSERT INTO papers_fts(papers_fts) VALUES ('rebuild')")
            db.executemany(
                "INSERT INTO meta VALUES (?, ?)",
                [("fingerprint", _fingerprint(files)), ("fts", "1" if fts else "0")],
            )
            db.commit()
        os.replace(temp, target)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return target


def ensure_index(path: Optional[Path] = None, rebuild: bool = False) -> Path:
    """Return an up-to-date index, (re)building it when the data files changed."""
    path = Path(path) if path else index_path()
    files = dataset.data_files()
    if not files:
        raise FileNotFoundError("no data files found; is the data/ directory present?")
    if not rebuild and path.is_file():
        try:
            with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as db:
                row = db.execute("SELECT value FROM meta WHERE key = 'fingerprint'").fetchone()
            if row and row[0] == _fingerprint(files):
                return path
        except sqlite3.DatabaseError:
            pass
    return build_index(path, files)


def match_expression(terms: Iterable[str], any_term: bool = False) -> str:
    """Turn plain search terms into a safe FTS5 query.

    Each term becomes a quoted phrase (so ``"multi-agent"`` or ``"retrieval augmented"``
    work as typed); a trailing ``*`` requests prefix matching.
    """
    parts = []
    for term in terms:
        term = term.strip()
        prefix = term.endswith("*")
        term = term.rstrip("*").strip()
        if term:
            parts.append('"' + term.replace('"', '""') + '"' + ("*" if prefix else ""))
    return (" OR " if any_term else " AND ").join(parts)


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _row_to_record(row: sqlite3.Row) -> dict:
    record = {name: row[name] for name in dataset.FIELDS}
    record["authors"] = json.loads(record["authors"])
    return record


def search(
    terms: Union[str, Sequence[str], None] = None,
    *,
    venue: dataset.VenueArg = None,
    year: dataset.YearArg = None,
    track: Optional[str] = None,
    topic: Optional[str] = None,
    author: Optional[str] = None,
    presentation: Optional[str] = None,
    any_term: bool = False,
    raw: bool = False,
    sort: str = "relevance",
    limit: Optional[int] = 20,
    index: Optional[Path] = None,
) -> list[dict]:
    """Search titles, abstracts and topics; returns records with an added ``score``.

    ``terms`` is a string (one phrase) or a list of terms that must all match
    (``any_term=True`` for OR). ``raw=True`` passes ``terms`` to FTS5 unchanged,
    enabling operators such as ``NEAR``, ``NOT`` and column filters.
    ``track``/``topic``/``author`` are case-insensitive substring filters.
    """
    if sort not in SORTS:
        raise ValueError(f"sort must be one of {SORTS}")
    terms = [terms] if isinstance(terms, str) else list(terms or [])
    where: list[str] = []
    params: list = []
    venues = dataset.parse_venues(venue)
    if venues:
        where.append(f"p.venue IN ({', '.join('?' for _ in venues)})")
        params += [dataset.VENUES[slug] for slug in venues]
    years = dataset.parse_years(year)
    if years:
        where.append(f"p.year IN ({', '.join('?' for _ in years)})")
        params += years
    for column, value in (("track", track), ("topic", topic), ("authors", author)):
        if value:
            where.append(f"p.{column} LIKE ? ESCAPE '\\'")
            params.append(_like(value))
    if presentation:
        where.append("lower(p.presentation) = ?")
        params.append(presentation.strip().lower())

    path = ensure_index(index)
    with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        fts = db.execute("SELECT value FROM meta WHERE key = 'fts'").fetchone()[0] == "1"
        query = " ".join(terms).strip() if raw else match_expression(terms, any_term)
        if query and fts:
            weights = ", ".join(str(w) for w in WEIGHTS.values())
            sql = (
                f"SELECT p.*, -bm25(papers_fts, {weights}) AS score FROM papers_fts "
                "JOIN papers p ON p.rowid = papers_fts.rowid WHERE papers_fts MATCH ?"
            )
            params.insert(0, query)
            if where:
                sql += " AND " + " AND ".join(where)
        elif query:
            words = [t.strip().strip('"').rstrip("*").lower() for t in terms if t.strip().strip('"*')]
            per_term = []
            score_parts = []
            for word in words:
                pattern = _like(word)
                per_term.append(
                    "(lower(p.title) LIKE ? ESCAPE '\\' OR lower(coalesce(p.abstract, '')) LIKE ? ESCAPE '\\' "
                    "OR lower(coalesce(p.topic, '')) LIKE ? ESCAPE '\\')"
                )
                score_parts.append(
                    "(lower(p.title) LIKE ? ESCAPE '\\') * 6 + (lower(coalesce(p.abstract, '')) LIKE ? ESCAPE '\\')"
                )
            score_params = [_like(w) for w in words for _ in range(2)]
            term_params = [_like(w) for w in words for _ in range(3)]
            sql = f"SELECT p.*, ({' + '.join(score_parts)}) AS score FROM papers p WHERE "
            sql += "(" + (" OR " if any_term else " AND ").join(per_term) + ")"
            if where:
                sql += " AND " + " AND ".join(where)
            params = score_params + term_params + params
        else:
            sql = "SELECT p.*, 0.0 AS score FROM papers p"
            if where:
                sql += " WHERE " + " AND ".join(where)
        if sort == "relevance" and query:
            sql += " ORDER BY score DESC, p.year DESC, p.title COLLATE NOCASE"
        elif sort == "title":
            sql += " ORDER BY p.title COLLATE NOCASE, p.id"
        else:
            sql += " ORDER BY p.year DESC, p.venue, p.title COLLATE NOCASE"
        sql += " LIMIT ?"
        params.append(limit if limit and limit > 0 else -1)
        try:
            rows = db.execute(sql, params).fetchall()
        except sqlite3.OperationalError as error:
            raise ValueError(f"invalid search query {query!r}: {error}") from error
    results = []
    for row in rows:
        record = _row_to_record(row)
        record["score"] = round(float(row["score"]), 4)
        results.append(record)
    return results


def facets(field: str, *, venue: dataset.VenueArg = None, year: dataset.YearArg = None) -> list[tuple[str, int]]:
    """Distinct values of ``track``, ``topic`` or ``presentation`` with counts."""
    if field not in ("track", "topic", "presentation"):
        raise ValueError("field must be track, topic or presentation")
    where, params = [f"{field} IS NOT NULL"], []
    venues = dataset.parse_venues(venue)
    if venues:
        where.append(f"venue IN ({', '.join('?' for _ in venues)})")
        params += [dataset.VENUES[slug] for slug in venues]
    years = dataset.parse_years(year)
    if years:
        where.append(f"year IN ({', '.join('?' for _ in years)})")
        params += years
    path = ensure_index()
    with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as db:
        rows = db.execute(
            f"SELECT {field}, COUNT(*) FROM papers WHERE {' AND '.join(where)} "
            f"GROUP BY {field} ORDER BY COUNT(*) DESC, {field}",
            params,
        ).fetchall()
    return [(value, count) for value, count in rows]
