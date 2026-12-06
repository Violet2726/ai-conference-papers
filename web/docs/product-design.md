# 产品设计与研究

## 当前工作区

检索、会议浏览和阅读清单共享导航。论文列表以标题与作者为核心，检索范围由用户选择，摘要阅读和比较保留原文链接与引用。非空但没有可检索文字或数字的输入显示提示，不会退化成范围浏览；未收录的会议年份在用户确认有效范围前保留为未完成。多届加载期间，已就绪届次的结果仍可读，并标明命中和范围进度；只有目标范围全部成功且有匹配项才可导出。会议年份详情使用数据目录记录的来源、采集日期与字段覆盖。阅读清单缓存论文快照以支持离线阅读，届次数据载入后按稳定 ID 刷新内容且保留成员；列表、阅读器前后篇与五种清单导出共享最近加入优先顺序。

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
