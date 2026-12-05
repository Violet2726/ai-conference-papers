# AI Conference Papers

顶会论文检索站：11 个 CCF-A 会议、2023–2026 年主会论文，全库 97,155 篇。静态站，无后端。

## 最终逻辑

- 打开页面时不加载任何论文，顶栏始终显示 `已加载 X / 97,155 篇 · N / 42 分片`，初始为 0。97,155 是全库总数，只作总数标注，检索结果只计已加载的论文。
- 搜索框在顶栏常驻（sticky），`/` 或 `Ctrl/⌘+K` 聚焦；点会议 × 年份矩阵、或选会议 + 年份点「加载该分片」，加载对应分片；点「加载全部」按顺序加载 42 个分片，可暂停。已加载的分片保留在本页内存中，按 id 去重。
- 数据只有一种来源：同源的 `assets/data/<会议目录>/<年份>.json.gz`。加载器先判断 gzip 魔数，用 `DecompressionStream` 解压（服务器已解压时直接按文本解析），再解析。没有其他数据源。
- 检索在已加载的论文里做：标题 / 作者 / 摘要 / 方向，多个词默认同时出现，`agent*` 是前缀匹配，`"短语"` 按短语匹配，可勾选“任一词”。筛选：左栏分面（会议、年份、报告形式、轨道、方向，带计数）+ 作者文本过滤；排序：相关度、最新、最旧、标题 A–Z。结果分页，每页 20 或 50 篇，上下各一组页码。
- 查询状态永远可见：结果区顶部显示 `Showing X–Y of N results for "q" · 已加载 x 篇（n / 42 分片）`；状态同步到 URL（`?q=&venue=&year=&track=&topic=&presentation=&author=&sort=&page=&per=`），可分享、可回退，带 venue/year 的链接打开时自动加载对应分片。分片加载用进度条 + 骨架卡片，失败给重试；无结果时说明是哪个过滤器挡住了，并给出加载分片 / 清除过滤 / 试热门主题的去路。
- 详情弹窗：完整摘要、元数据、论文页 / PDF / DOI / OpenReview 链接、自动生成的 BibTeX 与 RIS、相关论文（同会议同轨道 / 同作者 / 同方向）；`#paper=<id>` 可直达，`Esc` 关闭，`←/→` 上一篇/下一篇。阅读清单只存在本机浏览器，可导出 BibTeX / RIS / Markdown / CSV / JSON；结果卡可勾选 2–5 篇并排比较并导出对照表 CSV。
- 最近搜索（本地 7 条）与已保存搜索在搜索框下拉里；`j/k` 移动结果、`Enter` 打开、`s` 加入清单、`?` 看快捷键。移动端筛选用底部抽屉（「过滤 · n」按钮）。
- 视觉：单强调色、亮度阶梯表面、发丝边框、4px 间距网格；会议/年份/ID 用等宽字体；正文对比度 ≥ 4.5:1。
- 总览数字（会议 × 年份矩阵、各会议总量、逐年总量）只来自 `assets/manifest.json`。

## 数据格式

每个分片是一个 gzip 压缩的 JSON 数组，一条记录是一个紧凑数组，字段顺序固定：

`id, venue, year, title, authors, abstract, track, topic, presentation, url, pdf_url, doi, openreview_id`

缺失值为 `null`，`authors` 是字符串数组。会议目录：`neurips, icml, iclr, cvpr, iccv, acl, aaai, kdd, acmmm, www, sigir`；ICCV 只有 2023、2025 两届。数据快照更新日期见 `assets/manifest.json` 的 `updated`（当前为 2026-12-04）。

## 数据来源与同步

- 分片数据不存进这个分支：部署时构建命令 `python3 tools/update_data.py` 从 `main` 拉取 manifest 与 42 个分片，校验 SHA-256 与篇数，生成 `assets/data/` 下的 `.json.gz` 与 `assets/manifest.json`。本地预览也一样，先跑一次这个脚本生成数据。
- main 加数据后前端自动同步：`.github/workflows/sync-from-main.yml` 每天 02:00 CST 检查一次 main 的 manifest，变了才提交 `web/data-version.json` 的更新，触发 Vercel 重新部署，部署时拉最新数据。没变就不动。也可以在 Actions 里手动触发。main 不需要为这个分支改任何东西。

## 部署到 Vercel

在 Vercel 导入仓库 `Violet2726/ai-conference-papers`，选分支 `frontend`，Framework Preset 选 Other（静态站），Root Directory 填 `web`，Build Command 为 `python3 tools/update_data.py`（已写在 `web/vercel.json` 里），Output Directory 填 `.`（静态站根目录就是输出目录，留空会构建失败）。部署后即为静态站。

## 分支关系

- 这个分支（`frontend`）只服务于 `main`：数据是部署时从 `main` 取的，`main` 的开发不需要在意这个分支，不用为它改任何东西。
- 不要把这个分支合并进 `main`。`main` 是数据与命令行工具，`frontend` 是独立的可视化分支。

## 文件

```text
web/index.html  web/app.js  web/style.css  web/vercel.json  web/README.md
web/data-version.json            # 上次同步的 main 快照版本
web/tools/update_data.py         # 部署/本地生成数据的唯一脚本（只用标准库）
.github/workflows/sync-from-main.yml  # 每天检查 main，变了才触发重新部署
```

`web/assets/data/` 与 `web/assets/manifest.json` 是构建产物，不进版本库。
