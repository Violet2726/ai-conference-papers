# 数据格式

数据位于 `data/papers/<venue>/<year>.jsonl`。目录名为 `neurips`、`icml`、`iclr`、`cvpr`、`iccv`、`acl`、`aaai`、`kdd`、`acmmm`、`www`、`sigir`。文件为 UTF-8、LF 换行，每行一篇论文，按标题的大小写折叠值再按 `id` 排序。机器可读的定义见 [`schema/paper.schema.json`](../schema/paper.schema.json)（JSON Schema 2020-12）。

## 示例

```json
{
  "id": "iclr-2025-zCxGCdzreM",
  "venue": "ICLR",
  "year": 2025,
  "title": "Kinetix: Investigating the Training of General Agents through Open-Ended Physics-Based Control Tasks",
  "authors": ["Michael Matthews", "Michael Beukman", "Chris Lu", "Jakob Foerster"],
  "abstract": "While large models trained with self-supervised learning on offline datasets have shown …",
  "track": "Main",
  "topic": "Reinforcement Learning->Deep RL",
  "presentation": "Oral",
  "url": "https://openreview.net/forum?id=zCxGCdzreM",
  "pdf_url": "https://openreview.net/pdf?id=zCxGCdzreM",
  "doi": null,
  "openreview_id": "zCxGCdzreM"
}
```

## 字段

所有字段都会出现且顺序固定；没有取值时为 `null`，不会出现空字符串。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | string | 稳定 ID，格式 `<会议目录名>-<年份>-<来源 ID>` |
| `venue` | string | 会议显示名，例如 `NeurIPS` 或 `ACM MM` |
| `year` | integer | 会议年份 |
| `title` | string | 标题。已去除 HTML 标签、合并空白；数学公式保留原样（如 `$O(\sqrt{T})$`） |
| `authors` | string[] | 作者显示名，按署名顺序 |
| `abstract` | string \| null | 摘要，换行已合并为空格 |
| `track` | string | 论文集轨道，取值见下表 |
| `topic` | string \| null | 会议给出的研究方向，见下文 |
| `presentation` | string \| null | 来源公开的最高报告形式，取 `Oral`、`Spotlight` 或 `Poster` |
| `url` | string | 论文主页：正式论文集页面优先，其次 OpenReview，最后为会议官网的论文页 |
| `pdf_url` | string \| null | PDF 链接 |
| `doi` | string \| null | 由论文集或 DOI 注册元数据确认的 DOI |
| `openreview_id` | string \| null | OpenReview forum ID；页面为 `https://openreview.net/forum?id=<openreview_id>` |

### `id`

ID 前缀使用目录名和举办年份，因此 ACM MM 的 ID 以 `acmmm-` 开头。来源 ID 取自以下字段。

| 会议 | 来源 ID | 示例 |
|---|---|---|
| ACL | ACL Anthology 编号中卷与序号部分 | `acl-2025-long.1019`（对应 `2025.acl-long.1019`） |
| AAAI | AAAI OJS 文章编号 | `aaai-2025-33519` |
| ICLR、NeurIPS、ICML | OpenReview forum ID（可能以 `-` 或 `_` 开头），缺失时使用日程编号或正式论文页标识 | `iclr-2025-zCxGCdzreM` |
| CVPR、ICCV | CVF 论文页文件名去掉 `.html` | 见各届 CVF 论文页 |
| KDD、ACM MM、WWW、SIGIR | ACM 论文 DOI 去掉 `10.1145/` 后的卷册和论文编号 | 见论文的正式 DOI |

### `track`

| 会议 | 取值 |
|---|---|
| ACL | `Long`、`Short` |
| AAAI | `Main`（各技术轨道），专题轨道 `AI for Social Impact`、`Safe and Robust AI`（2023）、`Safe, Robust and Responsible AI`（2024）、`AI Alignment`（2025–2026） |
| ICML | `Main`、`Position`（Position Paper Track） |
| NeurIPS | `Main`、`Datasets and Benchmarks`（2023–2025）、`Evaluations and Datasets`（2026 年该轨道的新名称）、`Position`（2025 起） |
| ICLR、CVPR、ICCV | `Main` |
| KDD | `Main`、`Applied Data Science`、`Datasets and Benchmarks`、`AI for Sciences`、`Blue Sky Ideas` |
| ACM MM | `Main`、`Datasets`、`Reproducibility`、`Brave New Ideas` |
| WWW | `Main`、`Short`、`Industry`、`Web4Good` |
| SIGIR | `Main`、`Short`、`Resources`、`Reproducibility`、`Perspectives`、`Low Resource Environments`、`Industry` |

### `topic`

研究方向直接采用会议自己的分类，便于按领域筛选（命令行用 `--topic` 做子串匹配，`python -m confpapers topics` 可列出全部取值及篇数）：

- **ICLR 2024 起、ICML 2024 起、NeurIPS**：投稿时选择的 primary area，形如 `一级领域->二级领域`，例如 `Deep Learning->Large Language Models`、`Applications->Computer Vision`。NeurIPS 2023 原始数据用 `/` 分隔，已统一为 `->`。各年的分类体系不完全相同。
- **ICLR 2023**：当年的 13 个 area，例如 `Reinforcement Learning`、`Deep Learning and representational learning`。
- **AAAI**：论文所在技术轨道的方向，去掉了分卷编号，例如 `AAAI Technical Track on Computer Vision VIII` 记为 `Computer Vision`。专题轨道论文为 `null`。
- **其他来源**：正式目录或日程明确标注且能定位到单篇论文的研究方向可映射到 `topic`。缺失值为 `null`。

### `presentation`

会议日程提供活动类型或报告形式时，优先级为 `Oral`、`Spotlight`、`Poster`。对于 ICLR、ICML、NeurIPS 的官方日程，还会按录用决定中的报告标签归类。无可核对的标签时记为 `null`。

## 其他文件

- `data/manifest.json` 记录各分片的篇数、轨道、字段覆盖数（`coverage`）、字节数、SHA-256、抓取日期（`retrieved`）和来源地址（`sources`）。`python -m confpapers validate --complete` 核对这些信息与全部应收录届次。
- `schema/paper.schema.json`：单条记录的 JSON Schema，可用任何 JSON Schema 校验器校验。
