# AI Conference Papers

面向 AI 研究人员的论文检索与阅读产品。浏览器端按需读取论文分片，支持全文检索、筛选、比较、阅读清单和格式导出。论文翻译是可选的外部科研服务，服务不可用时不影响检索与阅读。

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

当前快照身份：

```text
main@a54803bba32eff0c5230cb953b3340271b71ea9a
manifest SHA-256: 907c30c2c61aa3df3a669b078ce9e3e7c10ab637587926e617172dab97ab4d8f
```

更新只从 main 读取不可变快照。[main 的 `sync-from-main` 工作流](https://github.com/Violet2726/ai-conference-papers/blob/main/.github/workflows/sync-from-main.yml)先固定一个 main commit，再验证受影响的消费者，分别更新 frontend 的 `data-version.json` 和 services 的默认 pin。manifest digest 未变时不构建、不产生消费者提交。网页不维护另一份论文数据库或 Schema。

## 开发与验收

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

Vercel 使用 `frontend` 分支、Other 预设、`python3 tools/update_data.py` 构建命令和仓库根目录作为项目根与输出目录。HTTP 缓存、安全响应头及只在 `frontend` 构建的规则由根目录 `vercel.json` 管理。

现有 Vercel 项目已连接 GitHub，生产分支为 `frontend`，项目根目录已设为仓库根目录。构建命令与输出目录由根目录 `vercel.json` 固定。后续沿用 GitHub 自动部署，并通过 Vercel CLI 核对分支、Commit SHA、构建日志和实际页面；不建立并行手动部署流程。

## 数据与许可

稳定论文 ID、会议年份、记录字段和 PDF 来源以 main 的 [Schema](https://github.com/Violet2726/ai-conference-papers/blob/main/schema/paper.schema.json) 与 [数据说明](https://github.com/Violet2726/ai-conference-papers/blob/main/docs/schema.md) 为准。论文标题、摘要、作者、出版物和原文 PDF 的权利属于作者与出版方，仓库代码许可不覆盖论文内容。

产品代码与文档按 [MIT](LICENSE) 发布。KaTeX 及其字体保留各自上游许可；详见 [第三方声明](docs/third-party-notices.md)。
