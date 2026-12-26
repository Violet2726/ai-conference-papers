"""Slow conformance oracle. Scan display strings without loading the index or production parser.

Vectors are constructed from an explicit grammar, so this verifier only needs an independent
interpreter for that subset. Add single-purpose assertions for the other contract boundaries.
"""

from __future__ import annotations

import json
import re
import unicodedata
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORDS = (
    "retrieval",
    "augmented",
    "generation",
    "c++",
    "c#",
    "RAG",
    "survey",
    "wei",
    "Li",
    "missing",
    "agent",
    "evaluated",
)
PHRASES = (
    '"retrieval augmented generation"',
    '"augmented generation"',
    '"Wei Li"',
    '"Ming Wei"',
    '"retrieval improves"',
)
FIELDS = ("title", "abstract", "topic", "author")
WEIGHT = (6, 1, 2, 2)


def tokenize(value: str) -> list[str]:
    terms = re.findall(r"c\+\+|c#|[^\W_]+", unicodedata.normalize("NFKC", value).casefold())
    return [
        {
            "agents": "agent",
            "models": "model",
            "networks": "network",
            "transformers": "transformer",
            "encoders": "encoder",
            "decoders": "decoder",
            "tokens": "token",
            "graphs": "graph",
            "videos": "video",
            "images": "image",
            "datasets": "dataset",
            "samples": "sample",
            "embeddings": "embedding",
        }.get(t, t)
        for t in terms
    ]


def prepare(row: dict) -> list[list[list[str]]]:
    return [[tokenize(row[key] or "")] for key in FIELDS[:3]] + [[tokenize(a) for a in row["authors"]]]


def expression(q: str, expand: bool) -> tuple:
    groups = []
    excluded = []
    for group in q.split(" OR "):
        atoms = []
        for neg, field, raw in re.findall(
            r'(-?)(?:(title|abstract|topic|author):)?("[^"]+"|[^\s]+)', group
        ):
            target = excluded if neg else atoms
            item = (
                field,
                tokenize(raw),
                raw.endswith("*"),
                expand and not neg and field != "author" and raw.casefold() == "rag",
            )
            if item not in target:
                target.append(item)
        groups.append(atoms)
    return groups, excluded


def check_atom(paper: list, atom: tuple) -> int:
    label, tokens, prefix, expansion = atom
    options = [tokens] + ([["retrieval", "augmented", "generation"]] if expansion else [])
    best = 0
    for variant, needle in enumerate(options):
        score = 0
        for idx, sections in enumerate(paper):
            if label and FIELDS[idx] != label:
                continue
            for words in sections:
                if prefix:
                    locations = [j for j, w in enumerate(words) if w.startswith(needle[0])]
                else:
                    if needle[0] not in words:
                        continue
                    locations = [
                        j
                        for j, w in enumerate(words)
                        if w == needle[0] and words[j : j + len(needle)] == needle
                    ]
                if locations:
                    score += 100 * WEIGHT[idx] + 5 * (idx == 0 and locations[0] == 0)
                    break
        if score:
            best = max(best, score + 10 * (variant == 0))
    return best


def whole_title(groups: list, excluded: list, title: list[str]) -> bool:
    return (
        len(groups) == 1
        and not excluded
        and len(title) >= 2
        and all(not prefix and field in ("", "title") for field, _, prefix, _ in groups[0])
        and [word for _, tokens, _, _ in groups[0] for word in tokens] == title
    )


def scan(rows: list[dict], query: dict) -> list[str]:
    groups, exclude = expression(query.get("q", ""), query.get("expand", False))
    author = set(tokenize(query.get("author", "")))
    scored = []
    for row in rows:
        paper = prepare(row)
        if author and not any(author <= set(a) for a in paper[3]):
            continue
        if any(check_atom(paper, t) for t in exclude):
            continue
        best = -1
        for group in groups:
            score = 0
            for atom in group:
                contribution = check_atom(paper, atom)
                if not contribution:
                    break
                score += contribution
            else:
                best = max(score, best)
        if best >= 0:
            match query.get("sort"):
                case "title":
                    key = (row["title"].casefold(), row["id"])
                case "year":
                    key = (-row["year"], row["id"])
                case "oldest":
                    key = (row["year"], row["id"])
                case _:
                    key = (
                        not whole_title(groups, exclude, paper[0][0]),
                        -best,
                        -row["year"],
                        row["id"],
                    )
            scored.append((key, row["id"]))
    return [pid for key, pid in sorted(scored)]


def generate() -> list[dict]:
    rows = json.loads((ROOT / "sources/example.json").read_bytes())
    queries = [
        {"q": f"{field}{term}"}
        for field, term in product(("", "author:", "title:", "abstract:", "topic:"), WORDS + PHRASES)
    ]
    queries.extend(
        {"q": f"{x} {op}{y}"} for x, y, op in product(WORDS[:6], WORDS[2:9], ("", "OR ", "-"))
    )
    queries.extend(
        {"q": q, "author": a}
        for q, a in product(
            ("", "retrieval", "C++", "generation"),
            ("Wei Li", "Li Wei", "Ming Li", "Ziwei", "Li", "Wei"),
        )
    )
    queries.extend(
        {"q": q, "sort": s, "expand": True}
        for q, s in product(
            (
                "RAG",
                "title:RAG",
                '"RAG"',
                "retr*",
                "gen*",
                "RAG -survey",
                "title:RAG OR title:retrieval",
            ),
            ("title", "year", "relevance", "oldest"),
        )
    )
    unique = {json.dumps(q, sort_keys=True): q for q in queries}
    results = [{"query": q, "ids": scan(rows, q)} for q in unique.values()]
    for text, code in [
        ('"unclosed', "INVALID_QUERY"),
        ("x*", "INVALID_QUERY"),
        ("author:", "INVALID_QUERY"),
        ("RAG OR", "INVALID_QUERY"),
        ("-survey", "INVALID_QUERY"),
        ("iclr-2025-missing", "NOT_FOUND"),
        ("https://invalid.example/abc", "INVALID_QUERY"),
        ("C++ (RAG OR C#)", "INVALID_QUERY"),
        (" ".join(["term"] * 25), "INVALID_QUERY"),
        (" OR ".join(["C++"] * 9), "INVALID_QUERY"),
        ("RAG*word", "INVALID_QUERY"),
        ("x" * 513, "INVALID_QUERY"),
    ]:
        results.append(dict(query={"q": text}, error=code))
    return results


if __name__ == "__main__":
    out = ROOT / "contracts/vectors.json"
    out.write_text(json.dumps(generate(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
