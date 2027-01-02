"""Slow conformance oracle. Scan display strings without loading the index or production parser.

Vectors are constructed from an explicit grammar, so this verifier only needs an independent
interpreter for that subset. Add single-purpose assertions for the other contract boundaries.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections.abc import Iterable
from itertools import pairwise, product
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


def tokenize(value: str) -> list[str]:
    text = unicodedata.normalize("NFKC", value).casefold()
    # Read normalized words with a cursor, independent of the search lexer.
    terms = []
    i = 0
    while i < len(text):
        if not text[i].isalnum():
            i += 1
            continue
        at = i
        i += 1
        while i < len(text) and (text[i].isalnum() or "\u0300" <= text[i] <= "\u036f"):
            i += 1
        suffix = "++" if text.startswith("++", i) else text[i : i + 1]
        end = i + len(suffix)
        if (suffix in ("++", "#") or suffix == "*" and i == at + 1 and not text[at].isdecimal()) and (
            end == len(text) or not text[end].isalnum()
        ):
            i = end
        terms.append(text[at:i])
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


def expression(query: dict, lexicon: dict) -> tuple:
    """Interpret the deliberately small grammar used by the independent cases."""
    q = query.get("q", "")
    aliases = lexicon["aliases"] if query.get("expand") else {}
    if query.get("explore"):
        sequence = tokenize(q)
        keep = {
            word: (
                "content",
                (word,),
                False,
                tuple(aliases.get(word) or aliases.get(lexicon["inflections"].get(word), ())),
            )
            for word in sequence
            if word not in lexicon["stop"]
        }
        return (
            [list(keep.values())],
            [],
            list(
                dict.fromkeys(
                    (keep[a], keep[b]) for a, b in pairwise(sequence) if a in keep and b in keep
                )
            ),
        )
    groups = []
    excluded = []
    for group in q.split(" OR "):
        atoms = []
        for neg, field, raw in re.findall(
            r'(-?)(?:(title|abstract|topic|author):)?("[^"]+"|[^\s]+)', group
        ):
            target = excluded if neg else atoms
            target.append(
                (
                    field,
                    tuple(tokenize(raw)),
                    raw.endswith("*") and not tokenize(raw)[-1].endswith("*"),
                    tuple(aliases.get(raw.casefold(), ())) if not neg and field != "author" else (),
                )
            )
        groups.append(atoms)
    return groups, excluded, []


def adjacent(group: list, pairs: list, exploring: bool):
    for left, right in pairs if exploring else dict.fromkeys(pairwise(group)):
        if left[2] or right[2] or len(left[1]) != 1 or len(right[1]) != 1:
            continue
        fields = [
            field
            for field in ("title", "abstract")
            if left[0] in ("", field, "content") and right[0] in ("", field, "content")
        ]
        if fields:
            yield ("text" if len(fields) == 2 else fields[0], left[1] + right[1], False, False)


def complete(group: list, spec: dict):
    if len(group) < 2 or any(part[2] for part in group):
        return None
    text = tuple(word for part in group for word in part[1])
    if spec.get("explore"):
        text = tuple(tokenize(spec["q"]))
        if set(text) != {part[1][0] for part in group}:
            return None
    fields = [
        name
        for name in ("title", "abstract")
        if all(part[0] in ("", "content", name) for part in group)
    ]
    return ("text" if len(fields) == 2 else fields[0], text, False, False) if fields else None


def readings(atom: tuple) -> tuple:
    return (atom[0], atom[1], False, False), (atom[0], atom[3], False, False)


def observations(paper: list, atom: tuple, vocab: set[str], lexicon: dict):
    label, terms, prefix, expand = atom
    variants = [terms]
    if prefix:
        variants = [(w,) for w in vocab if w.startswith(terms[0])]
    if label == "content" and len(terms) == 1 and terms[0] in lexicon["inflections"]:
        variants.append((lexicon["inflections"][terms[0]],))
    if expand:
        variants.append(expand)
    for option, needle in enumerate(variants):
        if needle[0] not in vocab:
            continue
        counts = [0] * 4
        for i, sections in enumerate(paper):
            if (
                label == "content"
                and i == 3
                or label == "text"
                and i > 1
                or label not in ("", "text", "content", FIELDS[i])
            ):
                continue
            for tokens in sections:
                if len(needle) == 1:
                    counts[i] += tokens.count(needle[0])
                elif needle[0] in tokens:
                    counts[i] += sum(
                        tuple(tokens[j : j + len(needle)]) == needle
                        for j, word in enumerate(tokens)
                        if word == needle[0]
                    )
        if any(counts):
            yield (
                counts[0],
                counts[1],
                int(bool(counts[2])) + bool(counts[3]),
                bool(option and not prefix),
            )


def alternatives(group: list, lexicon: dict) -> dict[tuple, list[tuple]]:
    if len(group) < 2:
        return {}
    return {
        atom: [("content", (w,), False, False) for w in related]
        for atom in group
        if atom[0] == "content" and (related := lexicon["related"].get(atom[1][0]))
    }


def scan_many(rows: Iterable[dict], queries: list[dict], lexicon: dict) -> list[list[str]]:
    """Compute corpus statistics from strings. Never read a production index or score."""
    plans = [expression(q, lexicon) for q in queries]
    atoms = set()
    for (groups, exclude, pairs), spec in zip(plans, queries, strict=True):
        atoms.update(exclude)
        for group in groups:
            atoms.update(group)
            for variants in alternatives(group, lexicon).values():
                atoms.update(variants)
            for atom in group:
                if atom[3]:
                    atoms.update(readings(atom))
            if literal := complete(group, spec):
                atoms.add(literal)
            atoms.update(adjacent(group, pairs, spec.get("explore", False)))
    names = {tuple(tokenize(q["author"])): {} for q in queries if q.get("author")}
    stats: dict[tuple, dict[int, list]] = {atom: {} for atom in atoms}
    ids, years, titles, lengths = [], [], [], []
    active = set()
    for n, row in enumerate(rows):
        paper = prepare(row)
        ids.append(row["id"])
        years.append(row["year"])
        titles.append(paper[0][0])
        lengths.append((len(titles[-1]), len(paper[1][0])))
        if row.get("status") not in {"withdrawn", "retracted"}:
            active.add(n)
        for person, docs in names.items():
            for author in paper[3]:
                available = author.copy()
                positions = []
                exact = True
                # Reserve explicitly accented words before assigning plain
                # forms. A printed word cannot satisfy two name components.
                for requested in sorted(person, key=str.isascii):
                    if requested in available:
                        positions.append(available.index(requested))
                    else:
                        plain = [
                            "".join(
                                c
                                for c in unicodedata.normalize("NFD", v)
                                if not unicodedata.combining(c)
                            )
                            for v in available
                        ]
                        if not requested.isascii() or requested not in plain:
                            break
                        exact = False
                        positions.append(plain.index(requested))
                    available[positions[-1]] = ""
                else:
                    rank = 1 + 2 * exact + (max(positions) < len(person))
                    docs[n] = max(rank, docs.get(n, 0))
        vocab = {w for sections in paper for tokens in sections for w in tokens}
        for atom in atoms:
            if found := list(observations(paper, atom, vocab, lexicon)):
                stats[atom][n] = found
    size = len(ids)
    lt, la = [sum(x) / size or 1 for x in zip(*lengths, strict=True)]
    idf = {
        a: max(1, int(1000 * math.log((size + 1) / (len(d) + 0.5)) + 0.5)) if d else 0
        for a, d in stats.items()
    }

    def score(atom: tuple, n: int) -> int:
        if atom[3]:
            return sum(score(v, n) for v in readings(atom) if n in stats[v])
        best = 0
        for t, a, other, expanded in stats[atom][n]:
            total = (
                t * (4 / (1 - 0.3 + 0.3 * lengths[n][0] / lt))
                + a * (1 / (1 - 0.7 + 0.7 * lengths[n][1] / la))
                + other
            )
            base = max(1, int((2550 if expanded else 3000) * total / (2 + total) + 0.5))
            best = max(best, 1, (base * idf[atom] + 500) // 1000)
        return best

    results = []
    for (groups, exclude, pairs), spec in zip(plans, queries, strict=True):
        allowed = active.copy()
        if spec.get("author"):
            allowed.intersection_update(names[tuple(tokenize(spec["author"]))])
        for atom in exclude:
            allowed.difference_update(stats[atom])
        explore = spec.get("explore", False)
        best: dict[int, int] = {}
        for group in groups:
            extras = list(adjacent(group, pairs, explore))
            whole = complete(group, spec)
            related = alternatives(group, lexicon)
            required = set(group)
            total = sum(idf[a] for a in required)
            candidates = allowed.copy()
            if not explore:
                for a in required:
                    candidates.intersection_update(stats[a])
            for n in candidates:
                matches = [a for a in required if n in stats[a]]
                covered = sum(idf[a] for a in matches)
                if explore and (not total or 5 * covered < total):
                    continue
                contributions = {a: score(a, n) for a in matches}
                for a, variants in related.items():
                    for form in variants:
                        if n in stats[form]:
                            weighted = score(form, n) * idf[a] * 13
                            extra = (weighted + 10 * idf[form]) // (20 * idf[form])
                            contributions[a] = max(extra, contributions.get(a, 0))
                strength = sum(contributions.values())
                if explore and covered == total:
                    strength += total
                if whole and n in stats[whole]:
                    strength += (score(whole, n) + 1) // 2
                strength += sum((score(pair, n) + 2) // 4 for pair in extras if n in stats[pair])
                if not required and spec.get("author"):
                    strength = names[tuple(tokenize(spec["author"]))][n]
                best[n] = max(best.get(n, -1), strength)
        literal = []
        if (
            len(groups) == 1
            and not exclude
            and not explore
            and all(a[0] in ("", "title") and not a[2] for a in groups[0])
        ):
            literal = [word for a in groups[0] for word in a[1]]

        def key(n: int, spec=spec, literal=literal, best=best) -> tuple:
            match spec.get("sort"):
                case "title":
                    return (titles[n], ids[n])
                case "year":
                    return (-years[n], ids[n])
                case "oldest":
                    return (years[n], ids[n])
                case _:
                    return (titles[n] != literal, -best[n], -years[n], ids[n])

        results.append([ids[n] for n in sorted(best, key=key)])
    return results


def generate() -> list[dict]:
    from paperdata.pipeline.compile import forms

    rows = json.loads((ROOT / "paperdata/sources/example.json").read_bytes())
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
    queries.extend(
        {"q": q, "explore": True, "expand": expand}
        for q, expand in product(
            (
                "How can retrieval improve generation?",
                "RAG for C++",
                "Wei Li",
                "retrieval unknown",
                "retrieval retrieval generation",
                "C# (retrieval) and survey",
                "missing",
            ),
            (False, True),
        )
    )
    unique = {json.dumps(q, sort_keys=True): q for q in queries}
    inputs = list(unique.values())
    results = [
        {"query": q, "ids": ids}
        for q, ids in zip(inputs, scan_many(rows, inputs, forms(rows)), strict=True)
    ]
    for text, code in [
        ('"unclosed', "INVALID_QUERY"),
        ("xx*", "INVALID_QUERY"),
        ("author:", "INVALID_QUERY"),
        ("RAG OR", "INVALID_QUERY"),
        ("-survey", "INVALID_QUERY"),
        ("iclr-2025-missing", "NOT_FOUND"),
        ("https://repository.example/abc", "NOT_FOUND"),
        ("https://bad..example/abc", "INVALID_QUERY"),
        ("C++ (RAG OR C#)", "INVALID_QUERY"),
        (" ".join(["term"] * 25), "INVALID_QUERY"),
        (" OR ".join(["C++"] * 9), "INVALID_QUERY"),
        ("RAG*word", "INVALID_QUERY"),
        ("x" * 513, "INVALID_QUERY"),
    ]:
        results.append(dict(query={"q": text}, error=code))
    return results


if __name__ == "__main__":
    out = ROOT / "contracts/catalog/vectors.json"
    out.write_text(json.dumps(generate(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
