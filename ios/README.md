# AI Conference Papers · iPhone

面向 iPhone 17、iOS 26 的 SwiftUI 应用。按需读取已发布的目录，在「账号与设置 → 论文数据」选择需要离线检索的会议和年份。收藏、笔记和本地 PDF 独立保存。以网页端相同的邮箱登录，可连接既有书库、模型、翻译任务和私有文件。

[获取构建](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ios.yml?query=branch%3Adev%2Fios) · [Windows 安装与续签](INSTALL.md) · [论文来源](https://github.com/Violet2726/ai-conference-papers/blob/sdk/docs/sources.md) · [检索规范](https://github.com/Violet2726/ai-conference-papers/blob/sdk/docs/schema.md)

## 使用

- 首次启动仅加载清单。检索时取回当前查询所需的公开分块，查询词保留在本机。下载选定届次后，可从检索页限定到已下载范围。离线范围包含书目、摘要、来源证据及共享位置索引，和同一快照的在线检索使用相同的全库统计。
- 「论文数据」显示下载前的预计大小、本机空间和临时缓存。可暂停、继续、检查新版本、核对现有内容，或变更离线范围。升级前原目录可用，新内容通过校验后切换。进入后台会暂停传输，返回后可继续。下载目录默认不使用蜂窝网络。清理目录不会删除私人书库或文件。
- 在检索页输入论文 ID、DOI、支持的论文链接或关键词。用 `title:"graph neural networks"` 限定标题短语，用 `abstract:retrieval -survey` 排除综述词。作者筛选匹配同一人。探索模式允许部分匹配。检索范围是 SDK 编入索引的字段，不含 PDF 正文。
- 在搜索栏粘贴网页检索链接，或用「检索操作 → 打开复核文件」导入 Web 或 SDK 的复核 JSON。只在本机比对目录指纹、结果和选文顺序，单列重复、缺失和超出检索范围的 ID。分享检索时可导出全部条件，或从已加载结果中选择最多 5,000 篇。请先确认检索词可公开。
- 点论文署名可查找相同姓名的论文，点主题可继续查找同一主题。结果沿用 SDK 匹配规则，不把相同署名视为同一身份。逐层返回可回到原论文和检索列表。
- 论文信息页可核对书目和摘要的出处、保存引用、打开原文或导入自己拥有的 PDF。PDF 在本机保留原始内容。分栏按版面自动选取阅读区域，失败时仍可自由缩放。查找可识别跨行断词和常见连字。选中文字可摘录到对应论文的笔记。在「笔记与标签」中可重新打开本机 PDF 的来源页，匹配唯一时高亮选文。
- 点阅读器顶部页码可浏览页面、章节、图表和公式。章节优先使用 PDF 书签。需要识别版面时，只在本机分析当前文档，可能有遗漏。公式预览取自原页，局部译稿的条目显示原文页码。查找、跳页与打开摘录后，按返回箭头可恢复上一个位置。跳转记录只保留在当前会话。
- 可从「文件」用 Papers 打开 PDF，或从「书库 → 离线 PDF」导入。题名匹配完全在本机进行，确认书目后可摘录到该论文。没有相应书目时可单独保存，以后长按本机原文选择「关联论文」。如需更正，选择「核对关联论文」。更改仅作用于这份原文，已有笔记和译本不会转移。
- 在论文的「更多操作 → 导出引用」中复制单篇引用，或在书库按标签、笔记或检索词缩小范围后批量导出。BibTeX、RIS 和 CSL JSON 的引用键与网页一致，只从当期公开书目取值。DOI 在采集日未能解析时，分享链接指向已核实的书目页。
- 邮箱登录与 Apple 个人签名相互独立。未登录的书库留在设备上。登录后可在「账号与设置」导入缺少的记录，并选择是否复制离线 PDF。复制文件只在本机进行，不会触发上传。多人或多端修改了同一笔记时，先核对冲突。备份 JSON 可与网页版交换，PDF 单独导出。
- 翻译需要登录、可用的 Web 服务和自选模型。核实原文发送权限和模型费用后再提交。提交中断时先核对回执。质量检查会展示服务核验过的页数和文本行数，可定位需核对的原文页并重译。自动检查不评估语义准确性，关键术语、数值和公式仍需对照原文。

## 工程边界

| 部分 | 责任 |
| --- | --- |
| `App/` | SwiftUI、PDFKit、Core Graphics、文件保护、Keychain 和现有云端 API 客户端 |
| `Sources/PapersCore/` | 原生分块存储与检索适配、阅读版面、书库事务、同步、备份、翻译契约 |
| [sdk](https://github.com/Violet2726/ai-conference-papers/tree/dev/sdk) | 数据、位置索引及 Python、Web、iOS 共用的 Rust 检索与引用核心 |
| [frontend](https://github.com/Violet2726/ai-conference-papers/tree/dev/frontend) | 既有邮箱认证、书库同步、模型、任务和私有文件 API |
| [services](https://github.com/Violet2726/ai-conference-papers/tree/dev/services) | 翻译、PDF 解析与重排、质量检查和任务产物 |

`Catalog.json` 固定开发所用的 SDK 提交及初始清单指纹。IPA 只附带 `App/CatalogSeed.json` 和静态链接的检索引擎，不含论文或索引。客户端读取 Web 同源的 `catalog.json` 与 `snapshots/<sha256>/`。目录版本可独立于应用更新。SDK 原始分块可直接读取。站点在 `catalog.json` 声明数据包版本后，相邻的缺失分块合并为一次请求，查询或中断恢复只取缺少的字节范围。下载内容以 SHA-256 去重，已选与待完成的范围各自保留引用。清理临时缓存会保留两者。旧快照的阅读位置与摘要译文不会直接套在新内容上。

个人书库和 PDF 独立于只读应用包。每个账号有自己的数据库、待同步修改、回执和文件目录。原文和译文按源文件 SHA-256、页码范围及任务区分。模型密钥、会话、私有文件、配对材料均不可提交。

## 构建与验证

`dev/ios` 为独立开发分支。在现有仓库旁创建独立工作树可保留其他分支的工作区。以下命令从 `dev/ios` 工作树根目录运行，示例中的 SDK 工作树应尚不存在。

```bash
git fetch origin dev/sdk
git worktree add --detach ../papers-sdk "$(python3 -c 'import json; print(json.load(open("Catalog.json"))["commit"])')"
# Debian 13 x86_64 的 Codex Cloud 首次配置
Scripts/prepare-linux.sh
export PATH="$HOME/.local/bin:$PATH"
Scripts/test-core.sh ../papers-sdk
```

Swift 6.2+、Python 3.12+ 和 rustup。SDK 固定 Rust 工具链和依赖锁。测试在独立 Python 环境构建 SDK，Swift 通过同一份 C 头文件静态链接核心。Linux 使用系统 SQLite 和 OpenSSL。iOS 使用系统 SQLite 和 CryptoKit，无外部 Swift 包。

需要扩大覆盖时，运行 `Scripts/test-core.sh ../papers-sdk --extended`。测试会从每届正式论文中按固定种子抽样，再比对 SDK 与 Swift 的总数、顺序、字段、Unicode 命中位置和分类统计。样本从已校验的 SDK 读取。

CI 在临时 PostgreSQL 17 上运行真实的 Swift 与 Web 书库事务，核验两端的 SDK 提交、WebAssembly 引用、并发笔记、备份和模型设置。若要本地复现，在编译核心后运行 `Scripts/test-web.sh ../frontend`。需要已完成 `npm run build` 的 `dev/frontend` 工作树、Node 24 和已初始化的**临时本机** PostgreSQL 测试库。仅在 shell 中提供 `ACP_TEST_DATABASE_URL`，不得使用线上库。脚本用站点自带的静态服务器在临时回环端口启动一次分块查询和完整下载，禁用网络后复核检索和缩小范围。它只写入独立测试账号，退出时清理。

GitHub Actions 在推送 `dev/ios` 和针对该分支的 PR 中验证目录、Swift 测试、Xcode 设备构建及 iPhone 17 模拟器交互。Xcode 26.6 环境在运行上述测试后可执行 `Scripts/apple.sh device` 与 `Scripts/apple.sh simulator`。模拟器预置经过校验的分块，应用通过 HTTPS 获取其余目录文件并生成真实下载记录。交互测试还会访问 ACL 公开论文。设备构建不需要 Apple 凭据。

验收局部翻译时，在 `dev/ios` 推送的最后一条提交消息加入 `[reader-check 运行编号]`。使用 `dev/services` 成功的 Uni-Retrieval 原文第 4–7 页公开评测，且 `public-model-evaluation` 产物尚未过期。CI 核对工作流、来源、页码和文件摘要后，仅在新模拟器中预置该论文的原文、译文和双语版，检查版本切换、离线重启与覆盖更新。

以对应提交的 Actions 结果和设备记录为准。绿色构建说明自动检查通过。免费签名、安装、续签和物理设备的耗时与内存需要在目标设备上另行验证。
