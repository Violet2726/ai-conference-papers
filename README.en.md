# AI Conference Papers

[![CI](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ci.yml/badge.svg)](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/code-MIT-blue.svg)](LICENSE)

[中文](README.md) | English

**[Open the website](https://ai-conference-papers-web.vercel.app/)** (no account needed) · **[Quickstart](docs/quickstart.en.md)**: pick a route by goal — use the website, run the frontend locally, add the BYOK translation service, or search with the Python SDK from an agent.

One corpus, two entrances: 97,155 top-conference papers, searched by people on the web and by agents in code.

## Project branches

The default `main` branch is the sole authority for paper metadata, harvesting, validation, releases, the schema and the Python SDK. The two independent product branches are:

- [`frontend`](https://github.com/Violet2726/ai-conference-papers/tree/frontend): browser-based search, reading, comparison, reading lists and exports; consumes immutable snapshots published by main.
- [`services`](https://github.com/Violet2726/ai-conference-papers/tree/services): independently deployed, optional research services, currently BYOK paper translation; integrates with the frontend through a stable HTTP API.

All three branches have independent commit histories, dependencies, tests, CI and deployments. They collaborate only through main's data snapshots and the services HTTP API; do not routinely merge branches or copy their business code. The [sync-from-main workflow](.github/workflows/sync-from-main.yml) pins one main snapshot, validates each affected consumer, then updates frontend and services independently.

Structured metadata for **main-conference papers** from eleven CCF-A venues in 2023–2026: NeurIPS, ICML, ICLR, CVPR, ICCV, ACL, AAAI, KDD, ACM MM, WWW and SIGIR. JSONL records contain titles, authors, abstracts, topics, tracks, presentation types, landing pages, PDF links, DOIs and OpenReview IDs. Research projects can use them to

- find related work in a field and build reading lists,
- use it as a corpus for bibliometrics, paper recommendation or retrieval experiments,
- load it by venue and year from code.

The bundled `confpapers` tool uses only the Python standard library: search paper titles, abstracts and topics (BM25 ranking with stemming), filter authors, and export BibTeX, CSV or Markdown. It does not search PDF bodies.

## Overview

<!-- stats:begin -->
| Venue | 2023 | 2024 | 2025 | 2026 | Total | With abstract |
|:---|---:|---:|---:|---:|---:|---:|
| NeurIPS | 3,540 | 4,493 | 5,823 | 9,002 | **22,858** | 100.00% |
| ICML | 1,828 | 2,610 | 3,330 | 6,552 | **14,320** | 100.00% |
| ICLR | 1,574 | 2,260 | 3,705 | 5,353 | **12,892** | 100.00% |
| CVPR | 2,353 | 2,716 | 2,871 | 4,042 | **11,982** | 100.00% |
| ICCV | 2,156 | — | 2,701 | — | **4,857** | 100.00% |
| ACL | 1,075 | 940 | 1,699 | 2,296 | **6,010** | 99.97% |
| AAAI | 1,719 | 2,517 | 3,181 | 4,417 | **11,834** | 100.00% |
| KDD | 496 | 562 | 771 | 1,407 | **3,236** | 97.16% |
| ACM MM | 909 | 1,157 | 1,420 | 1,724 | **5,210** | 98.23% |
| WWW | 402 | 428 | 442 | 950 | **2,222** | 88.39% |
| SIGIR | 372 | 301 | 435 | 626 | **1,734** | 99.94% |
| **Total** | **16,424** | **17,984** | **26,378** | **36,369** | **97,155** | 99.54% |

Data updated: 2026-12-06
<!-- stats:end -->

The dash denotes an off-cycle ICCV year. The NeurIPS 2026 data comes from the official public accepted-paper programme, ahead of the proceedings. See the [sources and inclusion rules](#sources-and-scope).

## Quick start

### Command line

Python 3.10+ and nothing else:

```bash
git clone --depth 1 https://github.com/Violet2726/ai-conference-papers.git
cd ai-conference-papers
python -m confpapers search "retrieval augmented generation" -v ACL -y 2024-2026
```

The first search builds an index under `.cache/`. The index is rebuilt automatically when the data changes.

```bash
# all terms must match by default; --any for OR; agent* is a prefix; quoted text is a phrase
python -m confpapers search multi-agent debate -y 2025-2026 -n 50
# filters
python -m confpapers search diffusion --topic "Computer Vision" --presentation oral
python -m confpapers search --author "Yoshua Bengio" -n 0
python -m confpapers search "image retrieval" -v "CVPR,ACM MM,SIGIR" -y 2023-2026
# exports
python -m confpapers search "tool use" agent -v ACL,ICLR -f bib -o refs.bib
python -m confpapers search "in-context learning" -n 100 -f md -o reading-list.md
python -m confpapers search -v NeurIPS -y 2025 --track Datasets -n 0 -f csv -o neurips2025-dnb.csv
# topics with counts, one record, statistics
python -m confpapers topics -v ICML -y 2026
python -m confpapers show iclr-2025-zCxGCdzreM
python -m confpapers stats
```

CLI and browser BibTeX exports use the same key: `p` followed by the paper ID encoded as lowercase UTF-8 hexadecimal. The key depends only on the stable ID, not authors, title, result order or export batch.

`--raw` accepts [SQLite FTS5 query syntax](https://www.sqlite.org/fts5.html#full_text_query_syntax) (`NOT`, `NEAR`, `title: …`).

### Python

```python
import confpapers

papers = confpapers.load("ACM MM", 2025)
subset = confpapers.load(["CVPR", "SIGIR"], "2024-2026")
hits = confpapers.search("long context", venue=["ICML", "NeurIPS"], year=2026, limit=20)
```

Use it from another project as a git submodule or clone with `pip install -e <path>`. With `pip install git+https://github.com/Violet2726/ai-conference-papers.git`, files are downloaded from GitHub on demand and cached in `~/.cache/confpapers`. The manifest cache lasts one day, and each shard is checked against its SHA-256. Files are stored under a directory keyed by the complete manifest content, so one iteration never mixes shards from before and after a manifest update. On a mutable branch, a mismatch refreshes the manifest once and reselects all requested shards; a second mismatch fails clearly. If an expired manifest cannot be refreshed because the network is unavailable, a complete cache with valid checksums remains readable as the latest known snapshot. A 40-character commit SHA in `CONFPAPERS_REF` keeps reads pinned to that immutable revision.

### Raw files

```text
https://raw.githubusercontent.com/Violet2726/ai-conference-papers/main/data/papers/<venue>/<year>.jsonl
<venue> ∈ neurips, icml, iclr, cvpr, iccv, acl, aaai, kdd, acmmm, www, sigir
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
| `venue`, `year` | Venue display name, such as `NeurIPS` or `ACM MM`, and conference year |
| `title`, `authors`, `abstract` | Title, author names in byline order, abstract |
| `track` | ACL `Long` / `Short`; AAAI `Main` or a special track; otherwise `Main`, `Datasets and Benchmarks`, `Evaluations and Datasets`, `Position` |
| `topic` | Research area or session label supplied by the venue |
| `presentation` | `Oral` / `Spotlight` / `Poster` when supported by the source |
| `url`, `pdf_url` | Landing page (official proceedings first) and PDF |
| `doi`, `openreview_id` | Verified DOI and OpenReview forum ID, when available |

Machine-readable schema: [schema/paper.schema.json](schema/paper.schema.json). Per-file counts, field coverage, checksums and source URLs: [data/manifest.json](data/manifest.json).

## Sources and scope

| Venue | Main-conference coverage | Source |
|---|---|---|
| NeurIPS | Main, dataset/evaluation track, position papers | Official proceedings, conference programme and Crossref |
| ICML | Main and position papers | PMLR proceedings and conference programme |
| ICLR | Main | Official accepted-paper programme |
| CVPR, ICCV | Main | CVF Open Access main-conference indexes |
| ACL | Main long and short papers | ACL Anthology |
| AAAI | Technical and special technical tracks | AAAI OJS proceedings and OAI-PMH |
| KDD, ACM MM, WWW, SIGIR | Main research papers | ACM proceedings and public bibliographic metadata |

Each shard's manifest entry lists the source URLs, retrieval date and field coverage. Some sources provide a subset of abstracts, PDF links, DOIs, topics or presentation types. The [source and mapping reference](docs/sources.md) gives the detailed inclusion rules in Chinese.

The ACM MM 2026 snapshot contains 1,648 verifiable published regular papers and 76 papers from other technical tracks. The organizers report 1,703 regular-paper acceptances. OpenAlex supplies some abstracts missing from the ACM sources when the DOI and normalized title both match. AAAI retains previously collected OJS metadata audited against the publisher's proceedings lists and DOI registrations.

## Maintenance

```bash
python -m confpapers build                                # rebuild everything from the sources (cached)
python -m confpapers build -v NeurIPS -y 2026 --refresh   # re-fetch one venue-year
python -m confpapers validate --complete                  # check the data, manifest and edition coverage
```

See [docs/maintenance.md](docs/maintenance.md) (Chinese) and [CHANGELOG.md](CHANGELOG.md).

## License and citation

Code and documentation: [MIT](LICENSE). Paper metadata (titles, author names, abstracts) comes from public conference pages and remains the property of the authors and publishers; the MIT license does not apply to it. It is provided for research and literature search; rights holders may request removal through an issue. Please cite this repository ([CITATION.cff](CITATION.cff)) and the papers you use.
