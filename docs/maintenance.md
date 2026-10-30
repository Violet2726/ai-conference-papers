# 维护与更新

数据由 `confpapers.build` 从官方来源重新生成，只依赖 Python 标准库（≥ 3.10）。

## 常用命令

```bash
python -m confpapers build                          # 全部会议、默认年份（2023–2026），优先使用下载缓存
python -m confpapers build -v NeurIPS -y 2026 --refresh   # 重新下载并重建某个会议年份
python -m confpapers build --offline                # 只用 .cache/raw 中已有的文件重建（不联网）
python -m confpapers validate                       # 校验格式、排序、ID 唯一性和 manifest
python -m pytest -q                                 # 测试（需要 pytest；装了 jsonschema 会额外校验 JSON Schema）
```

`build` 依次完成：下载（缓存在 `.cache/raw/`，已完整下载的文件不会重复下载）→ 解析 → 逐条校验 → 写入 `data/papers/<venue>/<year>.jsonl` → 重新计算 `data/manifest.json` → 更新两个 README 中 `<!-- stats:begin -->` 与 `<!-- stats:end -->` 之间的统计表。某个会议年份有记录未通过校验时，该文件不会被覆盖，命令以非零状态退出。

AAAI 的 OAI-PMH 抓取约 130 页，每页间隔 0.5 秒；中断后再次运行会从断点继续（续传令牌约 24 小时内有效，过期会自动从头抓取）。

数据更新后，用 `git diff --stat data/` 查看变化，提交时说明更新了哪些会议年份及原因。

## 新增年份

1. 在 `confpapers/build/pipeline.py` 的 `DEFAULT_YEARS` 中加入新年份，或用 `-y` 指定。
2. ICML：在 `confpapers/build/virtual.py` 的 `PMLR_VOLUMES` 中登记该年的 PMLR 卷号（未登记时会尝试从 PMLR 首页按 "Proceedings of ICML <年份>" 查找）。
3. 运行 `python -m confpapers build -y <年份>`。若出现新的轨道（例如 AAAI 新增专题轨道、NeurIPS 轨道改名），构建会报错；确认它属于主会论文集后，把它加入 `confpapers/schema.py` 的 `TRACKS`（AAAI 专题轨道还需加入 `confpapers/build/aaai.py` 的 `SPECIAL_TRACKS`），并同步修改 `schema/paper.schema.json` 与 `docs/schema.md`。测试会检查 JSON Schema 与 `TRACKS` 是否一致。
4. 会议刚结束时官网日程可能缺少摘要或链接；论文集出版后用 `--refresh` 重建一次。
5. 更新 `CHANGELOG.md`。

## 发布数据快照

推送形如 `v2026.10` 的标签即可触发 `.github/workflows/release.yml`：校验数据后生成并上传

- `papers.jsonl.gz`：全部记录；
- `papers.csv.gz`：全部记录（作者以 `; ` 分隔）；
- `papers.sqlite`：带 FTS5 全文索引的 SQLite 数据库（表 `papers`、全文表 `papers_fts`）；
- `manifest.json`。

本地生成同样的文件：`python -m confpapers bundle dist`。

## 持续集成

`.github/workflows/ci.yml` 在每次推送和 Pull Request 时，用 Python 3.10 与 3.13 运行 `validate`、测试和一次检索冒烟测试。

## 代码结构

```
confpapers/
├── dataset.py      # 数据文件定位、加载；不在仓库内使用时从 GitHub 下载并缓存
├── index.py        # SQLite FTS5 索引与检索（BM25，Porter 词干）
├── formats.py      # 输出：text / jsonl / json / csv / md / bib
├── schema.py       # 字段与取值规则（与 schema/paper.schema.json 对应）
├── stats.py        # manifest 与 README 统计表
├── validate.py     # 数据校验
├── cli.py          # 命令行
└── build/          # 数据重建：http（缓存与断点续传）、acl、aaai、virtual（ICLR/ICML/NeurIPS）、pipeline
```
