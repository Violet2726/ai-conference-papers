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

- **ACL** 读取 `long` 和 `short` 卷并跳过移除或撤稿的条目，取用 Anthology 编号、按署名顺序列出的作者、摘要和 DOI。卷册缺少摘要时，按论文链接、标题、论文文件及提取文本的 SHA-256 核实首页。两份摘要分别来自 [ACL 2024](https://aclanthology.org/2024.acl-long.475/) 和 [ACL 2026](https://aclanthology.org/2026.acl-long.1232/)。保留 XML 中数学表达式的边界和段间空格。[卷册登记](../paperdata/sources/volumes.json)记录了对照出版稿核实的金额、百分数和[基准名称](https://aclanthology.org/2024.acl-long.814.pdf)订正。`evidence.publication` 指向采用的卷册或论文。
- **AAAI** 根据 AAAI Press 年度目录选择技术和专题卷册，用 OJS 文章列表定位轨道并排除明确标注撤稿的记录。按 OJS 文章编号匹配 OAI-PMH 的作者、DOI 和采集所需字段。OAI-PMH 按月抓取，接口遇到坏记录时会切分故障窗口并尝试单篇补取。
- **ICLR、ICML 和已出版的 NeurIPS** 以正式卷册为名单。按论文链接、OpenReview forum ID 或双方唯一的规范化标题关联日程补充字段。NeurIPS DOI 通过该卷的 Crossref 记录匹配。遇到作者占位或题名前的数学符号缺失，按会议正式 PDF 首页核实，姓名无法唯一确认时停止构建。
- **ICLR、ICML、NeurIPS 官方日程** 仅保留目标轨道的论文活动。先通过论坛 ID、出版链接及明确的活动关联归并同一论文的多次展示，再取最高报告形式。无链接的活动只在同一轨道内按唯一题名补充，标识冲突、题名歧义或署名不符时停止自动归并。OpenReview 链接与客户端共用身份解析规则。PMLR 正文链接须与卷号及论文编号一致。
- **更名论文** 在上述匹配后仍缺少关联时，可用出版社详情页与日程中双方唯一的摘要核对。保留大小写、正负号、标点与数学符号，只统一已清洗文本的 Unicode 规范形式。还须核对全部作者，允许日程与出版稿调整顺序，最终保留出版稿署名。已有明确关联的论文不会被摘要覆盖。
- **CVPR、ICCV** 以 CVF 主会目录为准。IEEE 登记按卷册、题名、作者比对，必要时交叉检查正式 PDF 首页。作者名单冲突时保留署名并留空 DOI。只有主会论文页明确失效，且会议日程和出版方列出可验证的入口时，才提供对应海报和预印本链接。
- **KDD、ACM MM、WWW、SIGIR** 用正式卷册的 DOI 确定出版归属，结合出版方目录、官方论文名单或核实过的卷册页码区间筛选轨道。ACM 在 Crossref 的登记用于补充书目信息，必要时以同卷 DOI 关联 DBLP 书目记录。[SIGIR 2026 官方日程](https://sigir2026.org/program.html)按 DOI 核对 626 篇论文。51 场有明确主题的口头报告对应 287 篇论文。场次序号和普通海报场不作为研究方向。12 篇同时有口头报告和海报的论文按口头报告收录。

采集器共用文本清理和字段构造。构建阶段与数据校验统一检查分片中的 `id`、DOI、OpenReview ID 和论文页是否重复。不同论文可能恰好同名，校验会提示同名记录。缺失的可选字段记为 `null`，字段定义见 [数据格式](schema.md)。每个分片的来源入口、日期、记录数及字段覆盖见 [届次登记](../paperdata/sources/editions.json)和发行目录根清单。

## 当前快照的限制

- [NeurIPS 2026](https://neurips.cc/Conferences/2026) 按 2026 年 12 月 22 日可查的主会日程收录 9,001 篇。尚未在正式卷册中核实，标为录用。
- [CVPR 2026](https://openaccess.thecvf.com/CVPR2026) 收录 4,042 篇，4,041 篇有可确认的 DOI。根据[大会手册](https://media.eventhosts.cc/Conferences/CVPR2026/CVPR_main_conf_2026_15.pdf)核实了 4,040 篇的报告形式。题名与作者无法同时确认的两篇保留空值。[ICCV 2025 的一篇论文](https://openaccess.thecvf.com/content/ICCV2025/html/Wang_Domain_Generalizable_Portrait_Style_Transfer_ICCV_2025_paper.html)与 [IEEE 的登记](https://api.crossref.org/works/10.1109/iccv51701.2025.01466)题名一致，作者冲突，未采用该 DOI。
- AAAI 的 OJS 页面在重建时返回人工验证页面。本快照沿用先前的 OJS 作者和链接，用 AAAI Press 目录及 Crossref 复核卷册与 DOI，并根据出版方撤稿声明移除两条记录。[AAAI 2023 撤稿声明](https://ojs.aaai.org/index.php/AAAI/article/download/27728/32777)、[AAAI 2025 撤稿声明](https://ojs.aaai.org/index.php/AAAI/article/download/32924/35079)
- ICLR 2023 收录公开日程。2024、2025 和 2026 按[正式论文集](https://proceedings.iclr.cc/)分别收录 2,260、3,703、5,351 篇。日程与出版数量的差异不能直接解释为撤稿。
- ACM MM 2026 [官网统计](https://www.acmmm.org/)录用 1,703 篇常规研究论文。[出版卷册](https://doi.org/10.1145/3767308)可核实 1,648 篇常规论文和 76 篇专题论文。相差的 55 篇缺乏完整出版证据。[会议手册](https://2026.acmmm.org/site/ACMMM2026_Full_Programme.pdf)可核对其中 1,723 篇已收录论文的报告形式。
- ACM Digital Library 的部分卷册页面在采集时限制自动访问，公开书目索引的摘要和 PDF 链接覆盖不一。
- 不同来源公开的元数据字段有差异。可以按 `manifest.json` 中的 `coverage` 查看每届的摘要、报告形式、DOI 等覆盖数。

## 摘要与证据

本次收录 97,035 条摘要。WWW 2026 有 114 篇尚缺可核实的摘要，其中 1 篇因署名分歧无法确认预印本归属。NeurIPS 2026 一条记录在词中截断，仅保留书目和来源。按论文 ID 可从 `evidence.abstract` 核实所用文本的来源、链接和观察日期。

| 来源 | 条数 | 核对方式 |
|---|---:|---|
| [ACL 与 PMLR 卷册](../paperdata/sources/volumes.json) | 20,327 | 论文链接与题名核对，逐处校正卷册中的转义错误 |
| [项目存档](https://github.com/Violet2726/ai-conference-papers/tree/f5fbfbe3daa08740befdc80bea181b82a9ece580/data) | 40,555 | 清单和逐届文件散列，论文 ID、题名、作者与稳定标识 |
| [OpenReview](https://openreview.net/) | 35,170 | 同一论坛编号、录用状态、题名和署名 |
| 出版稿首页 | 30 | PDF 和校阅文本分别校验。修复截断、错贴摘要和丢失的脚注链接 |
| [ACM MM 日程](https://2026.acmmm.org/site/technical-programme.html)与 [SIGIR 日程](https://sigir2026.org/program.html) | 654 | 以出版记录核对日程。SIGIR 采用 623 条日程摘要，另两条空缺和一条截断使用核实过的其他来源 |
| [Semantic Scholar](https://www.semanticscholar.org/) 与 [OpenAlex](https://openalex.org/) | 135 | 本届 DOI 与题名一致，保留单条来源 |
| [arXiv 元数据](https://arxiv.org/) | 164 | 保留版本号，要求题名唯一、署名次序相符且无冲突 DOI |

[WWW 2026 主卷目录](https://publications.hse.ru/pubs/share/direct/1152301113.pdf)的 950 篇论文逐项以 DOI 核对，另有 4 场主题演讲。按出版稿首页核对了[自拍碳足迹研究](https://www.iztok-jr-fister.eu/static/publications/357.pdf)和 [CityVerse](https://ndownloader.figshare.com/files/61572697) 的摘要与署名。[From Token to Item](https://arxiv.org/abs/2603.19693v1) 的 v1 与卷册题名和五位作者顺序一致，摘要明确标注为该版预印本。

2027 年 1 月 2 日复核 WWW 2026 主卷 950 个 DOI，其中 947 个也出现在[大会日程](https://www2026.thewebconf.org/program/full-schedule.html)的主卷链接中。日程含卷外项目，有的报告仅列题名，出版归属和顺序以主卷为准。对照题名和全体署名后，确认 *Causality Enhancement for Cross-Domain Recommendation* 存在版本差异。[主卷目录第 81 页](https://publications.hse.ru/pubs/share/direct/1152301113.pdf#page=81)和日程均将第三作者列为 Yang Chang。[DBLP 条目](https://dblp.org/rec/conf/www/WuWJYH26)和[较早的预印本](https://arxiv.org/abs/2510.14641v1)列为 Lin Jiang。本目录采用主卷署名，保留书目定位与 DOI 未解析记录，不再把该预印本摘要关联到会议论文。

题名排印以出版方登记为依据。[Smaller but Better](https://doi.org/10.1145/3774904.3792073) 在主卷目录第 60 页和 ACM 登记中均无导出时混入的问号。[AC²L-GAD](https://doi.org/10.1145/3774904.3792482) 的 ACM 登记将数字 2 标为上标，与[预印本首页](https://arxiv.org/pdf/2601.21171v1#page=1)一致。这两项订正只更新题名及其证据，原始署名、摘要与论文身份保持不变。

[来源清单](../paperdata/sources/abstracts.json)记录了需核对署名的摘要关联。164 条仅使用预印本的摘要中，10 条在规范化后仍有署名差异。部分差异来自中间名或元数据录入，[预印本首页](https://arxiv.org/pdf/2508.20513v1#page=1)的第二作者与[出版登记](https://doi.org/10.1145/3746027.3755536)均为 Bingxin Mei，预印本元数据为 Binxin Mei。[BLM₁ 的出版登记](https://doi.org/10.1145/3767308.3836215)与 [v1](https://arxiv.org/abs/2510.24161v1) 的第 4 位署名仍不一致。两版题名、机构和其余 17 位署名及顺序支持版本关联，未据此合并作者身份或改动出版署名。

原题名的技术符号参与匹配。规范化空白、可辨识的编码和排版标签，数学表达以原文为准。同一篇有会议摘要和预印本时，单独记录预印本链接，检索不混用两份文本。不同版本的科学结论可能不同。

[订正记录](../paperdata/sources/decisions.json)保留日期和证据。预印本撤回只影响该预印本的关联。会议出版状态须依据独立证据判断。同名作者不会仅因书写一致而自动合并。
