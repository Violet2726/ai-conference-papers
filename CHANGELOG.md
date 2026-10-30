# Changelog

## 2026.10.0 — 2026-10-30

项目由 "LLM Agent Literature"（LLM / Agent 方向文献目录）重构为通用的会议论文数据仓库。

### 数据

- 目录改为 `data/papers/<venue>/<year>.jsonl`，新增 `data/manifest.json`（篇数、字段覆盖、sha256、来源与抓取日期）和 `schema/paper.schema.json`。
- 记录格式：新增稳定唯一的 `id`；`authors` 由逗号拼接的字符串改为列表；新增 `topic`（研究方向）、`presentation`（Oral / Spotlight / Poster）、`pdf_url`、`doi`、`openreview_id`；`conference` 改名为 `venue`（`NEURIPS` 改为 `NeurIPS`）；去掉 `decision`、`source`，来源记录在 manifest 中；缺失值统一为 `null`。
- 收录范围限定为 CCF-A 主会论文；ACL 在 Long Papers 之外补充主会 Short Papers。
- AAAI 通过 OAI-PMH 补齐摘要和 DOI，作者名改为结构化来源。
- ICML 2023–2026 链接到 PMLR 正式论文集页面与 PDF。
- 修正 ICLR 2025/2026、NeurIPS 2025 Oral 活动的占位 OpenReview 链接；论文改名导致 Oral 与 Poster 标题不同的重复记录按 OpenReview ID 或关联活动合并（ICML 2026 去掉 15 条，ICLR 2025 去掉 3 条）。
- NeurIPS 2026 改用 2026-10-30 的最新官网日程（5,795 → 6,125 篇）。

### 工具

- 新增零依赖 Python 包 `confpapers`：数据加载（仓库外使用时自动从 GitHub 下载）、SQLite FTS5 全文检索（BM25、词干匹配、按会议/年份/轨道/方向/作者/报告形式过滤）、text / jsonl / json / csv / md / bib 输出、`topics`、`show`、`stats`、`validate`、`bundle`。
- 数据重建流水线改为 `python -m confpapers build`：下载缓存、断点续传、逐条校验，并自动更新 manifest 与 README 统计表。
- 新增测试与 GitHub Actions（校验 + 测试；推送标签时发布数据快照）。
- 移除 `search.py`、旧脚本和 LLM / Agent 专题检索报告（`reports/`）。
