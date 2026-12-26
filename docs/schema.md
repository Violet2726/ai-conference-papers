# Contract 3 · 目录和查询

可执行定义见 [contracts](../contracts)。采集器的 13 字段私有输入只用于维护。公开的逻辑记录固定为 16 字段。使用者只需要一个 SDK 和一个有可信根指纹的发行目录。

## 数据与证据

- 必需的书目信息为 `id, title, venue, year, track, authors, url`。会议年和展示名按登记表给出。署名原序保留，同名不合并。同一研究的不同版本可有独立条目。
- `abstract, topic, presentation, doi, openreview_id, pdf_url` 可空。省略表示没有请求，null 表示本次不可用。`evidence.missing` 区分未提供、存在歧义和未能核实。仅请求摘要也会附带缺失原因。
- `status` 为 accepted、published、withdrawn 或 retracted。录用日程不等于正式卷册。被确认撤回或撤稿的记录默认隐藏，精确解析仍保留状态。`relations` 只记录有来源的方向关系。
- `evidence` 记录书目来源、出版物、观察日期、订正与缺失原因。`doi_unresolved_on` 表示当次未能通过 DOI 解析，使用 `url` 所指的核对书目。`notice` 和 `effective_on` 给出订正或撤回依据。
- `evidence.abstract` 有文字时给出 `provider`、`locator`、`observed_on` 和 `transform`，没有文字时为 null。`provider=arxiv` 表示实际展示带版本号的预印本摘要。另有核实的预印本但使用会议摘要时，用 `evidence.preprint` 保存版本链接。

## 查询与排序

1. 先识别标准 ID、DOI、OpenReview 或登记的来源链接。只有会议 slug 不区分大小写。DOI 包装可去除，后缀含标点时保留；OpenReview 区分大小写。裸标识未命中时仅疑似普通论坛编号允许作为词法查询。
2. 空白表示 AND，大写单独的 OR 联合候选。双引号为同一字段的连续词。字段为 title、abstract、topic、author。全局减号排除。纯排除需指定范围。分组括号、任意正则和 SQL 都不支持。前缀末尾单个星号需至少 3 个字符，展开超过 32 词报错。最多 512 个码点、24 个原子、8 个 OR 组。
3. 按 NFKC 和大小写折叠统一文本。保留 `ScanNet++`、`QuIP#`、`A*` 等后缀。单字母后的星号属于词本身。连字符连接的词按连续词处理。希腊字母、词形和显式缩写扩展由目录词表给出。`author` 中的各词必须属于同一条署名，允许换序。纯拉丁字母也匹配去掉组合重音后一致的原拼写。仅按作者查找时优先原拼写，再优先出现在署名开头的一组词。`author:"Wei Li"` 要求原拼写和顺序连续。
4. `with_abstract` 为 true 时仅返回带摘要的记录。会议和届次按小写、无空格的短名传递，`ACM MM` 与 `acmmm` 指向同一范围。editions 是固定并集，再与 venues 和 years 取交。tracks、topics、presentations 等条件组内或、组间与。空值分组选 `__unknown__`。遇到不存在的范围或枚举返回错误。分面计数只排除本组条件。总数为应用条件后、分页前的精确数。scope 是会议届次的总覆盖。
5. `explore=true` 以自然语言输入搜索题名、摘要和主题，不解释查询运算符。按词表去掉英文功能词，对剩余词去重，最多 48 个。匹配原词、目录中有证据的词形变体，以及 `expand=true` 时的缩写展开。`terms` 列出可检索的词，`unmatched` 列出未入库的词。候选至少覆盖可检索词总逆文档频率的五分之一，无可检索词则返回零条。独立的作者与范围筛选始终生效。
6. `match` 是原文中的命中片段，区间按 Unicode 码点计，起含止不含。作者另给从零计的索引。结构化错误和各命令输入输出见 `confpapers schema <command>`。查询失败不能当作零结果。

`Query.for_title` 和 CLI 的 `--title` 是标准查询的构造入口。组成 `title:"连续词"` 后，与普通查询使用相同的词位、排序、筛选、分页、复核和分享链接。JSON 请求对象不新增 title 字段。

### 相关性

全库统计固定在快照内。每个词或连续短语用 BM25F 合并各字段的词频后做一次饱和。题名权重 4、长度归一化系数 0.3，摘要权重 1、系数 0.7。两者都以词数计算字段长度。主题与署名各至多计一次。对有效字段有

~~~text
f = sum(weight * count / (1 - b + b * length / mean_length))
idf = max(1, round(1000 * ln((N + 1) / (df + 0.5))))
tf = max(1, round(3000 * f / (2 + f)))
points = max(1, round(tf * idf / 1000))
~~~

只给实际命中计分。所有舍入取最近整数，半数进一。扩展词的 `3000` 换为 `2550`。同一条件的变体共享并集文档频率，取最高贡献。相邻单词在同一题名或摘要中按原序紧邻时，再加上该短语得分的四分之一，按同一方式舍入。跳过的词不会把两侧拼成新短语。组内按不同条件及不同相邻对累加，跨 OR 组取最高分。

严格检索中，单组、无前缀、无排除且可在题名中匹配的完整题名优先。默认按分数降序、年降序、ID 升序。`year` 和 `oldest` 按年降序或升序，`title` 按编译时生成的全局序号。最终以 ID 决胜。

## 静态块

原始 manifest.json 的 SHA-256 是快照身份。根 files 数组记录角色、路径、压缩字节数、精确解压长度、记录数与 SHA-256。details 是唯一的完整公开记录，locator 是服务端按届的最小来源记录。cards、details、identifiers、postings 先读受校验的目录，再按描述符读取子块。网页需要 search/、lookup/keys/ 和根清单。不要自动给二进制 gzip 块添加 HTTP 内容编码。

按 ID 的 ASCII 字节升序分配 n。资料卡和详情每 32 条一块。标识键区分论文 ID、OpenReview、DOI、arXiv 和来源 URL，首个 SHA-256 字节决定 bucket。位置按 n × 65536 + 字段号 × 16384 + 位置编码。作者的每条署名占 32 个位置。超长构建失败，不截断。词项块按 Unicode 码点排序，包含区间端点。每段独立从零做差分，须取得目标词全部分段。首项允许 0，后续增量严格为正。

## 交接

公开链接采用 `/#/search?s=…&q=…&edition=…&paper=…`。多选参数用单数键重复传递。交接文件按 [Review Schema](../contracts/review.schema.json) 重新运行查询，逐项核对成员关系。仅接受当前指纹，选中顺序按 ids，全集按查询全序。文件中没有本地笔记、模型凭据或原始上传。CSL 姓名不强拆，引用键统一由 p 加原始 ID UTF-8 十六进制组成。CSV 针对电子表格防公式解释，逐字交换请用 JSONL。
