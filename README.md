# AI Conference Papers services

中文 | [English](README.en.md)

供个人和可信实验室自部署的论文翻译服务。调用方提供模型端点和 API Key。服务不提供平台额度、公共翻译缓存或共享译文数据库。

## 本地运行

开发环境使用 Python 3.12 和 `uv`（安装见 [uv 文档](https://docs.astral.sh/uv/getting-started/installation/)）。创建客户端时，令牌只显示一次，请妥善保管。每位研究人员应使用独立令牌。从克隆到在网站里连通的完整步骤见[快速开始](https://github.com/Violet2726/ai-conference-papers/blob/main/docs/quickstart.md#路线三加翻译服务byok)。

```powershell
uv sync --locked --group dev
uv run scisvc create-client --label researcher
$env:SCISVC_CLIENT_TOKEN = "<token printed once by the command>"
uv run uvicorn scisvc.app:app --reload
```

每个 `DATA_DIR` 只允许一个 ASGI 进程运行。进程锁会拒绝第二个实例。

使用 Docker 自部署时，先将 `.env.example` 复制为 `.env`，再执行以下命令。

```sh
docker compose up --build -d
docker compose exec services scisvc create-client --label lab-member
```

CORS 默认只允许线上站（`https://ai-conference-papers-web.vercel.app`）、开发分支预览站（`https://ai-conference-papers-web-git-d-8dd966-violets-projects-1e3f4f5c.vercel.app`）和 `localhost:3000`；从本地前端连接时，把前端来源（如 `http://127.0.0.1:8765`）加进 `CORS_ORIGINS` 后重启。默认 Compose 配置仅绑定本机回环地址，以非 root 用户运行，根文件系统只读。配置明确指定 CORS 来源，使用私有持久卷，并限制内存、CPU、进程数、任务数和存储空间。当前版本不支持公开多租户托管。

## API

- `GET /healthz` 检查进程存活状态。`GET /readyz` 在任务与清理循环、数据库、翻译引擎和经过校验的 BabelDOC 资源均可用后才报告就绪。
- `GET /v1/capabilities` 返回启用的功能、数据清单标识和资源限制。
- `POST /v1/providers/check` 发起真实的短文本翻译请求，可能产生费用。仅列出模型无法证明翻译可用。
- `POST /v1/translations/text` 翻译论文标题与摘要。
- `POST /v1/uploads` 在调用方确认翻译权限后接收 PDF。
- `POST /v1/translations` 将上传文件或固定快照中的论文加入队列，翻译全文或指定页。
- `GET /v1/translations` 查询当前客户端的任务，可按 `paper_id` 筛选。向前翻页时同时提供 `before_created_at` 和 `before_id`。使用同一客户端令牌重新连接即可恢复历史。
- `GET /v1/translations/{id}` 返回任务状态、进度、用量完整性、结构校验和语义审核状态。
- `GET /v1/translations/{id}/artifacts/{kind}` 下载双语或单语 PDF。
- `POST /v1/translations/{id}/cancel` 取消排队中或运行中的任务。
- `DELETE /v1/translations/{id}` 删除任务和文件。`DELETE /v1/uploads/{id}` 删除保留的上传源文件。

运行中的服务在 `/openapi.json` 提供 OpenAPI 定义。请求格式、错误处理、快照校验和浏览器网络要求见[前端接口契约](docs/frontend-integration.md)。

## 架构与限制

服务使用 FastAPI、SQLite 和私有文件存储。所有任务经同一数据库入口检查资源配额，由受监控的执行器调度。每个 PDF 使用独立的 BabelDOC 0.8.1 子进程处理版面和重建文档。服务负责鉴权、来源选择、密钥管理、任务状态、预算、进度和清理。

所有模型请求都经过 `ModelGateway`，包括术语表、批量翻译、定向修复和回退请求。调用方可限制每分钟请求数、并发数、请求总数、输入和输出 Token，并按需设置每分钟 Token 和估算费用上限。指标按请求类型记录次数、用量、延迟、限流等待与失败。请求已发出但超时且未返回用量时，服务标记为未报告，不记为零。翻译器保护公式、数字、单位、标识符、引用、网址、代码和富文本，禁用共享译文缓存及 SDK 自动重试。

| 模块 | 职责 |
|---|---|
| `jobs.py` | 任务、资源准入、存储与清理 |
| `worker.py` | 子进程预检、进度与取消 |
| `babeldoc_adapter.py` | 对接固定版本的提示词和段落接口，执行翻译 |
| `content_classification.py` | 引擎行协议解析；根据文档结构判定原文保留依据、模型路由、翻译需求和参考文献区域 |
| `paragraph_validation.py` | 执行与验收共用的段落校验 |
| `output_inspection.py` | 检查引擎跟踪记录、成品英文残留、可搜索文本层和嵌入字体 |
| `glossary.py` | 筛选术语并测量使用一致性 |
| `text_shape.py` | 各层共用的英文形态词表与表面模式（公式、代码、网址、标记等） |
| `protection.py` | 保护标记机制：对模型隐藏公式、数字、引用等值并在译后原样恢复 |
| `translation_quality.py` | 与文本翻译共用的确定性内容检查 |

`succeeded` 表示 PDF 产物已生成并通过结构校验。客户端的质量反馈只读顶层 `quality_review`（仅 `succeeded` 任务有此对象，其余状态为 `null`）：`level` 为 `ok`、`review` 或 `retained_only`，`reasons` 逐项给出伪代码保留英文、对齐未验证、标识符（arXiv 编号/DOI/URL）缺失或变形、回退处理、链接未完全保留等原因及原文/输出页码，原因互不遮蔽；对齐未验证只在量级显著时（单页任一侧未验证字符占比 ≥2.5%、单块 ≥40 词或单侧 ≥300 字符）才进入 `reasons` 并带 `unverified_block_count` 与 `unverified_source_char_share`，标题/公式碎片级的小量未验证只留在 metrics 诊断记录中，不触发需复核。`metrics.translation_coverage_status`（`passed`/`partial`；仅伪代码保留英文时为 partial）与 `metrics.possible_untranslated_pages` 是服务端的覆盖记录，不需要客户端再组合推断。`quality_status` 始终为 `not_semantically_verified`，技术含义和术语仍需人工核对。只有原文位置能明确映射到输出锚点时才恢复 HTTP(S) 外链。双语版在起始页和目标页都入选时恢复原文区域的页间链接。单语版内链、范围外目标和无法定位的链接等限制见 `quality_flags`。

从论文库选取 PDF 时，需提交稳定的 `paper_id`、前端快照版本和 `manifest_sha256`。服务先校验清单摘要和分片哈希，再解析论文。下载仅允许获准的 HTTPS 出版方主机，每次重定向都会重新校验。上传与论文库下载通过资源检查后进入同一队列。

另见[安全边界](docs/security.md)、[部署与运维](docs/operations.md)和[第三方声明](docs/third-party-notices.md)。

## 检查

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest -q -m "not real_source"
uv run python -m build
```

确定性测试使用固定参考文本和真实 BabelDOC 引擎，验证协议、PDF 处理和结构行为。`real_source` 测试会从固定的 main 快照中获取许可允许的论文，验证来源解析与 PDF 处理。使用 `uv run python scripts/real_translation_acceptance.py --help` 查看如何分阶段调用获授权的模型。翻译质量需另行审阅真实译文。

## 许可

所用 PDF 引擎和 PyMuPDF 采用 AGPL 条款，本分支使用 AGPL-3.0-only。论文内容、生成产物、字体及其他上游资源各自保留原有许可与权利，详见[第三方声明](docs/third-party-notices.md)。
