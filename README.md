# AI Conference Papers：ACL · AAAI · ICML · NeurIPS · ICLR

[![CI](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ci.yml/badge.svg)](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/code-MIT-blue.svg)](LICENSE)

中文 | [English](README.en.md)

2023–2026 年 ACL、AAAI、ICML、NeurIPS、ICLR 五个 CCF-A 类会议**主会论文**的结构化数据：标题、作者、摘要、研究方向、轨道、报告形式（Oral / Spotlight / Poster）、论文页与 PDF 链接、DOI、OpenReview ID。数据以 JSONL 文件直接存放在仓库中，供其他科研项目：

- 检索某个方向的相关工作，整理 Related Work 和阅读清单；
- 作为文献计量、论文推荐、RAG 检索等研究的语料；
- 在代码里按会议、年份直接加载使用。

自带的 `confpapers` 工具只用 Python 标准库：克隆后即可全文检索（BM25 排序、词干匹配），并导出 BibTeX、CSV、Markdown。

## 数据概况

<!-- stats:begin -->
| 会议 | 2023 | 2024 | 2025 | 2026 | 合计 | 含摘要 |
|:---|---:|---:|---:|---:|---:|---:|
| ACL | 1,075 | 940 | 1,699 | 2,296 | **6,010** | 100% |
| AAAI | 1,720 | 2,517 | 3,182 | 4,417 | **11,836** | 100% |
| ICML | 1,828 | 2,610 | 3,331 | 6,554 | **14,323** | 100% |
| NeurIPS | 3,540 | 4,494 | 5,824 | 6,125 | **19,983** | 89% |
| ICLR | 1,574 | 2,260 | 3,705 | 5,353 | **12,892** | 100% |
| **合计** | **9,737** | **12,821** | **17,741** | **24,745** | **65,044** | 97% |

数据更新日期：2026-10-30
<!-- stats:end -->

