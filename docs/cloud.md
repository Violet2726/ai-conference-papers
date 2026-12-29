# 单次任务与接续

`python -IB -m scisvc.cloud` 从标准输入读取一行 JSON，依操作执行模型列表、试译、PDF 检查、公开 HTTPS 原件导入或翻译。调用方负责隔离执行环境、授权和持久化。进程不接收业务数据库连接、身份令牌或存储管理员凭据。渲染器与网络隔离，只有上层进程访问模型和文件通道。每次作业使用新进程与空工作目录。

翻译输入包含 `id`、`action=translate`、`order`、`profile`、`key`、按文件签发的 `output` 写入地址和 `finish` 清单写入地址。`input` 为可选的已验证原件，包含读取地址、字节数和 SHA-256。出版方来源在选页前保存原件。`import` 使用 `url`、`publishers`、`destination`，仅获取公开 PDF，执行相同的出站校验和隔离预检。此通道不传入出版方登录态。

## 检查点

- PDF 可提供 `checkpoint` 单文件写入地址、`slice_seconds` 本次执行的软时限和 `resume`。后者由单次读地址 `url`、`source_sha256`、`bytes`、`sha256`、`count` 组成。调用方校验模型设置、目标语言和页段，进程重新核对文件字节、条目数及原件摘要。
- 每个成功的模型响应以输入摘要和同一请求的出现次序索引。术语表按文档分段复用并重做术语验证。命中时仍经过译文校验和排版检查。`/tmp/translation-checkpoint.json` 原子更新，仅包含成功响应和摘要。宿主可在执行中复制到私有存储，核对 `/tmp/translation-state.json` 中的长度与散列后提交元数据。
- 软时限到达时，进程在发出下一次新请求前暂停。只有产生了新增响应且完整检查点已写入时，终态清单才会给出 `continue=true`。接续时沿用原文和配置，并从用户设置的剩余预算扣除 `reserved` 及 `elapsed`，实际用量按各次执行累加。没有新进展的会话结束为可见错误。
- 连接建立前的错误和明确的限流拒绝允许有限重试。POST 结果不明、断连或进程丢失时禁止自动补发。已保存的片段可由用户明确确认后复用。任务执行中断不代表供应商未计费。

产物上传完成后最后写入 `finish`。宿主核对任务标识、请求的完整输出集合、字节和摘要后再发布。进程不会自动重新提交模型任务。使用 `pytest tests/service/test_cloud.py` 检查通道契约，使用 `python -m scripts.http_acceptance --pdf --assets "$SCISVC_TEST_ASSETS" --bwrap "$SCISVC_TEST_BWRAP"` 检查独立服务。
