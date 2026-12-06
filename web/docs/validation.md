# 验证

验证日期为 2026-12-06。真实语料含 42 个分片、97,155 篇论文；固定语料通过 Playwright 路由拦截提供。当前环境使用 Chrome 158.0.8127.108（Playwright 1.65.2）和 Windows WebKit 27.2。Firefox 启动尝试返回 `spawn UNKNOWN`，本轮未形成 Firefox 验收结果。

当前静态语料指向本地 `main@f5fbfbe3daa08740befdc80bea181b82a9ece580`，原始 manifest SHA-256 为 `907c30c2c61aa3df3a669b078ce9e3e7c10ab637587926e617172dab97ab4d8f`。生成目录和 `web/data-version.json` 记录相同 revision 与摘要；`web/assets/manifest.json` 保留每届来源、采集日期、轨道、字段覆盖和原始 JSONL SHA-256。

## 验证命令

```sh
python -m pip install pytest jsonschema playwright==1.65.2 bibtexparser==2.1.0
python -m playwright install chromium
python -m http.server 8765 --bind 127.0.0.1 --directory web
python web/tools/check_fixture.py --channel chrome
python web/tools/check_fixture.py --browser webkit
python -m pytest -q tests/test_web_update.py
python web/tools/check_frontend.py --browser chrome --full
python web/tools/check_frontend.py --browser webkit
python -m pytest -q
python -m confpapers validate --complete
```

上述命令从仓库根目录运行。先在单独终端启动 HTTP 服务，再执行浏览器检查。

固定语料覆盖普通词、短语、AND/OR、前缀、标点与纯 emoji、空白浏览、Unicode、数学题名、不同范围历史、无效会议年份确认、双届加载失败恢复、清单五种格式顺序、并发加入、比较键盘连续性与导出取消。Chrome 和 WebKit fixture 均通过。真实语料检查全部 gzip SHA-256、论文数、重复 ID 与引用键；97,155 篇中重复 paper ID 为 0，重复 citekey 为 0。CLI 与 Web 对 `neurips-2026-FEc497vZlM`、`neurips-2026-wkb5E1ietO` 生成同一键，分别为 `p6e6575726970732d323032362d464563343937765a6c4d` 与 `p6e6575726970732d323032362d776b623545316965744f`。单篇、反序、批量导出键一致。独立 `bibtexparser` 读取两条目并核对标题、作者；另验证了普通文本 LaTeX 转义和数学环境内容。

清单并发测试复现了 Chromium 标签页各自的 `localStorage` 镜像可能晚于 Web Lock 交接：第二个写入偶尔会基于旧镜像覆盖第一个。实现现保留每个 paper ID 的待确认操作，在另一标签的存储事件到达时按 ID 合并并修复，不改现有存储格式。加锁的双标签“同时加入不同论文”回归连续 20/20 保存两条 ID，最新 Chrome 全量回归也通过。Web Locks 与存储事件仍不构成跨所有浏览器的事务保证；真机 Safari 未测。

搜索请求按队列串行发送，测试延迟 A 后立即提交 B，确认最终显示 B；该队列不形成 B 先返回、A 后返回的实际 Worker 响应顺序。双届 fixture 从空浏览器上下文打开 NeurIPS 2026 和 ICML 2025，确认 A 返回后可读且显示 `已检索 1/2 届 · 1 篇结果`，导出禁用，复制链接保留两届并能在新 context 恢复。B 成功后搜索与导出 ID 顺序相同；B 失败时 A 仍可读，重试成功后开放导出。另测范围含 `NeurIPS 2099` 时维持未收录提示，用户确认后 URL、查询与导出统一到可用届次。非空标点或 emoji 不会退化为全范围结果，空白仍可按范围浏览。

导出 fixture 延迟 Worker 分批响应，覆盖取消、重开、批次失败和完成。三种结束方式均观察到对应 `export-end` 释放快照；打开窗口后把页面范围改为 ICML 2025，最终文件仍包含对话框打开时固定的两篇 ID。清单 fixture 在新届次未加载时可打开同 ID 的旧标题与摘要；数据加载后阅读器和清单转为当前 Worker 记录，JSON 导出也取当前标题与摘要，原两条成员及顺序不变。

发布窗口 fixture 用旧目录 A、新目录 B 的同篇数更正版本模拟旧分片 404。旧 NeurIPS 结果仍可阅读；阅读器提供兑现的“更新目录并恢复此论文”。用户触发后页面重读目录、重建 Worker，并由链接恢复查询、双届范围和 `#paper`；清单保留成员但刷新成当前论文，后续 JSON 导出只含 B 版两届内容。该结果只证明本地重放，不代表生产环境发生过发布事故。