只收录 CCF-A **主会**论文：ACL 不含 Findings、Demo、Workshop；AAAI 不含期刊轨道、学生摘要、Demo 等；ICML / NeurIPS / ICLR 不含 Workshop 和期刊论文报告。详见[收录范围](#收录范围)。

## 快速开始

### 1. 命令行检索

需要 Python 3.10 及以上，不用安装任何依赖。

```bash
git clone --depth 1 https://github.com/Violet2726/ai-conference-papers.git
cd ai-conference-papers
python -m confpapers search "retrieval augmented generation" -v ACL -y 2024-2026
```

首次检索会在 `.cache/` 下自动建立索引（几秒钟），数据文件变化后会自动重建。输出示例：

```text
[1] ClusterRAG: Cluster-Based Collaborative Filtering for Personalized Retrieval-Augmented Generation
    ACL 2026 | Long
    Gibson Nkhata, Uttamasha Anjally Oyshi, Quan Mai, et al. (4 authors)
    https://aclanthology.org/2026.acl-long.940/  (acl-2026-long.940)
```

更多用法：

```bash
# 多个词默认需同时出现；--any 任一出现即可；agent* 为前缀匹配；带空格的引号内容按短语匹配
python -m confpapers search multi-agent debate -y 2025-2026 -n 50

# 按研究方向、轨道、报告形式、作者过滤
python -m confpapers search diffusion --topic "Computer Vision" --presentation oral
python -m confpapers search --author "Yoshua Bengio" -n 0

# 导出：BibTeX / Markdown 阅读清单 / CSV / JSONL
python -m confpapers search "tool use" agent -v ACL,ICLR -f bib -o refs.bib
python -m confpapers search "in-context learning" -n 100 -f md -o reading-list.md

# 不给关键词时按条件导出整个子集（-n 0 表示不限条数）
python -m confpapers search -v NeurIPS -y 2025 --track Datasets -n 0 -f csv -o neurips2025-dnb.csv

# 查看可用的研究方向及篇数；查看单篇详情；数据统计
python -m confpapers topics -v ICML -y 2026
python -m confpapers show iclr-2025-zCxGCdzreM
python -m confpapers stats
```

`--raw` 可直接使用 [SQLite FTS5 查询语法](https://www.sqlite.org/fts5.html#full_text_query_syntax)，例如 `"agent* NOT survey"`、`NEAR(memory agent, 5)`、`title: benchmark`。`python -m confpapers search -h` 查看全部选项。

### 2. 在 Python 中使用

```python
import confpapers

papers = confpapers.load("ICLR", 2025)                   # list[dict]，每个 dict 是一条记录
subset = confpapers.load(["ACL", "AAAI"], "2024-2026")   # 多个会议、年份区间
paper = confpapers.get("acl-2025-long.1019")

hits = confpapers.search("long context", venue=["ICML", "NeurIPS"], year=2026, limit=20)
for p in hits:
    print(f"{p['score']:.1f}  {p['venue']} {p['year']}  {p['title']}  {p['url']}")
```

在其他项目里引用本数据集，可以任选：

- 作为 git submodule 或直接克隆，然后 `pip install -e <本仓库路径>`；
- `pip install git+https://github.com/Violet2726/ai-conference-papers.git`：此时数据不随包安装，首次使用时从 GitHub 按需下载对应文件并缓存到 `~/.cache/confpapers`（可用环境变量 `CONFPAPERS_REF` 固定到某个标签）。

### 3. 直接读取数据文件

每个会议年份一个文件，可单独下载：

```text
https://raw.githubusercontent.com/Violet2726/ai-conference-papers/main/data/papers/<venue>/<year>.jsonl
<venue> ∈ acl, aaai, icml, neurips, iclr
```

```python
import pandas as pd

url = "https://raw.githubusercontent.com/Violet2726/ai-conference-papers/main/data/papers/iclr/2025.jsonl"
df = pd.read_json(url, lines=True)
```

```sql
-- DuckDB，在仓库目录下执行
SELECT venue, year, count(*) AS papers
FROM read_json_auto('data/papers/*/*.jsonl')
GROUP BY ALL ORDER BY ALL;
```

```bash
# jq：ACL 2025 标题含 agent 的论文
jq -r 'select(.title | test("agent"; "i")) | .title' data/papers/acl/2025.jsonl
```

每个发布版本（Releases）另附合并好的 `papers.jsonl.gz`、`papers.csv.gz` 和带全文索引的 `papers.sqlite`。

## 数据格式

```text
data/
├── manifest.json        # 每个文件的篇数、字段覆盖数、sha256、来源地址与抓取日期
└── papers/
    ├── acl/2023.jsonl … 2026.jsonl
    ├── aaai/  ├── icml/  ├── neurips/  └── iclr/
schema/paper.schema.json # 单条记录的 JSON Schema
```

每行一条记录，字段顺序固定，缺失值为 `null`：

```json
{"id": "iclr-2025-zCxGCdzreM", "venue": "ICLR", "year": 2025,
 "title": "Kinetix: Investigating the Training of General Agents through Open-Ended Physics-Based Control Tasks",
 "authors": ["Michael Matthews", "Michael Beukman", "Chris Lu", "Jakob Foerster"],
 "abstract": "While large models trained with self-supervised learning on offline datasets have shown …",
 "track": "Main", "topic": "Reinforcement Learning->Deep RL", "presentation": "Oral",
 "url": "https://openreview.net/forum?id=zCxGCdzreM", "pdf_url": "https://openreview.net/pdf?id=zCxGCdzreM",
 "doi": null, "openreview_id": "zCxGCdzreM"}
```

| 字段 | 说明 |
|---|---|
| `id` | 稳定唯一 ID：`<会议>-<年份>-<来源 ID>`，如 `acl-2025-long.1019`、`aaai-2025-33519`、`iclr-2025-zCxGCdzreM` |
| `venue`、`year` | 会议（`ACL`、`AAAI`、`ICML`、`NeurIPS`、`ICLR`）与年份 |
| `title`、`authors`、`abstract` | 标题、作者列表（署名顺序）、摘要 |
| `track` | 轨道：ACL 为 `Long` / `Short`；AAAI 为 `Main` 或专题轨道；其余为 `Main`、`Datasets and Benchmarks`、`Position` 等 |
| `topic` | 会议给出的研究方向，如 `Deep Learning->Large Language Models`（ICLR / ICML / NeurIPS）、`Computer Vision`（AAAI）；ACL 无 |
| `presentation` | `Oral` / `Spotlight` / `Poster`（ICLR / ICML / NeurIPS） |
| `url`、`pdf_url` | 论文页（正式论文集优先）与 PDF |
| `doi`、`openreview_id` | DOI（ACL、AAAI）；OpenReview forum ID |

完整说明见 [docs/schema.md](docs/schema.md)。

## 收录范围

| 会议 | 收录 | 来源 |
|---|---|---|
| ACL | 主会 Long、Short | ACL Anthology 元数据 |
| AAAI | 全部技术轨道，及 AI for Social Impact、Safe and Robust AI、AI Alignment 等专题轨道 | AAAI OJS 论文集 + OAI-PMH |
| ICML | 主会、Position Paper Track | icml.cc 官方日程 + PMLR 论文集 |
| NeurIPS | 主会、Datasets and Benchmarks（2026 年为 Evaluations and Datasets）、Position Paper Track | neurips.cc 官方日程 |
| ICLR | 主会 | iclr.cc 官方日程 |

不收录的类别、去重与字段映射规则见 [docs/sources.md](docs/sources.md)。

## 已知局限

- NeurIPS 2026 将于 2026 年 12 月召开，数据来自官网仍在更新的已录用论文日程：约 36% 的论文暂缺摘要，论文集出版后链接可能变化，届时重建即可更新。
- ACL 与 ICML 2023 没有研究方向（`topic`）；各会议、各年份的方向分类体系不同。
- ICML 2023–2024 官网日程没有 OpenReview 链接，这两年的 `openreview_id` 为空。
- 本数据适合检索和筛选；正式引用或统计前，请到论文页核对书目信息与录用类别。

## 更新数据

```bash
python -m confpapers build                                # 从官方来源重建全部数据（使用下载缓存）
python -m confpapers build -v NeurIPS -y 2026 --refresh   # 重新抓取某个会议年份
python -m confpapers validate                             # 校验数据与 manifest
```

新增年份、发布快照等流程见 [docs/maintenance.md](docs/maintenance.md)，版本变化见 [CHANGELOG.md](CHANGELOG.md)。

## 许可与引用

- 代码与文档以 [MIT](LICENSE) 许可发布。
- 论文题目、作者、摘要等元数据来自各会议的公开页面，权利归原作者和出版方所有，MIT 许可不适用于这些内容；本仓库仅供学术检索与研究使用。权利人如需删除，请提交 Issue。
- 使用本数据集时请引用本仓库（见 [CITATION.cff](CITATION.cff)），并引用你实际用到的论文。
