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
- **AAAI** 根据 AAAI Press 年度目录选择技术和专题卷册，用 OJS 文章列表定位轨道并排除明确标注撤稿的记录。按 OJS 文章编号匹配 OAI-PMH 的作者、摘要和 DOI。OAI-PMH 按月抓取，接口遇到坏记录时会切分故障窗口并尝试单篇补取。
- **ICLR、ICML 和已出版的 NeurIPS** 以正式卷册为名单。按论文链接、OpenReview forum ID 或双方唯一的规范化标题关联日程补充字段。NeurIPS DOI 通过该卷的 Crossref 记录匹配。遇到作者占位或题名前的数学符号缺失，按会议正式 PDF 首页核实，姓名无法唯一确认时停止构建。
- **ICLR、ICML、NeurIPS 官方日程** 的论文按 OpenReview forum ID、活动关联和标题归并。仅保留目标轨道的论文活动，同一论文的多场展示取最高报告形式。占位链接不作为 OpenReview ID。
- **CVPR、ICCV** 以 CVF 主会目录为准。IEEE 登记按卷册、题名、作者比对，必要时交叉检查正式 PDF 首页。作者名单冲突时保留署名并留空 DOI。只有主会论文页明确失效，且会议日程和出版方列出可验证的入口时，才提供对应海报和预印本链接。
- **KDD、ACM MM、WWW、SIGIR** 用正式卷册的 DOI 确定出版归属，结合出版方目录、官方论文名单或核实过的卷册页码区间筛选轨道。ACM 在 Crossref 的登记用于补充书目信息，必要时以同卷 DOI 关联 DBLP 书目记录。SIGIR 2026 用会议日程中的同一 DOI 核对报告形式。对应摘要没有进入发行包。报告形式只取正式日程证据。口头报告同时展示海报时记为口头报告。

采集器共用文本清理和字段构造。构建阶段与数据校验统一检查分片中的 `id`、DOI、OpenReview ID 和论文页是否重复。不同论文可能恰好同名，校验会提示同名记录。缺失的可选字段记为 `null`，字段定义见 [数据格式](schema.md)。每个分片的来源入口、日期、记录数及字段覆盖见 [届次登记](../sources/editions.json)和发行目录根清单。

## 当前快照的限制

