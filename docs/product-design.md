# 产品设计与研究

## 当前工作区

检索、会议浏览和阅读清单共享导航。论文列表以标题与作者为核心，论文 ID、DOI 和 OpenReview 链接可在已载入范围内精确定位。普通词、短语和 OR 沿用同一 Worker 语义；OR 先按命中词数、再按字段得分排序，作者短语不会跨越两个作者姓名。非空但没有可检索文字或数字的输入会在当前可见区域提示，不会退化成范围浏览；未收录的会议年份在用户确认有效范围前保留为未完成。多届加载期间，已就绪届次的结果仍可读，并标明已检索/目标届次数；保存搜索与复制链接使用同一目标范围，只有目标范围全部成功且有匹配项才可导出。会议年份详情把官方论文开放档案、录用日程和元数据来源分开展示，已知 ACL Anthology XML、AAAI OJS 和 DBLP SPARQL 来源归入对应组，未识别来源保留在“其他来源”；加载进度更新时保留展开状态、滚动与焦点。阅读清单缓存论文快照以支持离线阅读，届次数据载入后按稳定 ID 刷新内容并在提交时重新确认成员；已移除或清空的论文不会被旧响应重新加入。列表、阅读器前后篇与五种清单导出共享最近加入优先顺序。

首次提交搜索词但尚未载入语料时，首页的既有范围表单承接下一步，说明待查词和预选届次规模；确认范围后自动继续检索。独立的「管理数据」入口始终打开同一个范围面板，即使本机尚未加载任何届次也能浏览来源和选择范围。会议矩阵选择只设置明确范围，不把出发页遗留的查询和筛选附加到新届次；浏览器返回恢复原来的查询、条件与页码。移动检索把每页条数收进操作菜单，避免与排序、筛选争一行；关键词草稿与已提交词不同才保留条件标签。手机比较在摘要、作者和来源字段旁使用短题名定位论文，完整名称通过无障碍标签保留；摘要展开状态按论文 ID 在开关相同项和移除论文时继续保留。大清单分帧呈现，加入、移除或更新记录时保留未变卡片，避免整表重绘。届次更新时，阅读清单与比较集合都按稳定论文 ID 刷新为 Worker 当前记录，异步完成时只更新仍被选中的成员。收藏点击先固定加入或移除意图，锁内按目标更新而不再次反转。支持 Web Locks 的浏览器串行提交，存储事件按论文 ID 合并并修复并发快照；无锁时保留待确认意图并在后续事件中收敛。异步导出以一次打开的范围、排序和论文快照为单位；关闭或重开不会让旧任务操作新窗口。检索进程是 module Worker，需要 Safari 15+/Chrome 80+/Firefox 111+；旧引擎上无法启动时改用页面内检索并提示一次。

## 数据固定

前端不直接读 `main` 的最新数据。`data-version.json` 固定不可变 main commit 与原始 manifest SHA-256；当前 pin 为 `main@a54803b`，覆盖 42 个届次、97,155 篇论文，digest 为 `907c30c2c61aa3df3a669b078ce9e3e7c10ab637587926e617172dab97ab4d8f`。浏览器只读取构建目录中内容寻址的 gzip 分片。

唯一数据同步工作流 `main/.github/workflows/sync-from-main.yml` 由默认分支上的每日定时任务或手动触发运行。它固定一次 main commit，校验整份 manifest 和分片，并构建、测试 frontend；只有快照身份有变化时才提交 `frontend/data-version.json`。GitHub Actions 使用的 token 不会触发普通后续 Actions 工作流，因此消费者检查在 main 的同步工作流内完成。相同 manifest 出现在更新的 main commit 时，前端会推进 commit pin 和构建目录 revision，不重复翻译或维护另一套论文数据。加载前显示下载体积（全库约 52.3 MB，单届按分片计），加载进度按完成的分片计。

## 官方资料与转化

