# 验证

本地数据来自 2026-12-04 快照，包含 42 个分片、97,155 篇论文。验证日期为 2026-12-06，使用 Chrome 158、Windows WebKit 27.2 和 WSL Ubuntu 上的 Firefox 159。固定语料使用独立测试数据，并通过浏览器请求拦截提供。

## 验证命令

```sh
python -m pip install pytest jsonschema playwright==1.65.3 bibtexparser==2.1.0
python -m playwright install chromium
python -m http.server 8765 --bind 127.0.0.1 --directory web
python web/tools/check_fixture.py
python web/tools/check_frontend.py --browser chrome --full
python web/tools/check_frontend.py --browser webkit
python -m pytest -q
python -m confpapers validate --complete
```

上述命令从仓库根目录运行。先在单独终端启动 HTTP 服务，再执行浏览器检查。

固定语料覆盖普通词、短语、AND/OR、前缀、连字符、破折号、组合重音、兼容字符、中文、公式、两个不同 ID 的引用键、保存范围恢复、失败重试、比较和导出。真实语料检查全部 gzip SHA-256、论文数、重复 ID 与引用键。当前检查 97,155 篇，重复 paper ID 为 0，重复 citekey 为 0。neurips-2026-FEc497vZlM 与 neurips-2026-wkb5E1ietO 的键分别为 p6e6575726970732d323032362d464563343937765a6c4d 与 p6e6575726970732d323032362d776b623545316965744f。反序导出和页面刷新后键保持稳定。独立 BibTeX 解析器确认两条目的标题、作者、特殊字符和数学内容。

搜索请求按队列串行发送，测试延迟 A 后立即提交 B，确认最终显示 B。队列不同时发送这两个请求，因此不会形成 B 先返回、A 后返回的实际顺序。另注入失败响应，确认清空旧结果、禁止导出并提供重试。导出期间切换范围时，下载仍使用开始时的快照；两个不同范围的导出快照可交错读取且互不覆盖。

数据更新器用完整的本地上游快照运行，校验并在临时目录构建 42 个分片，共 97,155 篇，耗时 13.96 秒。测试注入下载中断和目录发布失败，验证旧目录仍可读。重复运行结果一致，重叠运行由文件锁串行化，只发布完整、各自按内容哈希寻址的分片，并清理未被新 manifest 使用的分片。此处以本地不可变提交模拟上游读取，未测量真实网络下载或线上构建。

## 性能样本

同一 Windows 主机、Chrome 158.0.8127.108、同一 2026-12-04 本地 manifest（42 届、97,155 篇）、静态服务器及全库范围。分别用 `git HEAD` 的前端文件和当前工作树；每个样本用新浏览器 context，浏览器缓存与本地存储为空，系统文件缓存不清理。冷启动从打开首页、加载默认 NeurIPS 届到可检索首批结果；全库查询时间从提交到第一页返回。每项 3 次，单位毫秒，中位数（范围）：

| 指标 | 改动前 HEAD | 当前工作树 |
| --- | ---: | ---: |
| 首届冷启动（首批 9,002 篇） | 972.5 (955.2–1,028.6) | 969.7 (926.7–1,006.9) |
| 加载全库（97,155 篇） | 9,824.3 (9,791.1–10,279.5) | 9,711.1 (9,699.5–10,315.8) |
| 全库 `multi-agent debate` | 145.8 (141.5–155.9) | 144.5 (144.3–158.5) |
| 全库 `multi agent debate` | 124.6 (118.2–139.4) | 118.8 (116.0–122.6) |
| 全库精确短语 `"multi-agent debate"` | 324.1 (322.7–333.3) | 327.3 (317.3–336.2) |

两版本结果数一致：两个普通查询各 84 篇且排序相同，精确短语 52 篇。当前本轮只改导航、范围状态和布局，搜索内核没有改动；三次样本显示查询中位数基本持平，短语范围有轻微重叠波动，不声称性能提升。

## 2026-12-06 范围、移动筛选与恢复

`#scope` 只表示本机载入进度（如“已载入 1/42 届”或“全库 42 届”）；结果栏单独显示本次检索范围及返回数。首次输入会保留原文，并在 URL 中记录查询；首次选择届次只设检索范围，不悄悄加会议、年份筛选。普通导航链接、复制链接和 Ctrl 点击使用同步后的查询状态。切换到更大范围时旧结果标明原范围，当前检索成功前禁用结果导出；清单仍按浏览器本地存储保留。

Chrome 158 的 390×844 手机视口，以同一实际记录（ACL 2024、检索 `retrieval augmented generation`、25 篇、每页 20 篇）对比本地改动前后首篇标题顶端：532.4px → 469.2px，提前 63.2px。改后范围状态与结果数同排；“在全部已载入论文中检索”和每页条数收进“更多”，移动端保留底部分页。图像是改前 [mobile-results-before-a3.png](screenshots/mobile-results-before-a3.png) 与改后 [mobile-results-after-a3.png](screenshots/mobile-results-after-a3.png)。比较 fixture 同时检查 320px 横向重排。此差值来自同数据同浏览器的一次配对截图，不是多轮性能统计。

移动筛选原先由通用 dialog 和抽屉各自排下一帧焦点回调。现移除重复回调，并在统一恢复帧再次检查焦点；WebKit 关闭 dialog 时会暂时把焦点放到 `main`，按浏览器回退状态返回原触发器。fixture 真实按 Enter 应用、Esc 取消、立即用指针加入比较，并在关闭事件中把焦点移到搜索框验证不会被抢回。

固定 fixture 现覆盖两种首次查询入口、输入法组合阶段的 Enter、带条件的导航与复制链接、筛选抽屉重复应用/取消/焦点回归、在关闭恢复范围记忆后重新加载 Worker、翻页与导出，以及加载全库期间旧结果归属和禁用导出。搜索请求按队列串行，因此慢 A 与随后 B 不会逆序完成；fixture 用延迟响应验证最终只显示当前 B。该队列保证不产生“慢 A 晚于快 B 返回”的实际响应顺序。

## 截图与待验收

- [390px 手机比较](screenshots/mobile-comparison-current.png)
- [1440px 桌面阅读](screenshots/desktop-reader-current.png)

Chrome 检查了 320、390、768 和 1440px 的浅色及深色导航、阅读、比较和导出布局，查看了手机比较与桌面阅读截图。Chrome 实际 200% 浏览器缩放下，首页和结果没有页面级横向溢出。Windows WebKit 与 WSL Firefox 均完成固定搜索语义和移动比较检查，完整回归也已在 Chrome 与 WSL Firefox 运行。真实 iOS/macOS Safari、手机软键盘、真实中文输入法和屏幕阅读器尚未验收。当前验证不能证明 WCAG 2.2 AA 全面合规。Windows 原生 Firefox 的浏览器运行环境仍不可用。

GitHub 定时事件只从默认分支运行。远程 HEAD 当前指向 `main`，本次工作位于 `frontend`。要启用定时同步，维护者需要把 `.github/workflows/sync-from-main.yml` 放到默认分支，确认 Actions 具有对 `frontend` 的 contents 写权限且分支保护允许推送。随后在 Actions 手动运行该工作流，核对比较的 manifest 摘要、`frontend` 的 `web/data-version.json` 以及后续一次定时运行。这里仅完成本地实现与测试。 [GitHub Actions 定时事件](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
