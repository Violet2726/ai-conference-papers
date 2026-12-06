# 验证

本地数据来自 2026-12-04 快照，包含 42 个分片、97,155 篇论文。验证日期为 2026-12-06，使用 Chrome 158、Windows WebKit 27.2 和 WSL Ubuntu 上的 Firefox 159。固定语料使用独立测试数据，并通过浏览器请求拦截提供。

当前静态语料指向本地 `main@f5affe8ef15b8ff7f1b7548f664d0477fd3128c6`，原始 manifest SHA-256 为 `d620c2c3be6578d5c865d1b29cbece2d576213bf7d2526f4b82249c1cadded7d`。生成目录和 `web/data-version.json` 记录相同 revision 与摘要。

## 验证命令

```sh
python -m pip install pytest jsonschema playwright==1.65.3 bibtexparser==2.1.0
python -m playwright install chromium
python -m http.server 8765 --bind 127.0.0.1 --directory web
python web/tools/check_fixture.py --channel chrome
python -m pytest -q tests/test_web_update.py
python web/tools/check_frontend.py --browser chrome --full
python web/tools/check_frontend.py --browser webkit
python -m pytest -q
python -m confpapers validate --complete
```

上述命令从仓库根目录运行。先在单独终端启动 HTTP 服务，再执行浏览器检查。

固定语料覆盖普通词、短语、AND/OR、前缀、连字符、破折号、组合重音、兼容字符、中文、公式、两个不同 ID 的引用键、保存范围恢复、失败重试、比较和导出。真实语料检查全部 gzip SHA-256、论文数、重复 ID 与引用键。当前检查 97,155 篇，重复 paper ID 为 0，重复 citekey 为 0。neurips-2026-FEc497vZlM 与 neurips-2026-wkb5E1ietO 的键分别为 p6e6575726970732d323032362d464563343937765a6c4d 与 p6e6575726970732d323032362d776b623545316965744f。反序导出和页面刷新后键保持稳定。独立 BibTeX 解析器确认两条目的标题、作者、特殊字符和数学内容。

搜索请求按队列串行发送，测试延迟 A 后立即提交 B，确认最终显示 B。队列不同时发送这两个请求，因此不会形成 B 先返回、A 后返回的实际顺序。双届 fixture 另从空浏览器上下文打开 `scope=neurips/2026,icml/2025`，分别暂停 B 成功、暂停后失败再重试：A 到达时列表只含 NeurIPS 2026 的 1 篇论文，计数显示“已检索 1/2 届 · 1 篇结果”，导出仍禁用，复制链接保留两届并在独立 context 恢复同一范围。B 成功后顺序为 `neurips-2026-fixture0`、`icml-2025-fixture`，导出窗口的范围、2 篇总数和相关度顺序与 JSON 文件一致；B 失败时 A 仍可读，重试成功后才开放导出。

导出 fixture 延迟 Worker 分批响应，覆盖取消、重开、批次失败和完成。三种结束方式均观察到对应 `export-end` 释放快照；打开窗口后把页面范围改为 ICML 2025，最终文件仍包含对话框打开时固定的两篇 ID。清单 fixture 在新届次未加载时可打开同 ID 的旧标题与摘要；数据加载后阅读器和清单转为当前 Worker 记录，JSON 导出也取当前标题与摘要，原两条成员及顺序不变。

比较 fixture 在 390×844 选三篇同届论文，按 Enter 移出中间项，焦点落在当前可见布局中相邻论文的移出按钮，accessible name 含题名；移出到一篇时关闭并把焦点交还给可重新加入的比较按钮。Tab、Shift+Tab、Esc、跨届与同届相同项开关、完整 CSV 字段均有断言。快捷键检查覆盖输入框 `/` 字面输入、正文 `/` 与 `?`、Ctrl+K、仅在结果行工作的 J/K、组合输入和 Shift+方向键文本选择。导航计数 0、2、12 在 320、390px 和 125% 根字号下均检查正文宽度及文字完整显示。

Chrome 全数据检查在 `main@f5affe8` 的 97,155 篇快照上验收 FeB4RAG（`sigir-2024-3626772.3657853`）：摘要以可读 GitHub 项目地址结尾且没有 HTML/跟踪包装；来源区只有 DOI 和独立 PDF；JSON 与 CSV 中 abstract、url、doi、pdf_url 均来自当前记录。真实 ICLR 2023 记录 `iclr-2023-r90KYcuB7JS` 的 `$r>0$` 与 LaTeX 数学命令在详情和 JSON 导出中保留。

本轮从独立 `main` 工作树固定 revision `f5affe8ef15b8ff7f1b7548f664d0477fd3128c6`，用完整数据重建 42 个分片、97,155 篇。测试运行器把同 revision 的本地数据文件映射给更新器的下载函数，因此完整校验与正式原子构建都执行了，但没有从远程 GitHub 下载。SIGIR 2024 的原始 JSONL 为 301 篇，SHA-256 为 `5bc5c50237d588323794e9ebee2a08e6f8912cd071e5984a3cb27058f1b3f563`。`tests/test_web_update.py` 注入下载、转换和发布中断，确认旧 manifest、分片和数据 pin 保持可读；重复快照幂等，重叠构建由文件锁串行化。线上 Action、远程下载耗时和部署未测。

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

定时同步工作流的唯一文件已放在 `main/.github/workflows/sync-from-main.yml`；`frontend` 不再保存副本。工作流由默认分支运行，读取一次固定的 main commit SHA 和该 commit 原始 manifest SHA-256。摘要未变时不更新指针；摘要变化时调用 frontend 现有更新器校验全部分片、篇数并完成原子构建，随后只将新的 `web/data-version.json` 定向提交到 `frontend`。本地测试覆盖相同摘要不更新、篇数相同但摘要改变时更新、构建失败时旧 pin 与 manifest 不变。当前 Actions 线上运行、远程分支保护和部署发布未验证；启用还需把前端更新器改动先合入 `frontend`，再把工作流合入默认 `main`，确认 Actions contents 写权限及分支保护允许该推送，并手动运行一次检查输出和前端 pin。 [GitHub Actions 定时事件](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