| 参考模式 | 对应问题 | 落地 |
| --- | --- | --- |
| Finder 的位置与范围、HIG 侧栏 | 用户需要区分「我在哪」与「我筛了什么」。 | 工作区导航常驻，桌面独立滚动的侧栏承担筛选；同一组筛选在窄屏进入底部弹层。 [Finder](https://support.apple.com/guide/mac-help/organize-your-files-in-the-finder-mchle9f0a1b2/mac) · [Sidebar](https://developer.apple.com/design/human-interface-guidelines/sidebars) |
| Spotlight 的快捷入口与可立即使用的结果、Quick Look 的预览 | 专业查询需要键盘直达，打开一篇论文后还要继续研究。 | 稳定搜索框，按组显示保存/最近搜索，结果支持 J/K、回车和 S。摘要阅读层沿用列表位置与焦点。 [Spotlight & Quick Look](https://support.apple.com/guide/mac-help/mchlp1008/mac) · [Searching](https://developer.apple.com/design/human-interface-guidelines/searching) |
| Safari Reader、Apple Machine Learning Research 和 Books | 长摘要需要稳定行长，论文标题与作者需要明确层级。 | 桌面阅读对话框、手机全屏阅读，提供两档字号，并在标题区提供原文和引用操作。 [Safari Reader](https://support.apple.com/guide/safari/sfri32632/mac) · [Apple Books](https://support.apple.com/guide/books/welcome/mac) · [Apple Machine Learning Research](https://machinelearning.apple.com/research/) |
| Notes 的集合、App Store 的分类入口 | 初访者缺少起点，重复检索需要可恢复的条件。 | 从研究主题开始，也可从真实会议年份查找。保存搜索包含筛选、排序与范围，以现有语料字段为准。 [Notes](https://support.apple.com/guide/notes/apd558a85438/mac) · [App Store 搜索](https://developer.apple.com/app-store/search/) |
| iPhone 比较页的同维度排列 | 需要逐项对照多篇论文，并追溯每条数据的来源。 | 宽屏使用表格，窄屏按字段分组逐篇显示；摘要可展开。桌面与手机使用相同的相同项开关，共同会议年份可在两种布局集中显示一次；CSV 始终保留全部字段。 [iPhone 比较](https://www.apple.com/iphone/compare/) |
| Apple 官网和 HIG 的文字层级、动态颜色与布局 | 高密度论文行需要明确的阅读顺序和同等可读的深色方案。 | 单强调色、实色内容、系统字体、克制边界；侧栏变移动导航，表格在局部滚动。 [Apple 官网](https://www.apple.com/) · [布局](https://developer.apple.com/design/human-interface-guidelines/layout) · [排版](https://developer.apple.com/design/human-interface-guidelines/typography) · [颜色](https://developer.apple.com/design/human-interface-guidelines/color) |
| Liquid Glass 的控制层、工具栏、Sheets | 跟随滚动时仍需可靠访问搜索、比较和条件控制。 | 顶栏适度半透明，内容和对话框用实色。比较工具栏加入顶栏布局流，筛选抽屉明确应用与取消。 [材质](https://developer.apple.com/design/human-interface-guidelines/materials) · [Liquid Glass](https://developer.apple.com/documentation/TechnologyOverviews/liquid-glass) · [工具栏](https://developer.apple.com/design/human-interface-guidelines/toolbars) · [Sheets](https://developer.apple.com/design/human-interface-guidelines/sheets) |
| Agency、进度、隐私与无障碍 | 用户需要知道何时加载、下载了多少、何时能恢复，以及数据保存在哪。 | 首访只请求目录。加载前显示下载体积（全库约 52.3 MB），加载进度按完成的分片计，操作可暂停和重试。保留本地键，显示存储与剪贴板失败反馈。 [设计原则](https://developer.apple.com/design/human-interface-guidelines/design-principles) · [进度](https://developer.apple.com/design/human-interface-guidelines/progress-indicators) · [隐私](https://www.apple.com/privacy/) · [无障碍](https://developer.apple.com/design/human-interface-guidelines/accessibility) |

参考 Apple 的设计视频核对跨设备导航、排版与材质的取舍。成品采用原创品牌、平台系统字体、原生 Web 控件与论文目录提供的主题字段。结果使用统一的连续列表，每页可选 20 或 50 篇。 [Design foundations](https://developer.apple.com/videos/play/wwdc2025/359/) · [Meet Liquid Glass](https://developer.apple.com/videos/play/wwdc2025/219/)

## 部署边界

Vercel 项目只部署 `frontend`，项目根目录为仓库根目录，构建先更新论文分片，再只发布 `dist/` 中的首页、论文数据、数据版本、前端模块、KaTeX 资源和许可证；构建工具和其他源码不进入静态产物。`vercel.json` 的忽略规则会跳过 `main`、`services` 等非产品分支，并跳过仅涉及 README、文档、测试、CI 或开发依赖清单的前端提交；无法比较提交时会继续构建。代码、数据版本、运行资源和部署配置变化仍触发构建。GitHub CI 对文档和测试的检查照常执行。main 的数据同步只在论文快照身份改变时更新消费者，因此 services 提交不会触发前端部署。

## 任务路径

1. 搜索或选研究主题 → 确认会议年份 → 自动执行原检索。
2. 会议浏览 → 选会议年份 → 在只包含该届的范围中继续筛选、分页或搜索；出发页的查询和条件可通过浏览器返回恢复。
3. 结果标题 → 摘要、完整作者和引用 → 上一篇/下一篇，或返回原列表位置。
4. 收藏 → 阅读清单 → 打开、移除、批量导出或确认清空。
5. 选择 2–5 篇 → 对照摘要与元数据 → 移出单篇、查看相同项或导出。
6. 保存搜索 → 从搜索框菜单恢复。显式分享链接可带检索范围。
7. 设置 → 外观、字号、本机数据与范围恢复。数据管理单独显示目录、进度和重试。
