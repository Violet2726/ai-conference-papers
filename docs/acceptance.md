# 验收记录

记录日期：2026-12-08。这里把确定性工程测试、真实 PDF 引擎检查和真实模型翻译分开记录；parse-only PDF 结果不能替代译文质量验收。

## 环境

- Windows 11 x64；Python 3.12.3；`uv` 0.9.28。
- NVIDIA RTX 3050 4 GB 可见；本次 BabelDOC 使用 CPU ONNX Runtime 路径，未验证 GPU 加速。
- BabelDOC 0.8.1 Windows wheel 可安装。
- 当前主机没有 Docker CLI。
- 未发现可用模型服务凭据或本地模型端口，因此没有向模型提供商发送请求。

## 确定性验证

| 检查 | 结果 |
|---|---|
| `uv lock --check` | 通过，91 个锁定依赖 |
| `uv run ruff check .` | 通过 |
| `uv run pytest -q` | 12 passed |
| `uv run python -m build` | sdist 与 wheel 均成功构建 |
| FastAPI OpenAPI 导出 | 成功，10 个 path，包含健康、能力、Provider 检查、文本翻译、PDF 上传/任务/产物/取消/删除 |
| Docker build/compose 启动 | 本机未运行：Docker CLI 不存在；CI 已配置 Docker build 步骤 |

这些自动测试覆盖 key 隐藏、租户所有权、上传字节流/配额、公式/数字/引用 marker、错误响应不回显密钥、任务状态、排队取消、worker 环境变量隔离，以及通过本机 HTTP 测试端点检查 OpenAI-compatible 路径/请求字段/usage。该协议测试不代表连接任何真实提供商，也不模拟并声称通过模型译文质量。

## 真实 main 快照与 PDF 引擎

真实样本为 ICML 2025 的 “Do Bayesian Neural Networks Actually Behave Like Bayesian Models?”，stable ID `icml-2025-x5RQnF7Vw9`。Oxford 作者仓储将该文明确标为 CC BY，符合本次本地处理授权；原文及许可记录见[作者机构页](https://ora.ox.ac.uk/objects/uuid%3Ab264b0b8-26f5-44f9-bb2b-48f5226d47a2)。

服务按 `PAPER_SNAPSHOT_REF=a54803bba32eff0c5230cb953b3340271b71ea9a` 读取 main manifest 和 ICML 2025 JSONL 分片，SHA-256 校验通过；稳定 ID 解析结果与样本匹配。下载 PDF 为 5,909,663 bytes，SHA-256 `1534e26ef8f2c9b04313976971c1a208be792252891868792204b724af99f04a`，39 页。

使用真实 BabelDOC 0.8.1 `engine-smoke`（`only_parse_generate_pdf=true`，无 translator、无 API Key）生成 parse-only PDF：39 页，6,886,922 bytes；BabelDOC processing time 6.441 s，报告峰值内存 781,705,216 bytes（约 746 MiB）。抽取比较中，原文与输出第 1 页文本各 4,680 字符、第 5 页各 4,367 字符，抽取文本逐字相同；排序文本相似度分别为 0.9999 和 1.0000。真实打开并视觉检查了第 1 页双栏标题/摘要/引用和第 5 页公式/图表页，未见明显阅读顺序或图形损坏。

该产物只用于验证 PDF 解析、重建和打开流程，**没有翻译**。PDF 翻译引擎的真实输出尚未产生。

## 未完成的真实模型验收

本机没有有效 BYOK 凭据，也没有本地模型，所以以下项目没有通过“真实翻译”验收：Provider 实际连接、标题/摘要译文、整篇或页码范围译文、双语/单语译文 PDF、不同模型差异、token/费用、真实取消/超时/模型错误后的扣费行为。没有使用 mock 响应填补这些结果。

拿到授权的模型 endpoint 后，可在受控终端设置下列环境变量并运行可执行验收脚本；API Key 不写入文件或命令参数：

```powershell
$env:SCISVC_URL = "https://your-services.example"
$env:SCISVC_CLIENT_TOKEN = "<从本地 create-client 命令取得>"
$env:MODEL_BASE_URL = "https://provider.example/v1"
$env:MODEL_API_KEY = "<在本机安全环境中设置>"
$env:MODEL_ID = "<该 endpoint 提供的模型 ID>"
uv run python scripts/real_translation_acceptance.py C:\Users\<user>\Documents\paper-acceptance
```

脚本会执行真实 Provider 翻译连接测试，再提交固定 main snapshot 的真实论文，轮询任务、下载两种 PDF、检查页数和文件完整性，并生成不含模型 Key 的 JSON 记录。费用由该模型提供商收取。下载的 PDF 和报告不进入 Git。

## 当前限制

- 未对任何真实模型译文作出学术忠实性结论；应人工检查公式、数字、否定/不确定性、术语、引文、双栏顺序、图表和附录。
- BabelDOC 官方列有参考文献/作者区段合并、line 对象、drop caps 和超大页面等限制；表格文字翻译是实验性功能，当前关闭。[BabelDOC 当前已知问题](https://github.com/funstory-ai/BabelDOC/blob/main/README.md)
- 服务直接调用 BabelDOC 0.8.1 内部 API，版本严格锁定；上游明确不保证直接 API 稳定。升级前必须重跑真实 PDF 冒烟和有 Key 的真实翻译脚本。
- Docker 和容器网络策略尚未在本机验证；CI 中的 Linux Docker build 将在 `services` 分支推送后运行。
