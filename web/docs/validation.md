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

同一 Windows 主机、Chrome 158、同一数据及 390px 视口，分别运行改动前 HEAD 和当前工作树。冷启动从导航到首批论文可检索，比较时间从点击到弹层可见。查询时间从提交 Worker 请求到返回第一页，单位为毫秒，均为单次样本。

| 指标 | 改动前 | 当前 |
| --- | ---: | ---: |
| 冷启动并加载首届 | 557 | 995 |
| 全库 diffusion | 471 | 221 |
| 全库 multi-agent debate | 145 | 84 |
| 全库 multi agent debate | 202 | 85 |
| 全库精确短语 | 144 | 301 |
| 手机比较打开 | 38 | 51 |

从真实首页推荐选择“多智能体辩论”，加载 NeurIPS 2026 后命中 15 篇。相同范围中 multi-agent debate 与 multi agent debate 均为 15 篇，完整排序一致，精确短语 multi-agent debate 为 6 篇。全库两个普通查询均为 84 篇，完整排序一致，精确短语为 52 篇。冷启动耗时增加，精确短语查询也变慢。本机单次样本不构成性能保证。

## 截图与待验收

- [390px 手机比较](screenshots/mobile-comparison-current.png)
- [1440px 桌面阅读](screenshots/desktop-reader-current.png)

Chrome 检查了 320、390、768 和 1440px 的浅色及深色导航、阅读、比较和导出布局，查看了手机比较与桌面阅读截图。Chrome 实际 200% 浏览器缩放下，首页和结果没有页面级横向溢出。Windows WebKit 与 WSL Firefox 均完成固定搜索语义和移动比较检查，完整回归也已在 Chrome 与 WSL Firefox 运行。真实 iOS/macOS Safari、手机软键盘、真实中文输入法和屏幕阅读器尚未验收。当前验证不能证明 WCAG 2.2 AA 全面合规。Windows 原生 Firefox 的浏览器运行环境仍不可用。

GitHub 定时事件只从默认分支运行。远程 HEAD 当前指向 `main`，本次工作位于 `frontend`。要启用定时同步，维护者需要把 `.github/workflows/sync-from-main.yml` 放到默认分支，确认 Actions 具有对 `frontend` 的 contents 写权限且分支保护允许推送。随后在 Actions 手动运行该工作流，核对比较的 manifest 摘要、`frontend` 的 `web/data-version.json` 以及后续一次定时运行。这里仅完成本地实现与测试。 [GitHub Actions 定时事件](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