- [NeurIPS 2026](https://neurips.cc/Conferences/2026) 按 2026 年 12 月 22 日可查的主会日程收录 9,001 篇。尚未在正式卷册中核实，标为录用。
- [CVPR 2026](https://openaccess.thecvf.com/CVPR2026) 收录 4,042 篇，4,041 篇有可确认的 DOI。根据[大会手册](https://media.eventhosts.cc/Conferences/CVPR2026/CVPR_main_conf_2026_15.pdf)核实了 4,040 篇的报告形式。题名与作者无法同时确认的两篇保留空值。[ICCV 2025 的一篇论文](https://openaccess.thecvf.com/content/ICCV2025/html/Wang_Domain_Generalizable_Portrait_Style_Transfer_ICCV_2025_paper.html)与 [IEEE 的登记](https://api.crossref.org/works/10.1109/iccv51701.2025.01466)题名一致，作者冲突，未采用该 DOI。
- AAAI 的 OJS 页面在重建时返回人工验证页面。本快照沿用先前的 OJS 作者和链接，用 AAAI Press 目录及 Crossref 复核卷册与 DOI，并根据出版方撤稿声明移除两条记录。[AAAI 2023 撤稿声明](https://ojs.aaai.org/index.php/AAAI/article/download/27728/32777)、[AAAI 2025 撤稿声明](https://ojs.aaai.org/index.php/AAAI/article/download/32924/35079)
- ICLR 2023 收录公开日程。2024、2025 和 2026 按[正式论文集](https://proceedings.iclr.cc/)分别收录 2,260、3,703、5,351 篇。日程与出版数量的差异不能直接解释为撤稿。
- ACM MM 2026 [官网统计](https://www.acmmm.org/)录用 1,703 篇常规研究论文。[出版卷册](https://doi.org/10.1145/3767308)可核实 1,648 篇常规论文和 76 篇专题论文。相差的 55 篇缺乏完整出版证据。[会议手册](https://2026.acmmm.org/site/ACMMM2026_Full_Programme.pdf)可核对其中 1,723 篇已收录论文的报告形式。
- ACM Digital Library 的部分卷册页面在采集时限制自动访问，公开书目索引的摘要和 PDF 链接覆盖不一。开放索引的可还原词位不足以证明表达性文本的再分发依据。
- 不同来源公开的元数据字段有差异。可以按 `manifest.json` 中的 `coverage` 查看每届的摘要、报告形式、DOI 等覆盖数。

## 权利说明

项目代码使用 MIT 许可。[字段策略](../sources/policies.json)保留各来源的条款入口，[卷册登记](../sources/volumes.json)固定下载地址、核验日期与原始字节散列。书目定位事实和摘要文本分别决定。来源数据库各自的使用条件仍然适用。自动审计只检查候选与输入的差异，不为外部内容授予许可。

- 对 ACL 2023–2026 主会长、短文读取 [ACL Anthology](https://aclanthology.org/faq/#copyright) 的正式 XML。对 ICML 2023–2026 读取 [PMLR](https://proceedings.mlr.press/pmlr-license-agreement.html) 正式卷 202、235、267、306 的出版书目。逐条核对官方落地页，冲突时停止，不能靠相似题名补写。
- 对适用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 的摘要保留原署名、题名、来源、年份、许可证和规范化处理记录。本次 20,330 个条目均在相应卷册找到，20,330 条含摘要。另有 76,376 条历史来源摘要按 educational 标记恢复，444 条仍只提供原始来源链接。文本处理包括清理格式标签、实体和空白。未修改论文观点。不得暗示作者背书。
- [Crossref](https://www.crossref.org/documentation/retrieve-metadata/) 也分别说明书目信息和摘要的不同使用条件。其他来源的摘要在分词前排除。机器翻译、笔记与 PDF 均不在发行目录，外部链接也不证明取得了相关权限。
- 用详情中的证据定位具体条目。如需请求修订，在[项目问题区](https://github.com/Violet2726/ai-conference-papers/issues)提供对应 ID、公开依据与快照指纹。撤回策略见[维护指南](maintenance.md)。 仍无可靠摘要的 444 条记录逐条列在 [sources/abstract-gaps.json](../sources/abstract-gaps.json)，每条保留 ID、标题、年份、来源链接和缺失原因。

## 数据免责声明

完整使用边界见 [数据免责声明](data-disclaimer.md)。本项目只供学习、研究、教学和软件测试使用，educational 摘要不构成独立许可证。

## data-2026.12.23 的收录边界

该版固定清单 SHA-256 为 `765fee216c9d1e802e3b69205b6252749f39498e612f6f159630708f16a45471`。42 届中逐条核对了署名、来源、摘要字段决策与许可标记。与此前公开目录 `04460ca` 对照，97,149 个 ID 沿用，移除 6 个旧 ID，新增 1 个。相同 ID 的字段可随原站订正更新。

| 来源 | 记录数 | 可检索内容 |
|---|---:|---|
| ACL Anthology 主会 | 6,010 | 书目和标记为 CC BY 4.0 的摘要 |
| PMLR 的 ICML 正式卷 | 14,320 | 书目和标记为 CC BY 4.0 的摘要 |
| 其余九个会议 | 76,820 | 书目事实、分类与来源链接，76,376 条恢复为 educational 摘要，444 条仅保留链接 |

分发内容不含论文全文、来源网站的原始数据库、用户笔记或翻译任务。对 ACL、ICML 的摘录，请按记录中存储的原始署名、题名、卷册和年份引用论文，并附论文落地页、许可链接及修改说明。项目代码许可不覆盖这些材料。核对书目与摘要的区别可参阅 [Crossref 的元数据说明](https://www.crossref.org/services/metadata-retrieval/)。
