# 数据来源与处理规则

## 收录范围

只收录五个 CCF-A 会议**主会论文集**中的论文。判断依据是论文是否出现在该会议正式论文集的主会卷册或主会轨道中：

| 会议 | 收录 | 不收录 |
|---|---|---|
| ACL | 主会 Long Papers、Short Papers | Findings of ACL、System Demonstrations、Student Research Workshop、Industry Track、Tutorials、各 Workshop |
| AAAI | 全部技术轨道（Technical Tracks）；专题轨道 AI for Social Impact、Safe and Robust AI / Safe, Robust and Responsible AI、AI Alignment | Journal Track、Senior Member Presentation（Blue/Bridge/Summary Sky）、New Faculty Highlights、Student Abstracts、Demonstrations、IAAI / EAAI 卷册 |
| ICML | 主会、Position Paper Track | Workshop；在会上报告的 TMLR、JMLR、Annals of Statistics 等期刊论文 |
| NeurIPS | 主会、Datasets and Benchmarks Track（2026 年更名为 Evaluations and Datasets Track）、Position Paper Track | Workshop、期刊论文报告、ML Reproducibility Challenge、其他会场活动 |
| ICLR | 主会 | Blogpost Track、期刊论文报告、Workshop |

年份为 2023–2026。正式引用或用于评价统计前，请到论文页核对类别与书目信息。

## 来源

各文件的具体来源地址和抓取日期记录在 `data/manifest.json` 的 `sources`、`retrieved` 字段。

| 会议 | 来源 | 提供的内容 |
|---|---|---|
| ACL | [ACL Anthology](https://aclanthology.org) 在 GitHub 上的元数据 `data/xml/<year>.acl.xml` | 标题、作者、摘要、DOI、Anthology 编号 |
| AAAI | [AAAI OJS 论文集](https://ojs.aaai.org/index.php/AAAI/issue/archive)各期页面 + 同站 [OAI-PMH 接口](https://ojs.aaai.org/index.php/AAAI/oai) | 期页面：论文列表、所在轨道、PDF；OAI-PMH：摘要、DOI、结构化作者名 |
| ICLR / ICML / NeurIPS | 会议官网日程数据 `https://<venue>.cc/static/virtual/data/<venue>-<year>-orals-posters.json`；摘要不在日程中时另取 `<venue>-<year>-abstracts.json` | 标题、作者、摘要、研究方向、录用决定、OpenReview / 论文集链接 |
| ICML | [PMLR](https://proceedings.mlr.press) 各卷目录（2023 v202、2024 v235、2025 v267、2026 v306） | 正式标题、论文页、PDF 链接、OpenReview ID |
| NeurIPS | [Crossref Works](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) 的 NeurIPS 论文集卷册元数据 | 已注册的 DOI |

## 处理规则

**文本清理**：解码 HTML 实体，去掉常见格式标签（`<em>`、`<p>` 等；不影响 `$a<b$` 这类公式），把连续空白（含换行）合并为一个空格。ACL XML 中的 `<fixed-case>` 等标记只保留文本。

**ACL**：读取 `long` 与 `short` 卷，跳过被移除或撤稿的条目。链接按 Anthology 编号生成。

**AAAI**：从期刊归档页找出 AAAI-23 至 AAAI-26 的 Technical Tracks 各期，逐期解析论文与所在栏目（section）。栏目名映射为 `track` 和 `topic`：`AAAI Technical Track on Computer Vision VIII` → `Main` + `Computer Vision`；专题轨道（含 2024–2025 年以 "Technical Track on … Track" 命名的 AI for Social Impact 等）→ 专题名 + `null`。摘要、DOI 和作者名来自 OAI-PMH 中同一文章编号的记录；作者名由 "姓, 名" 改为 "名 姓"。OAI-PMH 按月分时间窗口抓取；OJS 遇到个别无法输出的记录时整页返回 HTTP 500，此时把该窗口逐级切分，将坏记录隔离在 30 秒以内的小窗口中跳过，其余文章再逐篇用 GetRecord 补取。PDF 链接为期页面上标为 PDF 的附件（不含 Video/Slides 等附件）。

**ICLR / ICML / NeurIPS**：

1. 只保留类型为 Poster / Oral / Spotlight 的活动，并按其导入来源（OpenReview group）判定轨道：`<Venue>.cc/<year>/Conference` 为主会，`Datasets_and_Benchmarks`、`Evaluations_and_Datasets`、`Position_Paper_Track` 为对应轨道；其余来源（期刊、博客、Workshop 等）丢弃。
2. 同一篇论文常有多个活动（Oral 与 Poster；NeurIPS 2025 墨西哥城分会场、NeurIPS 2026 悉尼/亚特兰大/巴黎多会场的重复展示）。先按 OpenReview ID 合并；没有 ID 的活动按 `related_events_ids`（Oral 活动指向对应的 Poster，论文改名后仍有效）并入，再按规范化标题并入。ICLR 2025/2026 与 NeurIPS 2025 的 Oral 活动带有 `forum?id=2025-Oral--…` 形式的占位链接，不视为 OpenReview ID，也不会作为论文链接。
3. 标题和作者优先取自 Poster 活动。有多个活动标题时，优先采用与 PMLR 正式标题匹配的活动标题。摘要、研究方向取第一个非空值，报告形式取最高一级。
4. ICML 按 OpenReview ID、PMLR 链接或唯一的规范化标题匹配论文集，使用 PMLR 目录的论文页和 PDF 链接，并补充目录中的 OpenReview ID。ICML 2024 的 PMLR 标题以 `Position:` 开头的论文归入 `Position`。其余论文优先使用日程中的 NeurIPS 论文集链接，其次使用 OpenReview 和会议官网论文页。
5. NeurIPS 按论文集卷册查询 Crossref，在会议记录和 Crossref 记录中以唯一的规范化标题匹配 DOI。

**ID 与排序**：见 [schema.md](schema.md)。每个文件按标题、ID 排序；同一会议年份内 ID 不重复。

## 已知局限

- **NeurIPS**：2026 年记录来自已录用论文日程，部分论文缺少研究方向，Crossref 暂无该卷 DOI。日程缺少的 OpenReview ID 记为 `null`。
- **ACL**：Anthology 结构化元数据中缺少的摘要和 DOI 记为 `null`。
- **AAAI**：摘要、作者名和 DOI 使用 OJS 元数据。
- **研究方向**：各会议、各年份的分类体系不同，跨会议比较时请先查看 `python -m confpapers topics` 的实际取值。
- 去重依赖 OpenReview ID 和标题，极少数改名且无 ID 的论文可能仍有重复。发现问题欢迎提交 Issue。

## 权利说明

本仓库代码以 MIT 许可发布。论文题目、作者、摘要等元数据来自各会议的公开页面和接口，权利归原作者及出版方所有（例如 ACL Anthology 中 2016 年及以后的资料采用 CC BY 4.0 许可；AAAI 论文版权归 AAAI 所有）。本仓库整理这些元数据仅用于学术检索与研究；MIT 许可不适用于这些第三方内容。若权利人希望删除相关内容，请提交 Issue。
