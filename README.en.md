# AI Conference Papers: ACL · AAAI · ICML · NeurIPS · ICLR

[![CI](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ci.yml/badge.svg)](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/code-MIT-blue.svg)](LICENSE)

[中文](README.md) | English

Structured metadata for the **main-conference papers** of ACL, AAAI, ICML, NeurIPS and ICLR (all CCF-A) from 2023 to 2026: title, authors, abstract, research topic, track, presentation type (Oral / Spotlight / Poster), landing page and PDF links, DOI and OpenReview id. The data is stored as JSONL in this repository so other research projects can

- find related work in a field and build reading lists,
- use it as a corpus for bibliometrics, paper recommendation or retrieval experiments,
- load it by venue and year from code.

The bundled `confpapers` tool uses only the Python standard library: clone and search (BM25 ranking with stemming), then export BibTeX, CSV or Markdown.

## Overview

<!-- stats:begin -->
| Venue | 2023 | 2024 | 2025 | 2026 | Total | With abstract |
|:---|---:|---:|---:|---:|---:|---:|
| ACL | 1,075 | 940 | 1,699 | 2,296 | **6,010** | 100% |
| AAAI | 1,720 | 2,517 | 3,182 | 4,417 | **11,836** | 100% |
| ICML | 1,828 | 2,610 | 3,331 | 6,554 | **14,323** | 100% |
| NeurIPS | 3,540 | 4,494 | 5,824 | 6,125 | **19,983** | 89% |
| ICLR | 1,574 | 2,260 | 3,705 | 5,353 | **12,892** | 100% |
| **Total** | **9,737** | **12,821** | **17,741** | **24,745** | **65,044** | 97% |

Data updated: 2026-10-30
<!-- stats:end -->

Only CCF-A **main-conference** papers are included: no ACL Findings, demos or workshops; no AAAI journal track, student abstracts or demos; no ICML / NeurIPS / ICLR workshops or journal-track presentations. See [docs/sources.md](docs/sources.md) (Chinese) for the exact rules.

## Quick start

### Command line

Python 3.10+ and nothing else:

```bash
git clone --depth 1 https://github.com/Violet2726/ai-conference-papers.git
cd ai-conference-papers
python -m confpapers search "retrieval augmented generation" -v ACL -y 2024-2026
```

The first search builds an index under `.cache/` in a few seconds; it is rebuilt automatically when the data changes.

```bash
# all terms must match by default; --any for OR; agent* is a prefix; quoted text is a phrase
python -m confpapers search multi-agent debate -y 2025-2026 -n 50
# filters
python -m confpapers search diffusion --topic "Computer Vision" --presentation oral
python -m confpapers search --author "Yoshua Bengio" -n 0
# exports
python -m confpapers search "tool use" agent -v ACL,ICLR -f bib -o refs.bib
python -m confpapers search "in-context learning" -n 100 -f md -o reading-list.md
python -m confpapers search -v NeurIPS -y 2025 --track Datasets -n 0 -f csv -o neurips2025-dnb.csv
# topics with counts, one record, statistics
python -m confpapers topics -v ICML -y 2026
python -m confpapers show iclr-2025-zCxGCdzreM
python -m confpapers stats
```

`--raw` accepts [SQLite FTS5 query syntax](https://www.sqlite.org/fts5.html#full_text_query_syntax) (`NOT`, `NEAR`, `title: …`).

### Python

```python
import confpapers

papers = confpapers.load("ICLR", 2025)                   # list of dicts
subset = confpapers.load(["ACL", "AAAI"], "2024-2026")
hits = confpapers.search("long context", venue=["ICML", "NeurIPS"], year=2026, limit=20)
```

Use it from another project either as a git submodule / clone plus `pip install -e <path>`, or with `pip install git+https://github.com/Violet2726/ai-conference-papers.git`; in the latter case the data files are downloaded from GitHub on first use and cached in `~/.cache/confpapers` (pin a tag with `CONFPAPERS_REF`).

### Raw files

```text
https://raw.githubusercontent.com/Violet2726/ai-conference-papers/main/data/papers/<venue>/<year>.jsonl
<venue> ∈ acl, aaai, icml, neurips, iclr
```

```python
import pandas as pd
df = pd.read_json("https://raw.githubusercontent.com/Violet2726/ai-conference-papers/main/data/papers/iclr/2025.jsonl", lines=True)
```

```sql
-- DuckDB, from the repository root
SELECT venue, year, count(*) FROM read_json_auto('data/papers/*/*.jsonl') GROUP BY ALL ORDER BY ALL;
```

Tagged releases also ship `papers.jsonl.gz`, `papers.csv.gz` and `papers.sqlite` (with an FTS5 index).

## Record format

One JSON object per line, fixed field order, `null` for missing values:

| Field | Description |
|---|---|
| `id` | Stable unique id `<venue>-<year>-<source id>`, e.g. `acl-2025-long.1019`, `aaai-2025-33519`, `iclr-2025-zCxGCdzreM` |
| `venue`, `year` | `ACL`, `AAAI`, `ICML`, `NeurIPS` or `ICLR`; conference year |
| `title`, `authors`, `abstract` | Title, author names in byline order, abstract |
| `track` | ACL `Long` / `Short`; AAAI `Main` or a special track; otherwise `Main`, `Datasets and Benchmarks`, `Evaluations and Datasets`, `Position` |
| `topic` | Venue-assigned research area, e.g. `Deep Learning->Large Language Models` (ICLR/ICML/NeurIPS) or `Computer Vision` (AAAI); none for ACL |
| `presentation` | `Oral` / `Spotlight` / `Poster` (ICLR/ICML/NeurIPS) |
| `url`, `pdf_url` | Landing page (official proceedings first) and PDF |
| `doi`, `openreview_id` | DOI (ACL, AAAI); OpenReview forum id |

Machine-readable schema: [schema/paper.schema.json](schema/paper.schema.json). Per-file counts, field coverage, checksums and source URLs: [data/manifest.json](data/manifest.json).

## Sources

ACL Anthology metadata (ACL); AAAI OJS proceedings and its OAI-PMH feed (AAAI); the official `<venue>.cc` conference programmes (ICLR, ICML, NeurIPS) plus PMLR proceedings (ICML). NeurIPS 2026 takes place in December 2026, so its records come from the accepted-paper programme, which is still being updated; about 36% of those papers have no abstract yet. Rebuild after the conference to fill the gaps.

## Maintenance

```bash
python -m confpapers build                                # rebuild everything from the sources (cached)
python -m confpapers build -v NeurIPS -y 2026 --refresh   # re-fetch one venue-year
python -m confpapers validate                             # check data files and manifest
```

See [docs/maintenance.md](docs/maintenance.md) (Chinese) and [CHANGELOG.md](CHANGELOG.md).

## License and citation

Code and documentation: [MIT](LICENSE). Paper metadata (titles, author names, abstracts) comes from public conference pages and remains the property of the authors and publishers; the MIT license does not apply to it. It is provided for research and literature search; rights holders may request removal through an issue. Please cite this repository ([CITATION.cff](CITATION.cff)) and the papers you use.
