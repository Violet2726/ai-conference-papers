# 数据来源与收录规则

数据覆盖 2023–2026 年实际举办的主会。ICCV 隔年举办，这一范围内有 2023、2025 两届。论文已出版时，以正式主会论文集为收录依据。正式论文集尚未发布时，可以收录会议已公开的录用论文清单，并在文档中标明该届的来源状态。

| 会议 | 收录范围 | 名单和补充来源 |
|---|---|---|
| NeurIPS | 主会、数据集与评测轨道、Position Paper Track | [NeurIPS Proceedings](https://proceedings.neurips.cc)、[会议日程](https://neurips.cc/)、Crossref |
| ICML | 主会、Position Paper Track | [PMLR](https://proceedings.mlr.press) v202、v235、v267、v306 和 [会议日程](https://icml.cc/) |
| ICLR | 主会 | [会议日程](https://iclr.cc/)公布的录用论文 |
| CVPR、ICCV | 主会论文 | [CVF Open Access](https://openaccess.thecvf.com/) 主会目录、单篇论文页、Crossref 的 IEEE DOI 记录 |
| ACL | 主会长文和短文卷册 | [ACL Anthology](https://aclanthology.org/) 的 XML 元数据 |
| AAAI | Technical Tracks 及 AI for Social Impact、Safe and Robust AI、AI Alignment 等正式专题轨道 | [AAAI Press 年度目录](https://aaai.org/proceeding/aaai-40-2026/)、[AAAI OJS](https://ojs.aaai.org/index.php/AAAI/issue/archive)、[OAI-PMH](https://ojs.aaai.org/index.php/AAAI/oai) |
| KDD | 主卷中发表的 Research、Applied Data Science 等论文 | [ACM Digital Library](https://dl.acm.org/conference/kdd)、官方目录或论文名单、Crossref |
| ACM MM | 主卷中发表的技术论文 | [ACM Multimedia 历届页面](https://acmmm.org/index_pasteditions.html)、正式论文集、Crossref |
| WWW | The Web Conference 正式主卷的研究论文及主卷中的专题论文 | [ACM SIGWEB](https://sigweb.org/)、正式论文集 |
| SIGIR | 主卷中发表的长文、短文及正式专题论文 | [ACM SIGIR](https://sigir.org/)、正式目录、论文日程、Crossref |

范围以主卷的论文类别划分。Workshop、伴随卷、Findings、Journal Track、Demo、学生或博士研讨会、Tutorial、会议综述和目录前言等项目，根据来源的卷册、栏目或活动类型排除。ACL 的 Findings 与 Industry Track 属于独立卷册。CVPR 2026 Findings 也有单列入口。

## 字段映射和去重

- **ACL** 读取 `long` 和 `short` 卷并跳过移除或撤稿的条目，取用 Anthology 编号、按署名顺序列出的作者、摘要和 DOI。
- **AAAI** 根据 AAAI Press 年度目录选择技术和专题卷册，用 OJS 文章列表定位轨道并排除明确标注撤稿的记录。按 OJS 文章编号匹配 OAI-PMH 的作者、摘要和 DOI。OAI-PMH 按月抓取，接口遇到坏记录时会切分故障窗口并尝试单篇补取。
- **ICML 和已出版的 NeurIPS** 以正式卷册为名单。按论文链接、OpenReview forum ID 或双方唯一的规范化标题关联日程补充字段。NeurIPS DOI 通过该卷的 Crossref 记录匹配。
- **ICLR、ICML、NeurIPS 官方日程** 的论文按 OpenReview forum ID、活动关联和标题归并。仅保留目标轨道的论文活动，同一论文的多场展示取最高报告形式。占位链接不作为 OpenReview ID。
- **CVPR、ICCV** 从 CVF 的 All Papers 目录取得标题、作者、PDF 和论文页，不单独抓取未获许可的摘要。IEEE DOI 通过会议名称及双方唯一的规范化标题匹配。对于能明确匹配的官方报告标签，Highlight 映射为 `Spotlight`。
- **KDD、ACM MM、WWW、SIGIR** 用正式卷册的 DOI 确定出版归属，结合出版方目录、官方论文名单或核实过的卷册页码区间筛选轨道。ACM 在 Crossref 的登记用于补充书目信息，必要时以同卷 DOI 关联 DBLP 书目记录。SIGIR 2026 用会议日程中的同一 DOI 核对报告形式。对应摘要没有进入发行包。

采集器共用文本清理和字段构造。构建阶段与数据校验统一检查分片中的 `id`、DOI、OpenReview ID 和论文页是否重复。不同论文可能恰好同名，校验会提示同名记录。缺失的可选字段记为 `null`，字段定义见 [数据格式](schema.md)。每个分片的来源入口、日期、记录数及字段覆盖见 [届次登记](../sources/editions.json)和发行目录根清单。

## 当前快照的限制

- 截至 2026 年 12 月 4 日，NeurIPS 2026 已在官网公开录用论文日程，正式论文集和该卷 DOI 尚未发布。论文发表版本或轨道归属可能随最终论文集更新。[NeurIPS 2026](https://nips.cc/Conferences/2026)
- CVPR 2026 已在 CVF 发布主会论文。当前 IEEE DOI 查询未返回匹配卷册，其他届次的少量论文也缺少可确认的 DOI。[CVPR 2026 Open Access](https://openaccess.thecvf.com/CVPR2026)
- AAAI 的 OJS 页面在重建时返回人工验证页面。本快照沿用先前的 OJS 作者和链接，用 AAAI Press 目录及 Crossref 复核卷册与 DOI，并根据出版方撤稿声明移除两条记录。[AAAI 2023 撤稿声明](https://ojs.aaai.org/index.php/AAAI/article/download/27728/32777)、[AAAI 2025 撤稿声明](https://ojs.aaai.org/index.php/AAAI/article/download/32924/35079)
- ICLR 2026 官网日程公开了 5,353 篇主会论文。大会报告的录用决定为 5,355 份，快照按可核对的公开条目收录。[ICLR 官方博客](https://blog.iclr.cc/2026/)
- ACM MM 2026 官方统计录用 1,703 篇常规研究论文。当前可核对的出版卷册中有 1,648 篇常规论文和 76 篇专题论文。常规论文区段的页码有缺口，同一编号区间内的 55 个候选 DOI 均未能解析，无法确认相差的 55 篇论文的正式出版记录。[ACM Multimedia 历届统计](https://www.acmmm.org/)、[ACM MM 2026 论文集](https://doi.org/10.1145/3767308)
- ACM Digital Library 的部分卷册页面在采集时限制自动访问，公开书目索引的摘要和 PDF 链接覆盖不一。开放索引的可还原词位不足以证明表达性文本的再分发依据。
- 不同来源公开的元数据字段有差异。可以按 `manifest.json` 中的 `coverage` 查看每届的摘要、报告形式、DOI 等覆盖数。

## 权利说明

项目代码使用 MIT 许可。[字段策略](../sources/policies.json)保留各来源的条款入口，[卷册登记](../sources/volumes.json)固定下载地址、核验日期与原始字节散列。书目定位事实和摘要文本分别决定。当前完整目录是本地候选，任何公开分发还要核对具体来源数据库的集合使用条件。

- 对 ACL 2023–2026 主会长、短文读取 [ACL Anthology](https://aclanthology.org/faq/#copyright) 的正式 XML。对 ICML 2023–2026 读取 [PMLR](https://proceedings.mlr.press/pmlr-license-agreement.html) 正式卷 202、235、267、306 的出版书目。逐条核对官方落地页，冲突时停止，不能靠相似题名补写。
- 对适用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 的摘要保留原署名、题名、来源、年份、许可证和规范化处理记录。本次 20,330 个条目均在相应卷册找到，20,328 条含摘要。文本处理包括清理格式标签、实体和空白。未修改论文观点。不得暗示作者背书。
- [Crossref](https://www.crossref.org/documentation/retrieve-metadata/) 也分别说明书目信息和摘要的不同使用条件。其他来源的摘要在分词前排除。机器翻译、笔记与 PDF 均不在发行目录，外部链接也不证明取得了相关权限。
- 用详情中的证据定位具体条目。如需请求修订，在[项目问题区](https://github.com/Violet2726/ai-conference-papers/issues)提供对应 ID、公开依据与快照指纹。撤回策略见[维护指南](maintenance.md)。
