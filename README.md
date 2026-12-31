# AI Conference Papers · iPhone

面向 iPhone 17、iOS 26 的 SwiftUI 应用。检索、查看摘要与证据、收藏、笔记和阅读本机 PDF 可离线使用。以网页端相同的邮箱登录，可连接既有书库、模型、翻译任务和私有文件。

[获取构建](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ios.yml?query=branch%3Aios) · [Windows 安装与续签](INSTALL.md) · [论文来源](https://github.com/Violet2726/ai-conference-papers/blob/sdk/docs/sources.md) · [检索规范](https://github.com/Violet2726/ai-conference-papers/blob/sdk/docs/schema.md)

## 使用

- 在检索页输入论文 ID、DOI、支持的论文链接或关键词。用 `title:"graph neural networks"` 限定标题短语，用 `abstract:retrieval -survey` 排除综述词。作者筛选匹配同一人。探索模式允许部分匹配。检索范围是 SDK 编入索引的字段，不含 PDF 正文。
- 在搜索栏粘贴网页检索链接，或用「检索操作 → 打开复核文件」导入 Web 或 SDK 的复核 JSON。只在本机比对目录指纹、结果和选文顺序，单列重复、缺失和超出检索范围的 ID。分享检索时可导出全部条件，或从已加载结果中选择最多 5,000 篇。请先确认检索词可公开。
- 论文信息页可核对书目和摘要的出处、保存引用、打开原文或导入自己拥有的 PDF。PDF 在本机保留原始内容。分栏按版面自动选取阅读区域，失败时仍可自由缩放。查找可识别跨行断词和常见连字。选中文字可摘录到对应论文的笔记。在「笔记与标签」中可重新打开本机 PDF 的来源页，匹配唯一时高亮选文。
- 点阅读器顶部页码可在缩略图与章节间切换。目录优先使用 PDF 自带的书签树。没有书签时，仅在打开章节列表后根据字体和排版识别标题。查找、跳页与打开摘录后，按返回箭头可恢复上一个位置。跳转记录只保留在当前会话。
- 可从「文件」用 Papers 打开 PDF，或从「书库 → 离线 PDF」导入。题名匹配完全在本机进行，确认书目后可摘录到该论文。没有相应书目时可单独保存，以后长按本机原文选择「关联论文」。
- 在论文的「更多操作 → 导出引用」中复制单篇引用，或在书库按标签、笔记或检索词缩小范围后批量导出。BibTeX、RIS 和 CSL JSON 的引用键与网页一致，只从当期公开书目取值。DOI 在采集日未能解析时，分享链接指向已核实的书目页。
- 邮箱登录与 Apple 个人签名相互独立。未登录的书库留在设备上。登录后可在「账号与设置」导入缺少的记录，并选择是否复制离线 PDF。复制文件只在本机进行，不会触发上传。多人或多端修改了同一笔记时，先核对冲突。备份 JSON 可与网页版交换，PDF 单独导出。
- 翻译需要登录、可用的 Web 服务和自选模型。核实原文发送权限和模型费用后再提交。提交中断时先核对回执。质量检查会展示服务核验过的页数和文本行数，可定位需核对的原文页并重译。自动检查不评估语义准确性，关键术语、数值和公式仍需对照原文。

## 工程边界

| 部分 | 责任 |
| --- | --- |
| `App/` | SwiftUI、PDFKit、Core Graphics、文件保护、Keychain 和现有云端 API 客户端 |
| `Sources/PapersCore/` | Swift 检索、命中证据、阅读版面、书库事务、同步、备份、翻译契约 |
| [sdk](https://github.com/Violet2726/ai-conference-papers/tree/sdk) | 论文记录、来源、检索算法和位置索引的发布源 |
| [frontend](https://github.com/Violet2726/ai-conference-papers/tree/frontend) | 既有邮箱认证、书库同步、模型、任务和私有文件 API |
| [services](https://github.com/Violet2726/ai-conference-papers/tree/services) | 翻译、PDF 解析与重排、质量检查和任务产物 |

`Catalog.json` 固定 SDK 提交、发布版与清单指纹。构建时将经校验的记录、词表和位置索引转换为只读 SQLite。手机首次启动无需下载目录。新目录随新构建交付。变更指纹前要核对 Web 和服务支持的版本，重跑 SDK 与跨端测试。旧快照的阅读位置与摘要译文不会直接套在新内容上。

个人书库和 PDF 独立于只读应用包。每个账号有自己的数据库、待同步修改、回执和文件目录。原文和译文按源文件 SHA-256、页码范围及任务区分。模型密钥、会话、私有文件、配对材料均不可提交。

## 构建与验证

`ios` 为独立分支。在现有仓库旁创建独立工作树可保留其他分支的工作区。以下命令从 `ios` 工作树根目录运行，示例中的 SDK 工作树应尚不存在。

```bash
git fetch origin sdk
git worktree add --detach ../papers-sdk "$(python3 -c 'import json; print(json.load(open("Catalog.json"))["commit"])')"
(cd ../papers-sdk && python3 -m confpapers verify)
# Debian 13 x86_64 的 Codex Cloud 首次配置
Scripts/prepare-linux.sh
export PATH="$HOME/.local/bin:$PATH"
Scripts/test-core.sh ../papers-sdk
```

Swift 6.2+、Python 3.12+。测试在隔离环境安装 SDK 生成测试向量所需的一个锁定依赖。Linux 使用系统 SQLite、zlib 和 OpenSSL。iOS 使用系统 SQLite、zlib 和 CryptoKit，无外部 Swift 包。完整目录及测试用小型语料均为构建产物，只有正式目录会打进应用。

需要扩大覆盖时，运行 `Scripts/test-core.sh ../papers-sdk --extended`。测试会从每届正式论文中按固定种子抽样，再比对 SDK 与 Swift 的总数、顺序、字段、Unicode 命中位置和分类统计。样本从已校验的 SDK 读取。

跨端验证可选运行 `Scripts/test-web.sh ../frontend`。需已安装依赖的 `frontend` 工作树、支持直接运行 TypeScript 的 Node 和已初始化的**临时本机** PostgreSQL 测试库。仅在 shell 中提供 `ACP_TEST_DATABASE_URL`，不得使用线上库。脚本写入独立测试账号并在退出时清理。

GitHub Actions 在推送 `ios` 和针对该分支的 PR 中验证目录、Swift 测试、Xcode 设备构建及 iPhone 17 模拟器交互。Xcode 26.6 环境可在生成目录后直接打开 `Papers.xcodeproj`，或运行 `Scripts/apple.sh device` 与 `Scripts/apple.sh simulator`。模拟器演练会访问 ACL 公开论文。设备构建不需要 Apple 凭据。

以对应提交的 Actions 结果和设备记录为准。绿色构建说明自动检查通过。免费签名、安装、续签和物理设备的耗时与内存需要在目标设备上另行验证。
