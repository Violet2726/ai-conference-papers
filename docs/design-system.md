# 设计系统与代码约定

## Token

| 角色 | 应用 |
| --- | --- |
| `--page`、`--content`、`--nav`、`--overlay`、`--field` | 页面、内容、导航、浮层、输入控件。 `--glass` 限定在顶栏，并使用实色降级。 |
| `--text`、`--secondary`、`--muted`、`--accent`、`--action`、`--focus` | 标题、正文、辅助文字；链接、填充主操作与键盘焦点环共用一个蓝色——三角色在每种外观下同值（浅色 #2358a5、深色 #9fc4ff，高对比另有覆盖），`--action-hover` 是同一蓝色的深/浅变体、只用于悬停。 `--highlight` 只标出匹配文字。 |
| `--selected`、`--hover`、`--pressed`、`--disabled` | 统一交互。选中项带文字、标记、边界或 ARIA 状态。 |
| `--line`、`--control` | 内容分隔与可辨认的控件边界。 |
| `--error` 与 `--error-bg` | 错误状态色成对定义，错误反馈有具体操作。（`--success`/`--warning` 及其背景已删，全仓零引用。） |
| `--font`、`--mono`、字阶 `--xxs` 到 `--display`、行高 `--leading-*`、`--line-length` | 系统字体、引用代码、从 11.2px 到展示标题的 12 档字阶、7 档行高与最大阅读行长。固定档：`--xxs` .7rem（仅 24rem 以下导航计数）、`--xs` .8125rem、`--sm` .875rem、`--base` .9375rem（正文）、`--md` 1rem、`--reader-size` 1.0625rem（摘要正文，可经阅读字号偏好放大到 1.25rem，仍乘以 `--text-scale`）、`--title` 1.1875rem；固定档与流式档均写作 calc(<档值> * var(--text-scale))，`--text-scale` 默认 1；全局文字大小偏好（小/默认/大/特大，正文 13/15/16/18px）把三档比例 13/15、16/15、18/15 写进 `[data-text-size]` 覆盖，只缩放文字、不动布局间距与控件高度；`--code-size` .88em 是相对值，行内代码随所在文字缩放；流式档：`--card-title`、`--page-h1`、`--reader-h1`、`--display` 各为一个 clamp，每档只属于一个标题角色，小屏改 `--display` 只覆盖 token、不改规则。行高档：`--leading-display` 1.3（中文欢迎标题，1.08 比 CJK 标题指引 ~1.4 过紧）、`--leading-heading` 1.24、`--leading-title` 1.32、`--leading-reader` 1.19、`--leading-body` 1.55（正文，在 1.5–1.8 的 CJK 正文行高范围内）、`--leading-abstract` 1.75、`--leading-label` 1.45；行高只走这 7 档 token。摘要行距偏好（紧凑 1.5 / 标准 1.75 / 宽松 2.0）只覆盖 `--leading-abstract`，标准档即 :root 值、无覆盖规则；宽松 2.0 高于 1.5–1.8 的 CJK 正文范围，是用户为长文阅读显式选择的松档，不是新默认值；只有 `.full-abstract` 读该 token，卡片摘要不受影响。阅读字体偏好（无衬线/衬线两档）只覆盖 `--reader-font`，无衬线档即 :root 值、无覆盖规则；衬线栈 `--font-serif` 以 Georgia 开头（Apple Books 的命名阅读字体之一）、按平台顺序点名 CJK 衬线体（Songti SC、STSong、Noto Serif SC、Noto Serif CJK SC），只有一个衬线可选——没有字体下载设施，阅读相关的选择是衬线与无衬线之分，不是选哪种衬线；只有 `.full-abstract` 读该 token，卡片摘要、标题与界面文字保持无衬线。`--font` 按平台顺序点名 CJK 无衬线体（PingFang SC、Hiragino Sans GB、Microsoft YaHei、Noto Sans SC、Noto Sans CJK SC），中文不回落到衬线体或日文变体；"Noto Sans CJK SC" 是 Linux 上已安装的族名，"Noto Sans SC" 是 webfont/发行版名，两者都列。中文标题（欢迎标题、"会议浏览"/"阅读清单"）不加负字距，英文标题（品牌、论文标题、阅读器标题）保留紧凑的拉丁字距。 |
| `--s1`/`--s2`/`--s3`/`--s4`/`--s5`/`--s6`/`--s8`/`--s10`、`--r-xs` 到 `--r-lg` | 4px 间距基准，只有这 8 档间距 token；控件与表面的圆角分级。 |
| `--fast`、`--normal`、`--ease` | 展开提示、按下和浮层动效（只有这两个时长在用，`--slow` 已删）。Reduced Motion 关闭 CSS 动效及平滑滚动。 |
| `--control-height`、`--control-height-lg`、`--control-height-touch` | 控件高度：默认 2.5rem、起始面板大表单 2.75rem、粗指针/小屏触控目标 2.75rem。密集行高已收进 token：`--nav-row` 2.55rem（侧栏导航行）、`--summary-row` 2.25rem（筛选/来源分组标题行）、`--search-control` 2.25rem（顶栏搜索按钮）、`--facet-row` 1.95rem（筛选选项行）、`--card-action` 2.15rem（卡片操作行）。结果导航行预留一分页器行高：`--pager-row`（按钮 min-height 与按钮内容高度取大者 + 分页器上下内边距，粗指针下取触控高度；小屏顶栏分页器不显示，该行不预留）。摘要行里范围按钮与「在全部已加载论文中检索」按钮共用 `min-height: 2rem`（`.result-scope` / `.scope-action`），使摘要行高不随范围态变化；后者不用 ID 选择器定高，以免盖掉粗指针下的 44px 规则。 |
| `--z-sticky` 到 `--z-feedback` | 局部表头、顶栏、菜单、反馈；原生 dialog 自带顶层。 |