比较 fixture 在 390×844 选三篇同届论文，按 Enter 移出中间项，焦点落在当前可见布局中相邻论文的移出按钮，accessible name 含题名；移出到一篇时关闭并把焦点交还给可重新加入的比较按钮。Tab、Shift+Tab、Esc、跨届与同届相同项开关、完整 CSV 字段均有断言。快捷键检查覆盖输入框 `/` 字面输入、正文 `/` 与 `?`、Ctrl+K、仅在结果行工作的 J/K、组合输入和 Shift+方向键文本选择。导航计数 0、2、12 在 320、390px 和 125% 根字号下均检查正文宽度及文字完整显示。

Chrome 全数据检查在当前 97,155 篇快照验收 FeB4RAG（`sigir-2024-3626772.3657853`）：摘要以可读 GitHub 项目地址结尾且没有 HTML/跟踪包装；来源区只有 DOI 和独立 PDF；JSON 与 CSV 中 abstract、url、doi、pdf_url 均来自当前记录。Kinetix（`iclr-2025-zCxGCdzreM`）主页和 OpenReview 相同目标合并成一个 OpenReview 链接，PDF 保持独立。ICLR 2026 的 SOG 论文原始 JSONL、阅读器及 JSON 保留 `$<SOG_k>$: One LLM Token for Explicit Graph Structural Understanding`，标题依据[论文 arXiv 原文](https://arxiv.org/abs/2602.01771)修正。真实 ICLR 2023 记录 `iclr-2023-r90KYcuB7JS` 的 `$r>0$` 与 LaTeX 数学命令在详情和 JSON 导出中保留。会议年份面板显示来源 URL、采集日期和字段覆盖；NeurIPS 2026 标明当前来源为官方录用日程，目录未列正式论文集来源。

`main` 本地提交 `f5fbfbe3daa08740befdc80bea181b82a9ece580` 的原始 manifest SHA-256 为 `907c30c2c61aa3df3a669b078ce9e3e7c10ab637587926e617172dab97ab4d8f`；`web/data-version.json` 与生成目录匹配。更新器通过本地文件映射读取该提交并执行完整临时构建和原子切换，没有远程 GitHub 下载。ICLR 2026 JSONL 保持 5,353 篇，修正后 SHA-256 为 `9d8ab875f3dcdcd4a5faa202387b0c13484848ded1616fbd770b250dece342d4`。前端 47 个 pytest、数据/CLI 46 个 pytest、`python -m confpapers validate --complete` 检查 42 文件和 97,155 条记录，均通过。`tests/test_web_update.py` 注入下载、转换和发布中断，确认上一份 manifest、分片和 pin 仍完整；重复更新幂等，重叠构建由文件锁串行化。线上 Action 与部署未测。

## 性能样本

同一 Windows 主机、Chrome 158.0.8127.108、同一 `main@f5fbfbe` 语料（42 届、97,155 篇）、同一本地静态服务器。对照前端 `frontend@9988529` 与最终本地提交 `frontend@6780e9d`；每个样本使用全新 Playwright 浏览器 context，缓存和本地存储为空，未清理操作系统文件缓存。冷启动从打开链接到 NeurIPS 2026 第一批 `diffusion` 结果可读；全库加载从已加载首届扩展至 42/42；查询通过真实输入框提交；详情计时从打开论文到正文可见。各项 3 次，毫秒，中位数（范围）：

| 指标 | 改动前 `frontend@9988529` | 最终提交 `frontend@6780e9d` |
| --- | ---: | ---: |
| 冷启动首批检索 | 932.2 (911.7–936.0) | 858.4 (817.3–874.3) |
| 从首届扩展到全库 | 7,138.2 (6,806.1–8,649.5) | 6,938.4 (6,830.2–7,128.1) |
| 全库 `retrieval augmented generation`（1,143 篇） | 90.5 (89.5–91.8) | 91.8 (89.0–92.7) |
| 全库精确短语 `"high-dimensional spheres"`（1 篇） | 196.6 (195.2–198.0) | 198.5 (197.0–198.6) |
| 全库 `multi-agent debate`（84 篇） | 91.2 (90.9–93.1) | 92.5 (89.7–93.8) |
| 无研究方向论文详情（`aaai-2023-26681`） | 44.7 (44.3–45.0) | 45.0 (44.8–45.2) |
| 首次展示公式详情（`iclr-2023-r90KYcuB7JS`） | 43.2 (41.2–45.3) | 43.3 (41.9–44.0) |

结果数量一致。Resource Timing 报告 KaTeX CSS/JS 传输大小约 23,635/275,714 字节，当前样本还加载 26,572 与 16,740 字节的公式字体。首批检索中位数约 0.86 秒；目前没有证据表明延后 KaTeX 会带来可感知收益，因此不增加懒加载器。查询和详情中位数差异约 1–2ms，低于本组波动，本轮不声称搜索性能提升。`performance.memory.usedJSHeapSize` 在全库加载后中位数为 HEAD 8.5MB（7.1–8.7）和最终工作树 9.3MB（6.4–18.8）；该 API 未强制垃圾回收且波动较大，不能作为精确常驻内存结论。无研究方向论文详情约 45ms，未显示需要调整相关论文扫描或索引。

## 2026-12-06 范围、移动筛选与恢复

`#scope` 只表示本机载入进度（如“已载入 1/42 届”或“全库 42 届”）；结果栏单独显示本次检索范围及返回数。首次输入会保留原文，并在 URL 中记录查询；首次选择届次只设检索范围，不悄悄加会议、年份筛选。普通导航链接、复制链接和 Ctrl 点击使用同步后的查询状态。切换到更大范围时旧结果标明原范围，当前检索成功前禁用结果导出；清单仍按浏览器本地存储保留。

Chrome 158 的 390×844 视口，ACL 2024、`retrieval augmented generation`、25 篇结果、每页 20 篇、无比较栏。HEAD 与当前工作树各用 3 个新 context；首篇标题距视口顶部均为 490.8px → 478.5px（中位数，样本范围均为 0px），页面 scrollWidth 维持 390px。此配对只说明当前导航与结果状态排布的视觉变化，不是搜索性能提升。手机检索截图见 [2026-12-06-mobile-search.png](screenshots/2026-12-06-mobile-search.png)。

移动筛选原先由通用 dialog 和抽屉各自排下一帧焦点回调。现移除重复回调，并在统一恢复帧再次检查焦点；WebKit 关闭 dialog 时会暂时把焦点放到 `main`，按浏览器回退状态返回原触发器。fixture 真实按 Enter 应用、Esc 取消、立即用指针加入比较，并在关闭事件中把焦点移到搜索框验证不会被抢回。

固定 fixture 现覆盖两种首次查询入口、输入法组合阶段的 Enter、带条件的导航与复制链接、筛选抽屉重复应用/取消/焦点回归、在关闭恢复范围记忆后重新加载 Worker、翻页与导出，以及加载全库期间旧结果归属和禁用导出。搜索请求按队列串行，因此慢 A 与随后 B 不会逆序完成；fixture 用延迟响应验证最终只显示当前 B。该队列保证不产生“慢 A 晚于快 B 返回”的实际响应顺序。

## 本轮截图和设备边界

- [390px 手机检索](screenshots/2026-12-06-mobile-search.png)
- [390px 手机比较](screenshots/2026-12-06-mobile-compare.png)
- [390px 手机公式阅读](screenshots/2026-12-06-mobile-reader.png)
- [1440px 桌面会议浏览](screenshots/2026-12-06-desktop-browse.png)
- [1440px 桌面来源与覆盖详情](screenshots/2026-12-06-desktop-edition-sources.png)
- [1440px 桌面公式阅读](screenshots/2026-12-06-desktop-reader.png)
- [1440px 桌面阅读清单](screenshots/2026-12-06-desktop-reading-list.png)

这些截图均由当前本地代码、同一语料和 Playwright Chrome 158 生成并逐张检查。Chrome fixture 检查 320、390、768 和 1440 CSS px；当前桌面与移动浏览器回归检查浅/深主题、键盘、减少动态效果、导航、阅读、比较和导出。真实 iOS/macOS Safari、手机软键盘、真实中文输入法、200% 系统缩放和屏幕阅读器未在物理设备验收；本地浏览器检查也不等于 WCAG 2.2 AA 全面合规。Firefox 在本机启动返回 `spawn UNKNOWN`，因此本轮不报告 Firefox 通过。

定时同步工作流的唯一文件已放在 `main/.github/workflows/sync-from-main.yml`；`frontend` 不再保存副本。工作流由默认分支运行，读取一次固定的 main commit SHA 和该 commit 原始 manifest SHA-256。摘要未变时不更新指针；摘要变化时调用 frontend 现有更新器校验全部分片、篇数并完成原子构建，随后只将新的 `web/data-version.json` 定向提交到 `frontend`。本地测试覆盖相同摘要不更新、篇数相同但摘要改变时更新、构建失败时旧 pin 与 manifest 不变。当前 Actions 线上运行、远程分支保护和部署发布未验证；启用还需把前端更新器改动先合入 `frontend`，再把工作流合入默认 `main`，确认 Actions contents 写权限及分支保护允许该推送，并手动运行一次检查输出和前端 pin。 [GitHub Actions 定时事件](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
