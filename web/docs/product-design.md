# 产品设计与研究

## 改造前审计

在 `frontend` 分支运行原站，读取前端、Python 构建脚本、部署配置、同步工作流和论文 schema。浏览器使用本地真实快照，共 97,155 篇、42 个分片。原站已有原生 Web、单强调色、分页、KaTeX 和本机清单等基础。

| 优先级 | 观察到的问题 | 设计目标 |
| --- | --- | --- |
| P0 | 首屏同时要求理解「分片」、加载和搜索，空状态主按钮优先加载全库。直接打开未加载论文时只提供全库下载。 | 允许直接输入问题，再明确选择最小范围。根据稳定 ID 与目录定位一届。 |
| P0 | 加载时骨架替换可用结果，旧版多词检索还会长时间占用主线程。 | 增量显示已完成数据，保持正在阅读的内容可用，将解析和检索移到 Worker。 |
| P0 | 搜索建议鼠标优先，移动抽屉会继承加载区，部分弹层没有可靠的焦点恢复。 | 使用可聚焦按键、原生对话框、暂存筛选和明确的输入法保护。 |
| P1 | 数据管理、筛选、会议矩阵集中在侧栏。收藏清单位于长结果列表之后。 | 给检索、会议浏览与个人清单可直接到达的位置。 |
| P1 | 多层卡片和重复操作挤压标题、作者与摘要。比较中隐藏的相同项无法在视图中查看。 | 用连续论文行强化阅读顺序，给比较项稳定的列宽并提供显示相同项。 |
| P2 | 英文结果统计、固定总量、字符图标与循环主题切换降低可理解性。 | 使用统一中文操作语言、目录动态统计、原创图标和三个明确的外观选项。 |

## 官方资料与转化

| 参考模式 | 对应问题 | 落地 |
| --- | --- | --- |
| Finder 的位置与范围、HIG 侧栏 | 用户需要区分「我在哪」与「我筛了什么」。 | 工作区导航常驻，桌面独立滚动的侧栏承担筛选；同一组筛选在窄屏进入底部弹层。 [Finder](https://support.apple.com/guide/mac-help/organize-your-files-in-the-finder-mchle9f0a1b2/mac) · [Sidebar](https://developer.apple.com/design/human-interface-guidelines/sidebars) |
| Spotlight 的快捷入口与可立即使用的结果、Quick Look 的预览 | 专业查询需要键盘直达，打开一篇论文后还要继续研究。 | 稳定搜索框，按组显示保存/最近搜索，结果支持 J/K、回车和 S。摘要阅读层沿用列表位置与焦点。 [Spotlight & Quick Look](https://support.apple.com/guide/mac-help/mchlp1008/mac) · [Searching](https://developer.apple.com/design/human-interface-guidelines/searching) |
| Safari Reader 的排版、Apple Developer 的技术内容、Books 的字号与图书馆 | 长摘要需要稳定的行长；收藏应是独立可回访的工作区。 | 桌面阅读对话框、手机全屏阅读，限制摘要行宽，提供两档字号。清单可直接导航、离线浏览和批量导出。 [Safari Reader](https://support.apple.com/guide/safari/sfri32632/mac) · [Apple Books](https://support.apple.com/guide/books/welcome/mac) · [Apple Developer Design](https://developer.apple.com/design/) |
| Notes 的集合、App Store 的分类入口 | 初访者缺少起点，重复检索需要可恢复的条件。 | 从研究主题开始，也可从真实会议年份查找。保存搜索包含筛选、排序与范围，以现有语料字段为准。 [Notes](https://support.apple.com/guide/notes/apd558a85438/mac) · [App Store 搜索](https://developer.apple.com/app-store/search/) |
| iPhone 比较页的同维度排列 | 需要逐项对照多篇论文，并追溯每条数据的来源。 | 固定属性列及标题表头，元数据、摘要、原文分组，相同元数据可展开，导出完整内容。 [iPhone 比较](https://www.apple.com/iphone/compare/) |
| Apple 官网和 HIG 的文字层级、动态颜色与布局 | 高密度论文行需要明确的阅读顺序和同等可读的深色方案。 | 单强调色、实色内容、系统字体、克制边界；侧栏变移动导航，表格在局部滚动。 [Apple 官网](https://www.apple.com/) · [布局](https://developer.apple.com/design/human-interface-guidelines/layout) · [排版](https://developer.apple.com/design/human-interface-guidelines/typography) · [颜色](https://developer.apple.com/design/human-interface-guidelines/color) |
| Liquid Glass 的控制层、工具栏、Sheets | 跟随滚动时仍需可靠访问搜索、比较和条件控制。 | 顶栏适度半透明，内容和对话框用实色。比较工具栏加入顶栏布局流，筛选抽屉明确应用与取消。 [材质](https://developer.apple.com/design/human-interface-guidelines/materials) · [Liquid Glass](https://developer.apple.com/documentation/TechnologyOverviews/liquid-glass) · [工具栏](https://developer.apple.com/design/human-interface-guidelines/toolbars) · [Sheets](https://developer.apple.com/design/human-interface-guidelines/sheets) |
| Agency、进度、隐私与无障碍 | 用户需要知道何时加载、下载了多少、何时能恢复，以及数据保存在哪。 | 首访只请求目录。加载进度按完成的分片计，操作可暂停和重试。保留本地键，显示存储与剪贴板失败反馈。 [设计原则](https://developer.apple.com/design/human-interface-guidelines/design-principles) · [进度](https://developer.apple.com/design/human-interface-guidelines/progress-indicators) · [隐私](https://www.apple.com/privacy/) · [无障碍](https://developer.apple.com/design/human-interface-guidelines/accessibility) |

参考 Apple 的设计视频核对跨设备导航、排版与材质的取舍。成品采用原创品牌、平台系统字体、原生 Web 控件与论文目录提供的主题字段。结果使用统一的连续列表，每页可选 20 或 50 篇。 [Design foundations](https://developer.apple.com/videos/play/wwdc2025/359/) · [Meet Liquid Glass](https://developer.apple.com/videos/play/wwdc2025/219/)

## 任务路径

1. 搜索或选研究主题 → 确认会议年份 → 自动执行原检索。
2. 会议浏览 → 选会议年份 → 在该届结果中继续筛选、分页或搜索。
3. 结果标题 → 摘要、完整作者和引用 → 上一篇/下一篇，或返回原列表位置。
4. 收藏 → 阅读清单 → 打开、移除、批量导出或确认清空。
5. 选择 2–5 篇 → 对照摘要与元数据 → 移出单篇、查看相同项或导出。
6. 保存搜索 → 从搜索框菜单恢复。显式分享链接可带检索范围。
7. 设置 → 外观、字号、本机数据与范围恢复。数据管理单独显示目录、进度和重试。