深浅色使用语义配对的色值。跟随系统由浏览器的 `color-scheme` 和 `light-dark()` 实时处理，显式外观在页面首绘前应用。高对比度环境用系统边界色与焦点色。

Token 治理：`src/style.css` 的 `:root` 块是 token 的唯一事实来源，组件只引用 token、不写原始色值、控件高度字面量、字号字面量与行高字面量；`tests/design_tokens.test.mjs` 强制执行（:root 外无 hex/rgb 字面量、token 零死亡、var() 全部可解析、控件高度只走 `--control-height*`、链接/主操作/焦点环三角色在四种变体下同为一个蓝色、字号只走 12 档字阶 token 且档值与递增顺序固定、字号 token（相对值的 `--code-size` 除外）均乘以 `--text-scale` 且三档覆盖值为精确正文比例（13/15、16/15、18/15）、行高只走 7 档 `--leading-*` token 且档值固定）。`tests/cjk_typography.test.mjs` 强制执行 CJK 排版规则（字体栈按平台顺序点名 CJK 无衬线体且无衬线回落、中文标题无负字距、正文行高在 1.5–1.8 内、全站无正字距）。`prefers-contrast: more` 下有一组完整的 token 覆盖（更深的文字、更强的分隔线与控件边界、焦点环加粗到 3px、顶栏磨砂变实色），覆盖值仍写在 `light-dark()` 里，与显式浅色/深色选择组合生效；每对文字组合在浅色、深色、浅色+高对比、深色+高对比四种变体下都按 WCAG 实测（正文 4.5:1、控件/焦点边界 3:1）。分隔线本身不参与 3:1 断言——细分隔线按 WCAG 不属于须辨认的组件边界，Apple 自己的 separator 同样低于 3:1。

界面密度：设置里「界面密度」分舒适（默认）与紧凑两档，存为 `acp-density-v1`，页面首绘前应用。紧凑只收紧行高与控件高度（`--control-height` 2.5rem→2.25rem、`--control-height-lg` 2.75rem→2.5rem，五个密集行高 token 各收紧一档）与卡片内边距、主区段间距；字号不变。紧凑覆盖写在 `@media (pointer: fine)` 内，粗指针设备上不生效，`--control-height-touch` 永远不被覆盖，紧凑选择永远不会把触控目标压到 44px 以下。`tests/density.test.mjs` 强制执行（舒适值等于已发布布局、紧凑值逐项更小、触控 token 未被覆盖、组件规则无密集高度字面量、设置接线完整）。

