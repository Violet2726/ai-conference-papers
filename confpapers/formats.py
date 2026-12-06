"""Output formats for search results: text, jsonl, json, csv, md (Markdown) and bib (BibTeX)."""
from __future__ import annotations

import csv
import json
import re
from itertools import chain
from typing import Iterable, TextIO

from .dataset import FIELDS

FORMATS = ("text", "jsonl", "json", "csv", "md", "bib")

BOOKTITLES = {
    "ACL": "Proceedings of the Annual Meeting of the Association for Computational Linguistics (ACL)",
    "AAAI": "Proceedings of the AAAI Conference on Artificial Intelligence",
    "ICML": "Proceedings of the International Conference on Machine Learning (ICML)",
    "NeurIPS": "Advances in Neural Information Processing Systems (NeurIPS)",
    "ICLR": "International Conference on Learning Representations (ICLR)",
    "CVPR": "Proceedings of the IEEE/CVF Conference on Computer Vision and Pattern Recognition",
    "ICCV": "Proceedings of the IEEE/CVF International Conference on Computer Vision",
    "KDD": "Proceedings of the ACM SIGKDD Conference on Knowledge Discovery and Data Mining",
    "ACM MM": "Proceedings of the ACM International Conference on Multimedia",
    "WWW": "Proceedings of the ACM Web Conference",
    "SIGIR": "Proceedings of the International ACM SIGIR Conference on Research and Development in Information Retrieval",
}

def _authors_short(authors: list[str], limit: int = 3) -> str:
    if not authors:
        return "(authors unavailable)"
    shown = ", ".join(authors[:limit])
    return shown + (f", et al. ({len(authors)} authors)" if len(authors) > limit else "")


def _label(record: dict) -> str:
    parts = [f"{record['venue']} {record['year']}", record["track"]]
    if record.get("presentation"):
        parts.append(record["presentation"])
    if record.get("topic"):
        parts.append(record["topic"])
    return " | ".join(parts)


def write_text(records: Iterable[dict], out: TextIO) -> None:
    for number, record in enumerate(records, 1):
        out.write(f"[{number}] {record['title']}\n")
        out.write(f"    {_label(record)}\n")
        out.write(f"    {_authors_short(record['authors'])}\n")
        out.write(f"    {record['url']}  ({record['id']})\n\n")


def write_jsonl(records: Iterable[dict], out: TextIO) -> None:
    for record in records:
        out.write(json.dumps(record, ensure_ascii=False) + "\n")


def write_json(records: Iterable[dict], out: TextIO) -> None:
    json.dump(list(records), out, ensure_ascii=False, indent=2)
    out.write("\n")


def write_csv(records: Iterable[dict], out: TextIO) -> None:
    remaining = iter(records)
    first = next(remaining, None)
    columns = list(FIELDS) + (["score"] if first is not None and "score" in first else [])
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    for record in chain(() if first is None else (first,), remaining):
        writer.writerow(["; ".join(record[c]) if c == "authors" else ("" if record.get(c) is None else record[c]) for c in columns])


def write_markdown(records: Iterable[dict], out: TextIO) -> None:
    for record in records:
        title = record["title"].replace("[", "\\[").replace("]", "\\]")
        extra = f", {record['presentation']}" if record.get("presentation") else ""
        out.write(f"- [{title}]({record['url']}) — {_authors_short(record['authors'])}. *{record['venue']} {record['year']}* ({record['track']}{extra})\n")


def bibtex_key(record: dict) -> str:
    """Use the same stable, BibTeX-safe UTF-8 ID encoding as the browser."""
    identifier = record.get("id")
    if not isinstance(identifier, str) or not identifier:
        raise ValueError("BibTeX export requires a stable paper ID")
    return "p" + identifier.encode("utf-8").hex()


def _bib_escape(text: str) -> str:
    text = str(text)
    output = []
    slashes = 0
    math = False
    environments = 0
    for index, character in enumerate(text):
        escaped = slashes % 2 == 1
        if character == "\\" and not escaped:
            environment = re.match(
                r"\\(begin|end)\{(?:aligned|align|equation|gather|multline|matrix|pmatrix|bmatrix|cases)\*?\}",
                text[index:],
            )
            if environment:
                environments = max(0, environments + (1 if environment.group(1) == "begin" else -1))
        if character == "$" and not escaped:
            math = not math
        if escaped and character in "([":
            math = True
        if escaped and character in ")]":
            math = False
        if not escaped and (character in "%#" or (not math and not environments and character in "&_")):
            output.append("\\")
        output.append(character)
        slashes = slashes + 1 if character == "\\" else 0
    return "".join(output)


def write_bibtex(records: Iterable[dict], out: TextIO) -> None:
    for record in records:
        key = bibtex_key(record)
        fields = [
            ("title", "{" + _bib_escape(record["title"]) + "}"),
            ("author", " and ".join(_bib_escape(a) for a in record["authors"])),
            ("booktitle", BOOKTITLES.get(record["venue"], record["venue"])),
            ("year", str(record["year"])),
            ("url", record["url"]),
        ]
        if record.get("doi"):
            fields.append(("doi", record["doi"]))
        if record.get("pdf_url"):
            fields.append(("pdf", record["pdf_url"]))
        body = ",\n".join(f"  {name} = {{{value}}}" for name, value in fields if value)
        out.write(f"@inproceedings{{{key},\n{body}\n}}\n\n")


WRITERS = {
    "text": write_text,
    "jsonl": write_jsonl,
    "json": write_json,
    "csv": write_csv,
    "md": write_markdown,
    "bib": write_bibtex,
}


def write(records: Iterable[dict], fmt: str, out: TextIO) -> None:
    if fmt not in WRITERS:
        raise ValueError(f"unknown format {fmt!r}; choose from {', '.join(FORMATS)}")
    WRITERS[fmt](records, out)
