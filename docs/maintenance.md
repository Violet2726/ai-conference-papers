# 维护与更新

数据由 `confpapers.build` 从官方来源重新生成，只依赖 Python 标准库（≥ 3.10）。

## 常用命令

```bash
python -m confpapers build                          # 全部会议、默认年份（2023–2026），优先使用下载缓存
python -m confpapers build -v "ACM MM" -y 2026 --refresh  # 重新下载并重建某个会议年份
python -m confpapers build --offline                # 只用 .cache/raw 中已有的文件重建（不联网）
python -m confpapers validate --complete            # 校验记录、清单、来源和全部应有届次
python -m pytest -q                                 # 测试（需要 pytest；装了 jsonschema 会额外校验 JSON Schema）
```

`build` 从会议对应的采集器读取来源，使用同一套记录校验和排序规则写入 `data/papers/<venue>/<year>.jsonl`，再生成 `data/manifest.json` 和两份 README 统计表。每个分片记录实际来源、抓取日期、字段覆盖及 SHA-256。下载缓存在 `.cache/raw/` 下，可用 `CONFPAPERS_CACHE` 覆盖。`--offline` 和 `--refresh` 分别强制使用缓存和重新下载。

ICCV 偶数年会自动跳过。某届来源抓取失败、无记录或记录未通过校验时，保留已有分片并继续构建其余可独立处理的届次，最终命令以非零状态退出。`validate --complete` 要求默认年份内所有应举办的会议均有数据和来源信息。校验外部子集时可用 `validate --data <目录>`。

AAAI 的 OAI-PMH 按月抓取并缓存。CVPR、ICCV 的摘要来自单篇论文页，首次全量下载需要较多请求。

数据更新后，用 `git diff --stat data/` 查看变化，提交时说明更新了哪些会议年份及原因。

## 新增年份

1. 用 `-y` 指定新年份。扩展默认快照范围时更新 `confpapers/dataset.py` 的 `DEFAULT_YEARS`。
2. ICML：在 `confpapers/build/virtual.py` 的 `PMLR_VOLUMES` 中登记该年的 PMLR 卷号（未登记时会尝试从 PMLR 首页按 "Proceedings of ICML <年份>" 查找）。
3. 根据 ACM 出版方目录或官方可核对的论文清单登记新卷册及轨道，运行 `python -m confpapers build -y <年份>`。出版方新增主会轨道时，同时更新对应采集器、`confpapers/schema.py` 的 `TRACKS`、JSON Schema 和来源文档。
4. 会议刚结束时官网日程可能缺少摘要或链接；论文集出版后用 `--refresh` 重建一次。
5. 更新 `CHANGELOG.md`。

## 发布数据快照

推送形如 `v2026.12.0` 的标签会触发 `.github/workflows/release.yml`。通过完整性校验后，工作流生成并上传以下文件。

- `papers.jsonl.gz`：全部记录；
- `papers.csv.gz`：全部记录（作者以 `; ` 分隔）；
- `papers.sqlite`：带标题、摘要及研究方向 FTS5 索引的 SQLite 数据库（表 `papers`、索引表 `papers_fts`）；该索引不包含 PDF 正文；
- `manifest.json`。

本地生成同样的文件：`python -m confpapers bundle dist`。

## 更新独立消费者

`.github/workflows/sync-from-main.yml` 是跨分支数据同步的唯一入口，在 main push、每日定时任务或手动触发时运行。它解析一个不可变 main commit，计算原始 manifest SHA-256；digest 不变时不重建、不提交。digest 变化时，先完整构建并测试 frontend，再更新 frontend 的 `data-version.json`；同一 revision/digest 传给 services 的 pin 更新工具，并运行确定性 API/PDF 测试、可复现构建和 Compose 验收。两者通过非强制 push 分别更新，不合并或复制业务代码。GitHub Actions 的默认 token 不会触发普通后续 push workflow，因此消费者检查在这条同步工作流内完成后才提交。

## 持续集成

`.github/workflows/ci.yml` 对主分支推送和 Pull Request 使用 Python 3.10 与 3.13 运行 `validate --complete`、测试、跨会议检索及仓库外安装测试。

## 代码结构

```
confpapers/
├── dataset.py      # 数据文件定位、加载；不在仓库内使用时从 GitHub 下载并缓存
├── index.py        # SQLite FTS5 索引与检索（BM25，Porter 词干）
├── formats.py      # 输出：text / jsonl / json / csv / md / bib；引用键由稳定 ID 决定
├── schema.py       # 字段与取值规则（与 schema/paper.schema.json 对应）
├── stats.py        # manifest 与 README 统计表
├── validate.py     # 数据校验
├── cli.py          # 命令行
└── build/          # 下载缓存、共享构建流程和各出版方的采集器（acl、aaai、virtual、cvf、acm）
```
