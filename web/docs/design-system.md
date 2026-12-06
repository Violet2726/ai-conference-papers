# 设计系统与代码约定

## Token

| 角色 | 应用 |
| --- | --- |
| `--page`、`--content`、`--nav`、`--overlay`、`--field` | 页面、内容、导航、浮层、输入控件。 `--glass` 限定在顶栏，并使用实色降级。 |
| `--text`、`--secondary`、`--muted`、`--accent` | 标题、正文、辅助文字、链接与操作。 `--highlight` 只标出匹配文字。 |
| `--selected`、`--hover`、`--pressed`、`--focus`、`--disabled` | 统一交互。选中项带文字、标记、边界或 ARIA 状态。 |
| `--line`、`--control` | 内容分隔与可辨认的控件边界。 |
| `--success`、`--warning`、`--error` 与对应背景 | 状态色成对定义，错误反馈有具体操作。 |
| `--font`、`--mono`、`--xs` 到 `--title`、`--line-length` | 系统字体、引用代码、字阶与最大阅读行长。 |
| `--s1` 到 `--s12`、`--r-xs` 到 `--r-lg` | 4px 间距基准，控件与表面的圆角分级。 |
| `--fast`、`--normal`、`--slow`、`--ease` | 展开提示、按下和浮层动效。Reduced Motion 关闭 CSS 动效及平滑滚动。 |
| `--z-sticky` 到 `--z-feedback` | 局部表头、顶栏、菜单、反馈；原生 dialog 自带顶层。 |

深浅色使用语义配对的色值。跟随系统由浏览器的 `color-scheme` 和 `light-dark()` 实时处理，显式外观在页面首绘前应用。高对比度环境用系统边界色与焦点色。

## 组件

- `btn`、`icon-btn`、`text-btn`、`ext-link` 分别承担操作、图标操作、弱操作、外部导航。图标使用同源 SVG 雪碧图。
- `top-search`、`search-dropdown` 与 `action-menu` 保留可见焦点和关闭逻辑。筛选条件以可移除的 `filter-token` 表达。
- `workspace-nav`、`filters`、`result-toolbar`、`paper-list` 和分页组成工作台。论文行内的摘要溢出与表格横向溢出局部处理。
- `dialog` 复用弹窗结构，阅读和比较有独立的内容宽度。移动筛选使用同一组筛选 DOM，配合原生弹窗处理背景、焦点和 Esc。
- `notice`、`toast`、进度条、短延迟骨架与空状态以真实任务状态触发。已有结果在后台加载时保持可见。
- `matrix-table` 与 `compare-table` 使用语义表头和有名称的滚动区。比较表头和属性列固定，移动端仍能进入局部滚动区。

## 阅读与布局

58rem 起切换到移动导航与筛选抽屉，36rem 起阅读层占满可用屏幕，主操作适应小屏。触控模式下主操作目标为 44px。窄屏采用局部滚动的表格和公式容器。短横屏减少固定占用，软键盘空间用 `visualViewport` 更新浮层高度。

## 工程约定

| 文件 | 责任 |
| --- | --- |
| `index.html` / `style.css` / `icons.svg` | 语义页面结构、组件及主题、原创线性图标。 |
| `app.js` | 导航、URL、弹窗、数据加载编排和本机工作流。搜索请求会丢弃被替换的待执行查询和过期结果。 |
| `corpus.js` | Worker 中的目录届次加载、解压、校验、去重、筛选、排序和分页。常规交互只返回页内记录。Worker 启动不可用时可在当前页面执行同一逻辑。 |
| `paper-format.js` | 解析 LaTeX、控制本地 KaTeX、生成安全 HTML、引用格式与搜索高亮。 |

浏览器使用 `acp-theme-v1`、`acp-reading-list-v1`、`acp-loaded-shards-v1`、`acp-recent-v1` 和 `acp-saved-v1` 保存设置与研究数据。搜索快照记录关键词、筛选、排序和范围，缺省值使用默认设置。本机偏好键记录摘要字号与范围自动恢复开关。存储失败时使用当页内存并提供反馈。原文链接校验 HTTP(S) 协议，KaTeX 使用 `trust: false` 与资源上限。BibTeX 按文本和数学模式转义特殊字符。

本机数组中无法识别的元素在更新有效记录时继续保留。若整个值无法解析，页面保留原始存储值，并将本次修改留在内存中。支持 Web Locks 的浏览器会串行化多个标签页的阅读清单修改，并等待已排队的存储事件。浏览器跨标签存储事件的投递时序不提供事务保证。其他本机设置和不支持 Web Locks 的浏览器采用浏览器最后写入的结果。

阅读清单保存论文内容快照，因此未加载对应分片时仍能阅读。分片成功加载后，Worker 当前记录会按 paper ID 更新清单中的匹配项；已存在的 `Map` 项更新不改变顺序，并沿用同一 Web Lock 写入。导出窗口打开时固定其论文数组；之后开始的导出会读取已刷新内容。