文字大小：设置里「文字大小」分小/默认/大/特大四档（正文 13/15/16/18px），存为 `acp-text-size-v1`，页面首绘前应用。实现为 `--text-scale` 乘进 12 档字阶 token（相对值的 `--code-size` 除外），布局间距与控件高度不变；摘要字号偏好仍叠加其上（大字摘要 × 特大文字 = 24px 摘要）。`tests/design_tokens.test.mjs` 第 7 条规则强制执行（默认 1、三档比例精确、全部字阶 token 乘以 `--text-scale`、小屏 `--display` 覆盖同样缩放）。

## 组件

- `btn`、`icon-btn`、`text-btn`、`ext-link` 分别承担操作、图标操作、弱操作、外部导航。图标使用同源 SVG 雪碧图。
- `top-search`、`search-dropdown` 与 `action-menu` 保留可见焦点和关闭逻辑。筛选条件以可移除的 `filter-token` 表达。
- `workspace-nav`、`filters`、`result-toolbar`、`paper-list` 和分页组成工作台。论文行内的摘要溢出与表格横向溢出局部处理。
- `dialog` 复用弹窗结构，阅读和比较有独立的内容宽度。移动筛选使用同一组筛选 DOM，配合原生弹窗处理背景、焦点和 Esc。
- `notice`、`toast`、进度条、短延迟骨架与空状态以真实任务状态触发。已有结果在后台加载时保持可见。
- `matrix-table` 与桌面 `compare-table` 使用语义表头和有名称的局部滚动区。手机比较按字段分组，同组中展示各论文的值，不在单元格里嵌套滚动区。

## 阅读与布局

58rem 起切换到移动导航与筛选抽屉，36rem 起阅读层占满可用屏幕，主操作适应小屏。触控模式下主操作目标为 44px。窄屏正文重排，只有会议矩阵与确有二维关系的数学公式可局部滚动。短横屏减少固定占用，软键盘空间用 `visualViewport` 更新浮层高度。

## 工程结构与职责

```text
.
├── index.html                 静态页面入口
├── data-version.json           不可变数据提交指针
├── assets/                     图标、manifest 与内容哈希分片
│   ├── icons.svg
│   ├── manifest.json
│   └── data/<venue>/<year>.<sha256>.json.gz
├── vendor/katex/               离线公式渲染依赖
├── src/
│   ├── app.js                  页面组装、主题设置与键盘交互
│   ├── corpus.js               Worker 与主线程共用的检索/语料引擎
│   ├── paper-format.js         科研文本、公式、引用与高亮
│   ├── style.css               设计 token、组件与响应式布局
│   └── app/
│       ├── catalog.js
│       ├── catalog-view.js
│       ├── corpus-client.js
│       ├── filters.js
│       ├── navigation.js
│       ├── search.js
│       ├── reading-list.js
│       ├── paper-view.js
│       ├── paper-sources.js
│       ├── comparison.js
│       ├── export.js
│       ├── storage.js
│       └── ui.js
├── tools/update_data.py        验证并构建 main 的不可变论文快照
├── tests/                      单元、协议、浏览器与真实数据验收
└── docs/                       当前设计、架构和验证记录
```

### 状态所有权

