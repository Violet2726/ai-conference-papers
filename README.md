# AI Conference Papers

[在线检索](https://ai-conference-papers-web.vercel.app/) · [Agent SDK](https://github.com/Violet2726/ai-conference-papers/tree/sdk) · [可选翻译服务](https://github.com/Violet2726/ai-conference-papers/tree/services)

[English](README.en.md) · [界面与交互](docs/design-system.md) · [第三方声明](docs/third-party-notices.md) · [署名与来源](docs/data-disclaimer.md)

在浏览器中检索 AI 会议论文，核对出处，比较候选，整理阅读清单，导出文献。无需账号、模型或常驻检索服务。界面有中文与英文，论文保留来源语言。

![查找 AI 会议论文，按年份浏览会议](docs/images/home.png)

## 第一次使用

直接打开[在线站点](https://ai-conference-papers-web.vercel.app/)即可使用。需要断网阅读时，进入“设置 → 离线与服务”安装离线目录。也可以用 Git、Node.js 24 和 Python 3.12 在本机运行。

~~~sh
git clone --depth 1 --branch frontend https://github.com/Violet2726/ai-conference-papers.git papers-web
cd papers-web
npm ci
npm run build
python -B tools/serve.py --open
~~~

本地地址为 `http://127.0.0.1:8765/`。按 Ctrl+C 关闭。网页使用 Worker、Web Crypto 和浏览器存储，请通过本机 HTTP 或 HTTPS 打开。直接双击 HTML 无法运行。

- **找一篇**。可直接粘贴完整题名、DOI、论文 ID 或来源链接。ICLR 论文集的条目页、PDF 链接和对应的 OpenReview 地址均可用。结果列表和阅读页标出匹配的题名片段。点放大镜选择“题名”可按连续词序查找，也适用于含引号、星号或 `OR` 的标题。打开 `acl-2024-long.585` 试读 RAGTruth。
- **查一个主题**。键入 `retrieval augmented generation`。默认要求各词都命中，可以分布在不同字段。检索词可能只出现在作者、摘要或研究方向中，结果行会给出对应线索。加双引号查连续短语，`title:"retrieval augmented generation"` 只查题名。单词后加星号查前缀。姓名链接可在新标签页打开同名检索。长署名可在名单内查找，序号保留原始顺序。要在这批结果中限定作者，在筛选里输入姓名。仅凭同名无法确认身份。
- **从问题找候选**。点“主题探索”，输入英文研究问题。系统会在题名、摘要和主题中找部分匹配。展开结果数下方的说明，可查看实际检索词与未收录词。会议、作者和年份筛选依然生效。综合检索无结果时也可保留这些条件，主动切换到主题探索。
- 在筛选中开启“扩展英文缩写”，可以同时查找 DPO 等缩写及其全称。结果上方列出本次采用的全称。只想查原词时可关闭扩展，或在综合检索中给原词加双引号。
- **核对署名**。点放大镜选“作者”。姓名可换序，也可省略重音。查询 `Scholkopf Bernhard` 会显示论文上的 `Bernhard Schölkopf`。同名结果需逐条核对。按原顺序精确查找可用 `author:"Wei Li"`。
- **浏览会议**。从首页选择年份和会议，或在会议浏览中查看各届收录量。选择“有摘要的论文”后，表格和届次详情都会按此范围打开。0 表示有书目但没有对应摘要，横线表示未收录该届。
- **组合届次**。在会议浏览点“多选届次”，或在结果筛选中点“选择届次”。例如只选 ACL 2024 与 ICML 2025。点会议名或年份可选整行或整列。键盘用方向键移动，空格选择，Tab 离开表格。确定后仅替换会议和年份筛选，其他条件保留。
- **连续阅读**。用 Ctrl 或 ⌘ 加 K 定位搜索框。题名获得焦点后，用上下方向键或 J、K 移动，宽屏按空格预览，回车打开，X 加入比较。按 Esc 返回。字母快捷键可在设置中关闭。点摘要旁的荧光笔可切换全部高亮与仅标记当前位置，箭头逐处跳转。选中原句可摘录到笔记，公式保留原始 TeX。摘要中的显式 HTTPS 链接可在新标签页打开。开启历史记录后，可在同一标签页切换到会议或阅读清单，再点“论文检索”返回已提交的条件、页码和阅读位置。点书本标志可开始新检索。删除该条检索后只打开论文本身。读完后可手动标为已读。收藏中可以只看未读。
- **复核与导出**。跨检索最多选择五篇。比较时可并排查看摘要、已有的机译或本机笔记。表格放不下全部论文时，可固定首篇，逐篇对照。点题名按选择顺序阅读，回到比较后可导出公开复核文件。单篇引用可复制带出处的纯文本简引。批量导出支持 BibTeX、RIS、CSL JSON、CSV 和 JSONL。分享检索可以附上当前论文。打开 `review` 文件会先核对指纹和条件，列出重复、未收录和范围外的论文。不同快照只能主动重查，复核不会自动收藏。
- **接收 Agent 的清单**。在“更多”中选“打开复核文件”。宽屏也可从阅读清单侧栏打开。按文件顺序核对原检索条件与标记，在清单内查找可进一步缩小范围。导出当前清单的复核文件会保留原公开条件与筛出的 ID，省略文件说明和清单内查找词。跨检索比较生成的复核文件只限定 ID。

[当前目录](data-version.json)收录 2023–2026 年 11 个会议、42 届的 97,150 条书目，其中 97,036 条有摘要。会议浏览页中选择摘要数或在检索结果中勾选“有摘要”，可只读有摘要的论文。预印本摘要有单独标记，结论请核对出版稿。支持解析目录已采用的 arXiv 版本、DOI 与论文链接。

## 个人资料和离线使用

个人清单可以查找题名、署名、会议年份与笔记。点“查看笔记中的匹配”会直接选中原句。“有笔记”页显示片段。点命中片段继续编辑，下载当前筛选的 Markdown 笔记会附上标题、作者、论文 ID 和来自目录的出处。公开导出和复核文件不包含个人笔记。清除历史会删除访问记录和阅读位置，保留手动已读标记。

收藏、笔记、阅读位置、保存的检索和本机译文与当前浏览器和站点地址关联。换地址、换浏览器或清除浏览数据前，在“设置 → 资料与备份”导出私人备份。备份未加密，可选择包含已保存译文。大备份分成多份，可按任意顺序恢复。恢复前可核对论文、检索和译文数量。导入只添加缺失项。未保存的冲突草稿另行下载。临时模式的数据在标签页关闭后会丢失。

浏览器可以使用整份本地站点，不需要外部网络。要在关闭站点进程或断网后继续用原地址，可在正式构建的设置中下载并校验离线目录。安装期间可关闭设置，保留浏览器标签页。点击下载图标可查看进度或暂停。完成后离线版固定到这次构建。点“核对站点版本”比较本机副本与站点当前的界面和数据。核对不会更换已装版本。若要切换，保持站点可用，移除离线目录后刷新，再按需下载。离线目录和个人资料分开管理。浏览器仍有可能回收空间。

可选翻译由使用者选择的独立服务提供。检查服务能力后再连接，服务令牌只留在当前标签页内存。PDF 上传校验和提交模型分开确认。网页不把本地文件名发送到服务。同一标签页可用最近一次上传的回执识别文件，重新连接后可按页数和指纹核对。提交前核对原文、服务、模型、范围、费用与保留期。提交结果不明时先查回执。翻译未经人工核对，重要结论请回看原文。模型提供方可能收费。浏览器不自动请求翻译。

关掉翻译窗口即可继续阅读。当前标签页跟踪最近打开的进行中任务。点顶部进度可返回，窄屏从“更多”进入。切走时暂停查询，网络恢复后自动核对进度。上传和提交翻译都不会自动重发。其他任务可在“任务记录”中找到。

双语 PDF 和译文 PDF 均在浏览器校验通过后打开或下载。支持内置阅读时可直接点核对页码，默认优先打开双语稿。能否跳页取决于浏览器设置。选页翻译时可查看原文与输出页码的对应关系。“关联论文”返回提交时阅读的目录条目，上传文件可能是其他版本。

点“对照阅读”并排查看原文和机译摘要，空间不足时可在同一位置切换。两种文本按阅读进度定位，句子没有逐一配对。摘录机译到笔记时会注明“机器译文”。打印只保留原文。

已保存的题名与摘要翻译可在“阅读清单 → 本机译文”离线查找。点题名展开，选“原译对照”打开对应论文。只有题名和摘要与当前原文一致的译文才能并读。服务任务删除后，本机译文仍会保留。

## 连接翻译服务

PDF 任务默认采用自托管服务公布的请求、输入输出 Token 和时间上限。先预览一两页，再决定是否处理全文。可展开「调用上限」调低额度，服务配置了计价时还可约束估算费用。预留下一次请求的额度不足时，任务可能在账面用量到达上限之前停止。已产生的费用不会因任务中止而撤销。

**已有服务地址和客户端令牌**　点右上角的“翻译”。窗口较窄时，在“更多”中选“翻译与任务”。填入服务地址，例如 `http://127.0.0.1:8000`，点击「检查服务」。确认服务地址和能力后，填入服务签发的客户端令牌，点击「连接服务」。如果系统提示访问本地网络，先核对网站来源和本机服务。服务地址只能填写根地址，无需追加 `/v1`。

**第一次在本机配置**　以下命令在 Linux 或 WSL 中运行。使用 [uv](https://docs.astral.sh/uv/getting-started/installation/) 安装 Python 3.12 和锁定的依赖。只需一个 Python 版本。

```sh
git clone --branch services --single-branch https://github.com/Violet2726/ai-conference-papers.git papers-service
cd papers-service
uv sync --locked --no-dev --python 3.12
test -f .env || cp .env.example .env
```

打开 `.env`，完成两项设置。

- **允许网页访问**　本机服务默认允许 `http://127.0.0.1:8765`。使用[在线站点](https://ai-conference-papers-web.vercel.app/)时，确认信任该网站后，将 `CORS_ORIGINS` 改为下方值。只保留需要的来源，末尾不加斜杠。
- **提供翻译模型**　按[本机模型示例](https://github.com/Violet2726/ai-conference-papers/blob/services/README.md#接入自己的本机模型)或[托管模型示例](https://github.com/Violet2726/ai-conference-papers/blob/services/docs/operations.md#optional-hosted-provider)填写 `PROVIDERS`，替换为实际模型名和地址。保留空列表时翻译不可用。模型密钥仅在提交任务时按需填写，不能代替客户端令牌。

```dotenv
CORS_ORIGINS=http://127.0.0.1:8765,https://ai-conference-papers-web.vercel.app
```

首次运行以下命令，私下保存只显示一次的客户端令牌。保持服务窗口开启，回到上方的连接步骤。下次只需执行最后一行。修改配置后重启服务。

```sh
.venv/bin/scisvc doctor
.venv/bin/scisvc create-client --label reader
.venv/bin/scisvc serve
```

检查失败时先在服务所在电脑打开 [就绪检查](http://127.0.0.1:8000/readyz)。服务已就绪但网页无法连接时，核对访问来源、浏览器的本地网络权限和模型设置。翻译 PDF 还需[配置隔离与资源](https://github.com/Violet2726/ai-conference-papers/blob/services/README.md#选装-pdf)。第三方模型可能收费，提交前核对论文内容、提供方与预算。

## 从源码构建

使用 Git、Node.js 24 和 npm。站点只读取固定快照中的公开资源。`sdk` 提供 Agent 使用的 SDK 和数据，`services` 提供可选接口。这两个工作树都不是站点运行时依赖。

```sh
npm ci
npm run dev
```

首次启动和构建从 Git 获取 `data-version.json` 固定的 SDK 提交。以后自动复用同一指纹的本地数据。已有 SDK 时，用 `npm run catalog -- /path/to/confpapers/data` 预置目录即可断网构建。构建工具校验固定清单、分块长度、SHA-256 和记录数，只复制网页需要的文件到本机 `.catalog/`。之后可移走输入目录。更新目录时，请核对论文来源、提交号和清单指纹，重新运行全量测试。

```sh
npm run check
npm run build
python3 -B tools/serve.py --check
npm run preview
```

只需体验界面时可用 `npm run dev:demo` 或 `npm run build:demo`，内置三条明确标注的合成记录。正常构建缺少目录时会停止，不能把演示样本误发为正式站点。

## 部署和测试

- 仅部署 `dist/`。将其作为独立站点放在 HTTPS 静态主机上。保留相对路径。`.json.gz` 按 `application/gzip` 原样传输，勿添加 `Content-Encoding` 或二次转码。入口、`catalog.json`、`offline.json` 和 `offline.js` 需重新验证，带内容指纹的资源可以长期缓存。`vercel.json` 定义构建和响应头。Vercel 从 `frontend` 构建。`npm run build` 在本机没有目录时按 `data-version.json` 里的完整提交号浅抓取 SDK，仅检出数据、指纹及撤回登记。构建会核对提交号、快照状态、清单及全部网页分块。
- `npm run check` 运行严格类型检查、独立查询向量、完整性、备份和格式检查。`npx playwright install --with-deps chromium firefox webkit` 后用 `npm run test:e2e -- --workers 1` 检查刚构建的站点。CI 使用 Python 3.12 启动本机服务器。全量离线测试默认只在 Chromium 执行，设置 `ACP_OFFLINE_ALL=1` 可覆盖其他两个引擎。
- CI 分别构建演示目录和正式目录，三个浏览器引擎均运行离线安装。正式构建必须匹配 `tests/production.json.gz`。更新目录时，在安装了同一提交 SDK 的环境中执行 `python -I "$SDK/tools/handoff.py" --installed "$FRONTEND/tests/production.json.gz"`，再核对 `data-version.json` 的清单指纹与 SDK 提交号。可用 `ACP_CONTRACTS` 和 `ACP_SUITE` 校验独立候选目录。
- 前端和服务分支还会运行[联合验收](https://github.com/Violet2726/ai-conference-papers/blob/services/.github/workflows/system.yml)，使用正式目录、Chromium、独立服务和隔离 PDF 引擎。固定应答只验证工作流，译文质量需另用真实论文和模型核对。
- 接入本机测试服务时，`ACP_DATA` 指向本次构建的完整目录，`ACP_TEST_SERVICE` 指向含 `.venv` 和 `scripts.local_session` 的服务源码。PDF 流程还需 `ACP_TEST_ASSETS` 和 `ACP_TEST_BWRAP`。测试服务生成与固定应答匹配的样本，浏览器用一次性身份验证上传、翻译与下载流程。
- 应用代码以 [MIT](LICENSE) 开源。作者、出版物、论文摘要与外部链接各有其来源和使用条件，见[第三方声明](docs/third-party-notices.md) · [署名与来源](docs/data-disclaimer.md)和记录中的证据。
