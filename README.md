# AI Conference Papers

中文 | [English](README.en.md)

[打开网站](https://ai-conference-papers-web.vercel.app/) · [快速开始](https://github.com/Violet2726/ai-conference-papers/blob/main/docs/quickstart.md)（含本地运行与翻译服务连接）

![AI Conference Papers 首页](docs/images/home.png)

检索 2023–2026 年 11 个 CCF-A 会议主会论文 97,155 篇：按会议年份加载、关键词检索、筛选比较、阅读清单与笔记、引用导出，全部在浏览器本地完成，无需注册。

面向 AI 研究人员的论文检索与阅读产品。浏览器端按需读取论文分片，支持论文元数据与摘要检索、筛选、比较、阅读清单和格式导出；比较选择与阅读清单一样保存在本机，刷新或新开标签页不丢失。论文翻译是可选的外部科研服务，服务不可用时不影响检索与阅读。

阅读器可就地显示标题与摘要译文，并在本机按论文 ID 和原文内容缓存；切换论文后返回不会再次请求模型。对照阅读始终将完整中文译文与英文原文分块呈现，不按句数猜测语义对应。个人笔记与译文同为一等阅读内容，只存本机、永不自动淘汰，全部清除前先确认篇数；本机存储不可用时译文只保留在当前页面并明示，不静默丢失。宽屏为三栏工作台：左栏检索范围与筛选、中栏结果流、右栏检视器，J/K 移动、Space 预览、X 加入比较，打开论文不离开结果位置，上一篇/下一篇连读跨页时结果流跟随到该篇所在页，关闭后落在最后读的一篇；阅读中完成的新检索会让阅读器的位置与上一篇/下一篇按新结果集重新锚定，旧篇不在新结果中时只保留阅读本身、不再声称序号。窄屏阅读为全屏。研究方向、轨道与报告形式可多选（组内任一命中、组间同时满足），选项旁的计数是加入该项实际会增加的篇数；会议与年份保持单选，与检索范围的加载身份一致。笔记与译文都不进入普通论文检索的匹配、筛选、计数与排序，检索以原始学术元数据和英文术语为基础。PDF 任务从对应论文阅读页找回；重新连接同一 Services 后，最近记录可按论文恢复。失败任务「按原设置再次翻译」只带回任务记录中保存的产物、页码范围、来源类型与模型名，来源文件必须重新选择，服务地址、限额与 API Key 以当前表单为准并在提交前确认。产物文件名含论文、范围和格式；任务及文件按 Services 的保留期保存。服务令牌与模型 API Key 仅保存在当前标签页内存中。

## 三个独立分支

- [`main`](https://github.com/Violet2726/ai-conference-papers/tree/main)：论文元数据、采集与校验、发布、Schema 和 Python SDK 的唯一权威来源。
- [`frontend`](https://github.com/Violet2726/ai-conference-papers/tree/frontend)：唯一正式用户产品。消费 main 的不可变数据快照，通过 HTTP API 对接可选科研服务。
- [`services`](https://github.com/Violet2726/ai-conference-papers/tree/services)：独立部署的科研增强服务，目前提供按需论文翻译；服务 API 见 [`frontend-integration.md`](https://github.com/Violet2726/ai-conference-papers/blob/services/docs/frontend-integration.md)。

三个分支有独立提交历史、依赖、测试和 CI。日常协作只通过 main 发布的数据快照和 services 的 API 契约；不要合并或复制其他分支的业务代码。

## 本地运行

需要 Python 3.10+。产品本身使用原生 HTML、CSS、ES Modules 和 Web Worker，不需要 JavaScript 构建器。

```bash
python tools/update_data.py
python -m http.server 8765 --bind 127.0.0.1 --directory .
```

打开 <http://127.0.0.1:8765/>。`tools/update_data.py` 读取 `data-version.json` 中固定的 main commit 和 manifest SHA-256，验证 manifest、42 个左右的数据分片及记录数后生成静态 gzip 分片。生成的 `assets/data/` 和 `assets/manifest.json` 是本地构建产物，不提交到 Git。

当前快照见 [data-version.json](data-version.json)。

更新只从 main 读取不可变快照。[main 的 `sync-from-main` 工作流](https://github.com/Violet2726/ai-conference-papers/blob/main/.github/workflows/sync-from-main.yml)先固定一个 main commit，再验证受影响的消费者，分别更新 frontend 的 `data-version.json` 和 services 的默认 pin。manifest digest 未变时不构建、不产生消费者提交。网页不维护另一份论文数据库或 Schema。

## 开发与验收

运行浏览器检查时，请在单独的终端保持 HTTP 服务运行。

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
node --test tests/*.test.mjs
python -m http.server 8765 --bind 127.0.0.1 --directory .
python -m tests.check_fixture --browser chromium
python -m tests.check_frontend --browser chrome --full
python -m tests.check_frontend --browser chrome --performance
```

独立 CI 运行 Python/JavaScript 单元测试、固定快照构建、Chromium 产品验收与性能门禁，并在 Chromium、Firefox 和 WebKit 上运行浏览器 fixture。真实数据验收与确定性 fixture 分开；浏览器模拟不代表真实设备或真实用户性能。

## 部署

Vercel 部署 `frontend` 生产分支，`dev/muse-frontend` 仅产生 Preview 部署。构建命令为 `python3 tools/update_data.py && python3 tools/package_site.py`：先固定并校验论文快照，再将首页、前端模块、公式资源和论文分片打包到 `dist/`，静态托管只发布该目录。分支过滤、HTTP 缓存与安全响应头由根目录 `vercel.json` 和 `tools/should_deploy.py` 管理。

## 数据与许可

稳定论文 ID、会议年份、记录字段和 PDF 来源以 main 的 [Schema](https://github.com/Violet2726/ai-conference-papers/blob/main/schema/paper.schema.json) 与 [数据说明](https://github.com/Violet2726/ai-conference-papers/blob/main/docs/schema.md) 为准。论文标题、摘要、作者、出版物和原文 PDF 的权利属于作者与出版方，仓库代码许可不覆盖论文内容。

产品代码与文档按 [MIT](LICENSE) 发布。KaTeX 及其字体保留各自上游许可；详见 [第三方声明](docs/third-party-notices.md)。