| 模块 | 唯一负责的状态与规则 |
| --- | --- |
| `app/catalog.js` | Manifest、已载入届次、失败项、批量加载、检索范围和范围内篇数。范围键在此定义，保存、恢复、Worker 请求和链接共用同一范围。 |
| `app/catalog-view.js` | Manifest、载入进度、范围内收录数与会议矩阵的呈现；范围状态仍由目录模块唯一持有。 |
| `app/filters.js` | 单一筛选模型、作者条件、窄屏筛选暂存、facets 与控制状态。 |
| `app/search.js` | 查询、筛选后的成功结果快照、分页/排序操作、最近与已保存搜索。失败请求不覆盖最近一次可读结果，也不允许旧快照作为新查询导出。 |
| `app/navigation.js` | 页面视图、URL 序列化和文档标题；`#paper=<id>` 由阅读器状态加入或移除。 |
| `app/reading-list.js` | 本机清单 Map、跨标签待确认意图、清单唯一顺序及渐进渲染。 |
| `app/paper-view.js` | 结果卡、详情阅读器、阅读器邻接论文和焦点恢复。 |
| `app/comparison.js` | 2–5 篇论文选择、相同项呈现和摘要展开状态。 |
| `app/export.js` | 单一格式化、固定导出输入、Worker 快照生命周期和下载。 |
| `app/storage.js` | 现有 `acp-*-v1` 本机存储键、读取校验、异常值保留与写入失败反馈。 |
| `app/ui.js` | 选择器、弹窗焦点恢复、状态播报和局部公式溢出处理。 |
| `paper-sources.js` / `paper-format.js` | 原文目标归并、文本安全、LaTeX 和引用格式；两者不持有工作区状态。 |

`app.js` 只组装模块并连接少数跨边界回调。模块通过 ES Module import 明确依赖；`corpus-client.js` 只由 `app.js` import，负责请求/Worker 生命周期，`corpus.js` 不反向依赖界面，因此 Worker 与主线程回退共用同一引擎且依赖图无环。目录模块与范围视图不直接 import 对方，也不直接 import `corpus-client.js`；它们用的 corpus 实例与目录回调由 `app.js` 注入。`index.html`、`src/`、`assets/`、`vendor/` 是运行时资源；`tools/update_data.py` 只在构建阶段运行；`tests/` 与 `docs/` 由 `.vercelignore` 排除。

```mermaid
flowchart TD
  app[app.js] --> catalog[app/catalog.js]
  app --> catalogView[app/catalog-view.js]
  app -. wires render callbacks .-> catalog
  app --> filters[app/filters.js]
  app --> search[app/search.js]
  app --> navigation[app/navigation.js]
  app --> library[app/reading-list.js]
  app --> reader[app/paper-view.js]
  app --> compare[app/comparison.js]
  app --> export[app/export.js]
  app --> workerClient[app/corpus-client.js]
  reader --> format[paper-format.js]
  reader --> sources[app/paper-sources.js]
  compare --> export
  export --> format
  export --> sources
  catalog --> corpus[corpus.js]
  catalogView --> corpus
  workerClient --> corpus
  format --> corpus
```

浏览器存储仍使用当前 14 个 localStorage 键：`acp-theme-v1`、`acp-reading-list-v1`、`acp-loaded-shards-v1`、`acp-recent-v1`、`acp-saved-v1`、`acp-remember-range-v1`、`acp-manifest-v1`（上次成功的目录原文，离线恢复用）、`acp-reader-size-v1`、`acp-density-v1`（界面密度偏好）、`acp-text-size-v1`（全局文字大小偏好）、`acp-reader-focus-v1`（阅读器专注偏好）、`acp-reader-leading-v1`（阅读器摘要行距偏好）、`acp-reader-font-v1`（阅读器阅读字体偏好）和 `acp-reader-positions-v1`（每篇论文上次读到的位置：滚动时 250ms 防抖保存、关闭与切换论文时保存、回到顶部时删条目、最多保留 100 篇）；另有 sessionStorage 里的 `acp-data-recovery-fingerprint`，防止同一批 404 恢复被重复触发。清单条目仍是 `[id, venue, year, title, authors, abstract, track, topic, presentation, url, pdf_url, doi, openreview_id]`。原始论文字段不被展示格式修改；普通文字里的 `~` 保留，数学回退只将数学片段的 `~` 转为不换行空格。KaTeX 使用 `trust: false` 和资源上限，外部链接只允许 HTTP(S)。BibTeX 键依论文稳定 ID 生成。

阅读清单保存论文内容快照，因此未加载对应分片时仍能阅读。分片成功加载后，当前 Worker 记录按 paper ID 刷新清单与比较选择，已存在的 Map 项更新不改变顺序，并沿用 Web Lock 写入。导出窗口固定其打开时的输入快照。旧数组内无法识别的元素会保留；整个值无法解析时保留原始存储值，并将本次修改留在内存中。
