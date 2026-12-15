# AI Conference Papers

[![CI](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ci.yml/badge.svg)](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/code-MIT-blue.svg)](LICENSE)

中文 | [English](README.en.md)

**[打开网站](https://ai-conference-papers-web.vercel.app/)**（无需注册）· **[快速开始](docs/quickstart.md)**：按目的选路线——直接用网站、本地跑前端、加 BYOK 翻译服务、或用 Python SDK 让 Agent 检索。

同一份语料，两个入口：97,155 篇顶会论文，人用网页查，Agent 用代码查。

## 项目分支

仓库默认分支 `main` 是论文数据、采集校验、发布、Schema 与 Python SDK 的唯一权威来源。正式产品由两个独立分支组成：

- [`frontend`](https://github.com/Violet2726/ai-conference-papers/tree/frontend)：浏览器端检索、阅读、比较、阅读清单与导出；消费 main 发布的不可变数据快照。
- [`services`](https://github.com/Violet2726/ai-conference-papers/tree/services)：独立部署的可选科研服务，目前是 BYOK 论文翻译；通过稳定 API 与前端协作。

三个分支独立提交历史、依赖、测试、CI 与部署。它们只通过 main 的数据快照和 services 的 HTTP API 协作；不要常规合并其他分支或复制其业务代码。数据同步由 main 的 [sync-from-main 工作流](.github/workflows/sync-from-main.yml)固定一个快照，验证受影响的消费者后再分别更新 frontend 与 services。

本仓库收录 2023–2026 年 11 个 CCF-A 类会议的**主会论文**：NeurIPS、ICML、ICLR、CVPR、ICCV、ACL、AAAI、KDD、ACM MM、WWW 和 SIGIR。JSONL 记录包含标题、作者、摘要、研究方向、轨道、报告形式、论文页、PDF 链接、DOI 和 OpenReview ID，可用于：

- 检索某个方向的相关工作，整理 Related Work 和阅读清单；
- 作为文献计量、论文推荐、RAG 检索等研究的语料；
- 在代码里按会议、年份直接加载使用。

自带的 `confpapers` 工具只用 Python 标准库：克隆后即可检索论文元数据与摘要（标题、摘要、研究方向支持 BM25 排序和词干匹配；作者可筛选），并导出 BibTeX、CSV、Markdown。检索不读取论文 PDF 正文。

## 数据概况

<!-- stats:begin -->
| 会议 | 2023 | 2024 | 2025 | 2026 | 合计 | 含摘要 |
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
| **合计** | **16,424** | **17,984** | **26,378** | **36,369** | **97,155** | 99.54% |

数据更新日期：2026-12-06
<!-- stats:end -->

表中的「—」表示该年没有举办 ICCV。NeurIPS 2026 来自会前已公开的官方录用论文日程，正式论文集待发布。各会议的轨道和来源见[收录范围](#收录范围)。

## 快速开始

### 1. 命令行检索

需要 Python 3.10 及以上，不用安装任何依赖。

```bash
git clone --depth 1 https://github.com/Violet2726/ai-conference-papers.git
cd ai-conference-papers
python -m confpapers search "retrieval augmented generation" -v ACL -y 2024-2026
```

首次检索会在 `.cache/` 下自动建立索引，数据文件变化后会自动重建。输出示例：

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
python -m confpapers search "image retrieval" -v "CVPR,ACM MM,SIGIR" -y 2023-2026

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

BibTeX 引用键在 CLI 与网页中一致：`p` 加论文 ID 的 UTF-8 小写十六进制编码。它只依赖稳定 ID，不受作者、标题、结果顺序或导出批次影响。

`--raw` 可直接使用 [SQLite FTS5 查询语法](https://www.sqlite.org/fts5.html#full_text_query_syntax)，例如 `"agent* NOT survey"`、`NEAR(memory agent, 5)`、`title: benchmark`。该索引只覆盖标题、摘要和研究方向，不扫描论文 PDF。`python -m confpapers search -h` 查看全部选项。

### 2. 在 Python 中使用

```python
import confpapers

papers = confpapers.load("ACM MM", 2025)                  # list[dict]，每个 dict 是一条记录
subset = confpapers.load(["CVPR", "SIGIR"], "2024-2026")  # 多个会议、年份区间
paper = confpapers.get("acl-2025-long.1019")

hits = confpapers.search("long context", venue=["ICML", "NeurIPS"], year=2026, limit=20)
for p in hits:
    print(f"{p['score']:.1f}  {p['venue']} {p['year']}  {p['title']}  {p['url']}")
```

在其他项目里引用本数据集，可以任选：

- 作为 git submodule 或直接克隆，然后 `pip install -e <本仓库路径>`；
- 用 `pip install git+https://github.com/Violet2726/ai-conference-papers.git` 安装时，数据从 GitHub 按需下载并缓存到 `~/.cache/confpapers`。清单缓存有效期为一天，分片按清单的 SHA-256 校验。每次读取都把文件放在以完整 manifest 内容标识的不可变快照目录中；一次遍历不会混用清单更新前后的分片。可变分支校验失败时刷新清单一次，并按新快照重新选择全部分片；再次不符会明确失败。清单过期但网络不可用时，若已有完整且校验正确的缓存，可继续读取并使用该最近已知快照。固定 40 位提交 SHA 不会切换到其他版本。已缓存且校验通过的分片可离线读取。

### 3. 直接读取数据文件

每个会议年份一个文件，可单独下载：

```text
https://raw.githubusercontent.com/Violet2726/ai-conference-papers/main/data/papers/<venue>/<year>.jsonl
<venue> ∈ neurips, icml, iclr, cvpr, iccv, acl, aaai, kdd, acmmm, www, sigir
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

每个发布版本（Releases）另附合并好的 `papers.jsonl.gz`、`papers.csv.gz` 和带标题、摘要及研究方向 FTS5 索引的 `papers.sqlite`。

## 数据格式

```text
data/
├── manifest.json        # 每个文件的篇数、字段覆盖数、sha256、来源地址与抓取日期
└── papers/<venue>/<year>.jsonl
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
| `venue`、`year` | 会议显示名（如 `NeurIPS`、`ACM MM`）与举办年份 |
| `title`、`authors`、`abstract` | 标题、作者列表（署名顺序）、摘要 |
| `track` | 轨道：ACL 为 `Long` / `Short`；AAAI 为 `Main` 或专题轨道；其余为 `Main`、`Datasets and Benchmarks`、`Position` 等 |
| `topic` | 会议给出的研究方向或分组，源数据缺失时为 `null` |
| `presentation` | `Oral` / `Spotlight` / `Poster`，源数据缺失时为 `null` |
| `url`、`pdf_url` | 论文页（正式论文集优先）与 PDF |
| `doi`、`openreview_id` | 已确认的 DOI 与 OpenReview forum ID |

完整说明见 [docs/schema.md](docs/schema.md)。

## 收录范围

| 会议 | 收录 | 来源 |
|---|---|---|
| NeurIPS | 主会、数据集与评测轨道、Position Paper Track | 官方论文集、会议日程、Crossref |
| ICML | 主会、Position Paper Track | PMLR 论文集、会议日程 |
| ICLR | 主会 | 官方录用论文日程 |
| CVPR、ICCV | 主会论文 | CVF Open Access 主会目录 |
| ACL | 主会长文、短文 | ACL Anthology |
| AAAI | 技术轨道及正式专题轨道 | AAAI OJS 论文集、OAI-PMH |
| KDD、ACM MM、WWW、SIGIR | 主会研究论文 | 正式 ACM 论文集与公开元数据 |

不收录的类别、去重与字段映射规则见 [docs/sources.md](docs/sources.md)。

## 已知局限

- 摘要、DOI、OpenReview ID、研究方向、报告形式和 PDF 链接的覆盖率取决于各来源。各文件的覆盖数及来源链接见 [manifest](data/manifest.json)。
- 各会议的轨道和方向分类由各自的出版方定义。统计时可用 `python -m confpapers topics --field track` 查看数据中的实际取值。

## 更新数据

```bash
python -m confpapers build                                # 从官方来源重建全部数据（使用下载缓存）
python -m confpapers build -v NeurIPS -y 2026 --refresh   # 重新抓取某个会议年份
python -m confpapers validate --complete                  # 校验数据、manifest 与全部应有届次
```

新增年份、发布快照等流程见 [docs/maintenance.md](docs/maintenance.md)，版本变化见 [CHANGELOG.md](CHANGELOG.md)。

## 许可与引用

- 代码与文档以 [MIT](LICENSE) 许可发布。
- 论文题目、作者、摘要等元数据来自各会议的公开页面，权利归原作者和出版方所有，MIT 许可不适用于这些内容；本仓库仅供学术检索与研究使用。权利人如需删除，请提交 Issue。
- 使用本数据集时请引用本仓库（见 [CITATION.cff](CITATION.cff)），并引用你实际用到的论文。
