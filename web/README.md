# AI Conference Papers

顶会论文检索站：11 个 CCF-A 会议、2023–2026 年主会论文，全库 97,155 篇。静态站，无后端。

## 最终逻辑

- 打开页面时不加载任何论文，顶栏始终显示 `已加载 X / 97,155 篇 · N / 42 分片`，初始为 0。97,155 是全库总数，只作总数标注，检索结果只计已加载的论文。
- 搜索框在顶栏常驻（sticky），`/` 或 `Ctrl/⌘+K` 聚焦；点会议 × 年份矩阵、或选会议 + 年份点「加载该分片」，加载对应分片；点「加载全部」按顺序加载 42 个分片，可暂停。已加载的分片保留在本页内存中，按 id 去重。
- 数据只有一种来源：同源的 `assets/data/<会议目录>/<年份>.json.gz`。加载器先判断 gzip 魔数，用 `DecompressionStream` 解压（服务器已解压时直接按文本解析），再解析。没有其他数据源。
- 检索在已加载的论文里做：标题 / 作者 / 摘要 / 方向，多个词默认同时出现，`agent*` 是前缀匹配，`"短语"` 按短语匹配，可勾选“任一词”。筛选：左栏分面（会议、年份、报告形式、轨道、方向，带计数）+ 作者文本过滤；排序：相关度、最新、最旧、标题 A–Z。结果分页，每页 20 或 50 篇，上下各一组页码。
- 查询状态永远可见：结果区顶部显示 `Showing X–Y of N results for "q" · 已加载 x 篇（n / 42 分片）`；状态同步到 URL（`?q=&venue=&year=&track=&topic=&presentation=&author=&sort=&page=&per=`），可分享、可回退，带 venue/year 的链接打开时自动加载对应分片。分片加载用进度条 + 骨架卡片，失败给重试；无结果时说明是哪个过滤器挡住了，并给出加载分片 / 清除过滤 / 试热门主题的去路。
- 详情弹窗：完整摘要、元数据、论文页 / PDF / DOI / OpenReview 链接、自动生成的 BibTeX 与 RIS、相关论文（同会议同轨道 / 同作者 / 同方向）；`#paper=<id>` 可直达，`Esc` 关闭，`←/→` 上一篇/下一篇。阅读清单只存在本机浏览器，可导出 BibTeX / RIS / Markdown / CSV / JSON；结果卡可勾选 2–5 篇并排比较并导出对照表 CSV。
- 最近搜索（本地 7 条）与已保存搜索在搜索框下拉里；`j/k` 移动结果、`Enter` 打开、`s` 加入清单、`?` 看快捷键。移动端筛选用底部抽屉（「过滤 · n」按钮）；平板（768–1023px）同样单列 + 限宽 560px 的居中抽屉；抽屉初始高 ≤50% 屏高、可拖拽上拉全屏，筛选先暂存、点「查看 N 个结果」才生效；安全区 `env()` 保底、搜索框 16px、所有可点元素 ≥44px；动效 120/200/300ms 三档 token，`prefers-reduced-motion` 时只留淡入。
- 视觉：单强调色（只用于链接、选中、焦点环、结果数、搜索按钮）、5 级表面（背景 `#0a0b0d` → 卡片 `#101318` → 悬停 `#151a20` → 弹窗/抽屉 `#181d24` → 内凹输入框 `#0d0f12`）、两档发丝边框、4px 间距网格；卡片标题 17px/600、摘要 15px/1.55（桌面 2 行、手机/平板 3 行）、会议/年份/ID 用等宽字体 + tabular-nums；正文对比度 ≥ 4.5:1（已用 WCAG 公式逐对实测）；语义色成对使用（深 tint 底 + 亮字 + 文字说明）；焦点 `:focus-visible` 2px 环 + 跳到结果链接 + 弹窗内 Tab 陷阱；横屏手机隐藏 hero、抽屉改全屏。内容区宽 1520px；≥1600px 宽屏结果区改两列卡片（空态占满整行），其余宽度保持单列。
- 标题/摘要用 KaTeX 真实渲染 LaTeX：`$\alpha$Depth` 显示为 αDepth、`$\mathcal{A}^3$` 为花体 A³、`$\ell_2$` 为 ℓ₂、`$\widetilde{x}+\sum_{i=1}^n a_i$` 为完整公式；`\texttt{FEROM}` 显示为等宽代码字；`\emph{…}` 内的 `\href{url}{text}` 渲染为真实超链接；引用命令（`\citep` 等）与脚注直接去掉，`\eg`/`\ie` 展开为 e.g./i.e.。KaTeX 0.16.11 本地放在 `web/vendor/katex/`（CSS+JS+16 个 woff2 字体，约 564KB，无外部依赖）；渲染失败（不支持的命令、`\url` 无信任）或 KaTeX 未加载时回退到纯文本清洗，绝不出现红色报错。数据里 184 条摘要、2 个标题是双重转义（`\\mathcal`），解析前先归一化。BibTeX / RIS / CSV / JSON 导出保持原始标题不变。
- 按钮只有一套层级：卡片里的外链（论文页/PDF/DOI/OpenReview）是无框文字链接，不是按钮；只有真正的操作（详情/复制/清单/比较）是 32px 小按钮（手机上 40px），圆角统一 8px；操作行分左右两组（左侧链接+操作、右侧清单+比较），窄卡片上整组换行、不留单个悬空的复选框；清单按钮固定宽度（☆/★ 切换不改变行宽），比较是带 aria-pressed 状态的切换按钮；主按钮（加载/搜索）保持 44px。
- 内容区封顶 1760px（2048px 屏上每侧留白约 144px）；卡片是纵向 flex 布局，操作行固定贴底，同一行卡片的操作行共用一条基线。卡片结构：标题行右侧是「会议 · 年份」小标签（NeurIPS · 2026），meta 行只剩 track / presentation / topic；摘要 2 行截断；「▽ 展开摘要」放在操作行最左侧（左对齐，不再居中漂浮）。卡片与清单里的同一篇论文比较状态实时同步；清空比较选择时两处同时复位。
- 详情弹窗的关闭 × 是 sticky 浮动按钮，滚动到底部也能点；相关论文列表是 flex 行，会议年份固定在标题行右端。比较视图隐藏完全相同的行并注明「相同项已隐藏：……」（CSV 导出仍保留全部行）；比较浮动栏出现时页脚自动留出 96px 空位，不遮版权说明。加载分片后加载面板的会议/年份下拉同步到刚加载的分片。BibTeX 引用键用清洗后的标题首词生成（`\texttt{FEROM}` → su2026ferom，不再是 su2026texttt）；BibTeX 标题字段仍保留原始 LaTeX。「清空清单」不用原生 confirm 弹窗，改成按钮内两步确认（点一次变「确认清空？」，3 秒内再点才清空），清空后搜索结果里的 ★ 按钮也同步复位。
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
