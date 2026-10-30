# 数据格式

数据位于 `data/papers/<venue>/<year>.jsonl`，`<venue>` 为 `acl`、`aaai`、`icml`、`neurips`、`iclr`。文件为 UTF-8、LF 换行，每行一个 JSON 对象（一篇论文），文件内按标题（不区分大小写）再按 `id` 排序，便于版本对比。机器可读的定义见 [`schema/paper.schema.json`](../schema/paper.schema.json)（JSON Schema 2020-12）。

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
| `id` | string | 稳定唯一 ID，格式 `<venue>-<year>-<来源 ID>`，见下文 |
| `venue` | string | `ACL`、`AAAI`、`ICML`、`NeurIPS`、`ICLR` |
| `year` | integer | 会议年份 |
| `title` | string | 标题。已去除 HTML 标签、合并空白；数学公式保留原样（如 `$O(\sqrt{T})$`） |
| `authors` | string[] | 作者显示名，按署名顺序 |
| `abstract` | string \| null | 摘要，换行已合并为空格 |
| `track` | string | 论文集轨道，取值见下表 |
| `topic` | string \| null | 会议给出的研究方向，见下文 |
| `presentation` | string \| null | `Oral`、`Spotlight` 或 `Poster`，取该论文在会上的最高报告形式；仅 ICLR、ICML、NeurIPS 有 |
| `url` | string | 论文主页：正式论文集页面优先，其次 OpenReview，最后为会议官网的论文页 |
| `pdf_url` | string \| null | PDF 链接 |
| `doi` | string \| null | DOI，仅 ACL 和 AAAI 有 |
| `openreview_id` | string \| null | OpenReview forum ID；页面为 `https://openreview.net/forum?id=<openreview_id>` |

### `id`

`<venue>-<year>-` 之后是来源中最稳定的标识，同一篇论文在数据重建后保持不变：

| 会议 | 来源 ID | 示例 |
|---|---|---|
| ACL | ACL Anthology 编号中卷与序号部分 | `acl-2025-long.1019`（对应 `2025.acl-long.1019`） |
| AAAI | AAAI OJS 文章编号 | `aaai-2025-33519` |
| ICLR、NeurIPS、ICML 2025 起 | OpenReview forum ID（可能以 `-` 或 `_` 开头） | `iclr-2025-zCxGCdzreM`、`iclr-2023--vKlt84fHs` |
| ICML 2023–2024 等没有 OpenReview ID 的论文 | 会议官网日程中的海报编号 | `icml-2024-35005` |

### `track`

| 会议 | 取值 |
|---|---|
| ACL | `Long`、`Short` |
| AAAI | `Main`（各技术轨道），专题轨道 `AI for Social Impact`、`Safe and Robust AI`（2023）、`Safe, Robust and Responsible AI`（2024）、`AI Alignment`（2025–2026） |
| ICML | `Main`、`Position`（Position Paper Track，2025 起单列；2024 年的立场论文在官网日程中归入主会，记为 `Main`） |
| NeurIPS | `Main`、`Datasets and Benchmarks`（2023–2025）、`Evaluations and Datasets`（2026 年该轨道的新名称）、`Position`（2025 起） |
| ICLR | `Main` |

### `topic`

研究方向直接采用会议自己的分类，便于按领域筛选（命令行用 `--topic` 做子串匹配，`python -m confpapers topics` 可列出全部取值及篇数）：

- **ICLR 2024 起、ICML 2024 起、NeurIPS**：投稿时选择的 primary area，形如 `一级领域->二级领域`，例如 `Deep Learning->Large Language Models`、`Applications->Computer Vision`。NeurIPS 2023 原始数据用 `/` 分隔，已统一为 `->`。各年的分类体系不完全相同。
- **ICLR 2023**：当年的 13 个 area，例如 `Reinforcement Learning`、`Deep Learning and representational learning`。
- **AAAI**：论文所在技术轨道的方向，去掉了分卷编号，例如 `AAAI Technical Track on Computer Vision VIII` 记为 `Computer Vision`。专题轨道论文为 `null`。
- **ACL、ICML 2023**：来源没有方向信息，为 `null`。部分 NeurIPS 2026 论文在日程中也没有方向。

### `presentation`

由会议日程的活动类型和录用决定推断：有 Oral 活动、或决定为 oral / notable-top-5% / outstanding paper 的记为 `Oral`；决定为 spotlight / notable-top-25% 的记为 `Spotlight`；其余为 `Poster`。

## 其他文件

- `data/manifest.json`：数据清单。包含每个文件的篇数、各轨道篇数、字段覆盖数（`coverage`）、字节数、`sha256`、抓取日期（`retrieved`）和来源地址（`sources`），以及全部文件的合计。`python -m confpapers validate` 会核对它与数据文件是否一致。
- `schema/paper.schema.json`：单条记录的 JSON Schema，可用任何 JSON Schema 校验器校验。
