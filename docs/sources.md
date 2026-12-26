# 数据来源与收录规则

数据覆盖 2023–2026 年实际举办的主会。ICCV 隔年举办，这一范围内有 2023、2025 两届。论文已出版时，以正式主会论文集为收录依据。正式论文集尚未发布时，可以收录会议已公开的录用论文清单，并在文档中标明该届的来源状态。

| 会议 | 收录范围 | 名单和补充来源 |
|---|---|---|
| NeurIPS | 主会、数据集与评测轨道、Position Paper Track | [NeurIPS Proceedings](https://proceedings.neurips.cc)、[会议日程](https://neurips.cc/)、Crossref |
| ICML | 主会、Position Paper Track | [PMLR](https://proceedings.mlr.press) v202、v235、v267、v306 和 [会议日程](https://icml.cc/) |
| ICLR | 主会 | [正式论文集](https://proceedings.iclr.cc/)和[会议日程](https://iclr.cc/) |
| CVPR、ICCV | 主会论文 | [CVF Open Access](https://openaccess.thecvf.com/) 主会目录、单篇论文页、Crossref 的 IEEE DOI 记录 |
| ACL | 主会长文和短文卷册 | [ACL Anthology](https://aclanthology.org/) 的 XML 和正式论文首页 |
| AAAI | Technical Tracks 及 AI for Social Impact、Safe and Robust AI、AI Alignment 等正式专题轨道 | [AAAI Press 年度目录](https://aaai.org/proceeding/aaai-40-2026/)、[AAAI OJS](https://ojs.aaai.org/index.php/AAAI/issue/archive)、[OAI-PMH](https://ojs.aaai.org/index.php/AAAI/oai) |
| KDD | 主卷中发表的 Research、Applied Data Science 等论文 | [ACM Digital Library](https://dl.acm.org/conference/kdd)、官方目录或论文名单、Crossref |
| ACM MM | 主卷中发表的技术论文 | [ACM Multimedia 历届页面](https://acmmm.org/index_pasteditions.html)、正式论文集、Crossref |
| WWW | The Web Conference 正式主卷的研究论文及主卷中的专题论文 | [ACM SIGWEB](https://sigweb.org/)、正式论文集 |
| SIGIR | 主卷中发表的长文、短文及正式专题论文 | [ACM SIGIR](https://sigir.org/)、正式目录、论文日程、Crossref |

范围以主卷的论文类别划分。Workshop、伴随卷、Findings、Journal Track、Demo、学生或博士研讨会、Tutorial、会议综述和目录前言等项目，根据来源的卷册、栏目或活动类型排除。ACL 的 Findings 与 Industry Track 属于独立卷册。CVPR 2026 Findings 也有单列入口。

## 字段映射和去重

- **ACL** 读取 `long` 和 `short` 卷并跳过移除或撤稿的条目，取用 Anthology 编号、按署名顺序列出的作者、摘要和 DOI。卷册缺少摘要时，按论文链接、标题、论文文件及提取文本的 SHA-256 核实首页。两份摘要分别来自 [ACL 2024](https://aclanthology.org/2024.acl-long.475/) 和 [ACL 2026](https://aclanthology.org/2026.acl-long.1232/)。记录的 publication 字段给出实际采用的来源。
- **AAAI** 根据 AAAI Press 年度目录选择技术和专题卷册，用 OJS 文章列表定位轨道并排除明确标注撤稿的记录。按 OJS 文章编号匹配 OAI-PMH 的作者、DOI 和采集所需字段。OAI-PMH 按月抓取，接口遇到坏记录时会切分故障窗口并尝试单篇补取。
- **ICLR、ICML 和已出版的 NeurIPS** 以正式卷册为名单。按论文链接、OpenReview forum ID 或双方唯一的规范化标题关联日程补充字段。NeurIPS DOI 通过该卷的 Crossref 记录匹配。遇到作者占位或题名前的数学符号缺失，按会议正式 PDF 首页核实，姓名无法唯一确认时停止构建。
- **ICLR、ICML、NeurIPS 官方日程** 的论文按 OpenReview forum ID、活动关联和标题归并。仅保留目标轨道的论文活动，同一论文的多场展示取最高报告形式。占位链接不作为 OpenReview ID。
- **CVPR、ICCV** 以 CVF 主会目录为准。IEEE 登记按卷册、题名、作者比对，必要时交叉检查正式 PDF 首页。作者名单冲突时保留署名并留空 DOI。只有主会论文页明确失效，且会议日程和出版方列出可验证的入口时，才提供对应海报和预印本链接。
- **KDD、ACM MM、WWW、SIGIR** 用正式卷册的 DOI 确定出版归属，结合出版方目录、官方论文名单或核实过的卷册页码区间筛选轨道。ACM 在 Crossref 的登记用于补充书目信息，必要时以同卷 DOI 关联 DBLP 书目记录。SIGIR 2026 用会议日程中的同一 DOI 核对报告形式。报告形式只取正式日程证据。口头报告同时展示海报时记为口头报告。

采集器共用文本清理和字段构造。构建阶段与数据校验统一检查分片中的 `id`、DOI、OpenReview ID 和论文页是否重复。不同论文可能恰好同名，校验会提示同名记录。缺失的可选字段记为 `null`，字段定义见 [数据格式](schema.md)。每个分片的来源入口、日期、记录数及字段覆盖见 [届次登记](../sources/editions.json)和发行目录根清单。

## 当前快照的限制

- [NeurIPS 2026](https://neurips.cc/Conferences/2026) 按 2026 年 12 月 22 日可查的主会日程收录 9,001 篇。尚未在正式卷册中核实，标为录用。
- [CVPR 2026](https://openaccess.thecvf.com/CVPR2026) 收录 4,042 篇，4,041 篇有可确认的 DOI。根据[大会手册](https://media.eventhosts.cc/Conferences/CVPR2026/CVPR_main_conf_2026_15.pdf)核实了 4,040 篇的报告形式。题名与作者无法同时确认的两篇保留空值。[ICCV 2025 的一篇论文](https://openaccess.thecvf.com/content/ICCV2025/html/Wang_Domain_Generalizable_Portrait_Style_Transfer_ICCV_2025_paper.html)与 [IEEE 的登记](https://api.crossref.org/works/10.1109/iccv51701.2025.01466)题名一致，作者冲突，未采用该 DOI。
- AAAI 的 OJS 页面在重建时返回人工验证页面。本快照沿用先前的 OJS 作者和链接，用 AAAI Press 目录及 Crossref 复核卷册与 DOI，并根据出版方撤稿声明移除两条记录。[AAAI 2023 撤稿声明](https://ojs.aaai.org/index.php/AAAI/article/download/27728/32777)、[AAAI 2025 撤稿声明](https://ojs.aaai.org/index.php/AAAI/article/download/32924/35079)
- ICLR 2023 收录公开日程。2024、2025 和 2026 按[正式论文集](https://proceedings.iclr.cc/)分别收录 2,260、3,703、5,351 篇。日程与出版数量的差异不能直接解释为撤稿。
- ACM MM 2026 [官网统计](https://www.acmmm.org/)录用 1,703 篇常规研究论文。[出版卷册](https://doi.org/10.1145/3767308)可核实 1,648 篇常规论文和 76 篇专题论文。相差的 55 篇缺乏完整出版证据。[会议手册](https://2026.acmmm.org/site/ACMMM2026_Full_Programme.pdf)可核对其中 1,723 篇已收录论文的报告形式。
- ACM Digital Library 的部分卷册页面在采集时限制自动访问，公开书目索引的摘要和 PDF 链接覆盖不一。开放索引的可还原词位不足以证明表达性文本的再分发依据。
- 不同来源公开的元数据字段有差异。可以按 `manifest.json` 中的 `coverage` 查看每届的摘要、报告形式、DOI 等覆盖数。

## 摘要与证据

本次收录 83,028 条摘要。每条采用一个可核验来源。原文分发取决于来源条款、匹配证据和个别限制。[字段策略](../sources/policies.json)与[输入登记](../sources/abstracts.json)随源码维护。

| 来源 | 条数 | 准入依据 |
|---|---:|---|
| ACL 与 PMLR | 20,330 | [出版卷](../sources/volumes.json)及两份经核验的首页，CC BY 4.0 |
| OpenReview | 35,167 | [公开论文元数据](https://openreview.net/legal/terms)，同一 forum、标题和署名证据。限已录用记录 |
| ACM | 3,964 | 同一 DOI、出版题名和作者顺序，且正式版登记的 CC BY 4.0 已生效。仅凭 [Crossref 收录](https://www.crossref.org/documentation/retrieve-metadata/rest-api/rest-api-metadata-license-information)不授予摘要许可 |
| arXiv | 23,567 | [元数据许可](https://info.arxiv.org/help/license/index.html#metadata-license)下的[摘要字段](https://info.arxiv.org/help/prep.html)。按唯一题名、作者顺序及可用 DOI 核对。排除冲突、多个匹配版本来源和撤回信号，注明所用预印本版本 |

OpenReview 和 arXiv 的 CC0 依据仅用于元数据。以正式版为准查证论文结论。保留数学标记，规范化空白和字符编码。无权或未能确认的文字不进入详情、倒排词位、摘要命中片段或导出。详见[署名与使用](data-disclaimer.md)。

[个别决定](../sources/decisions.json)记录署名订正和被暂停的摘要。相同姓名可能属于不同作者，不能按名字去重。预印本撤回不会自动改变会议记录。对 240 个复查时返回 404 的 ACM DOI，按同卷、同 DOI 和规范化题名核对了 [DBLP 书目](https://dblp.org/faq/Under%2Bwhat%2Blicense%2Bis%2Bthe%2Bdata%2Bfrom%2Bdblp%2Breleased.html)，保留出版标识，提供[逐条书目入口](../sources/unresolved-dois.json)与核验日期。解析状态可能随后变化。
