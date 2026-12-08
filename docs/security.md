# 安全与隐私边界

## 身份和密钥

每个研究者由本地 CLI 创建独立的高熵 bearer token。服务只保存 token 的 SHA-256 摘要，任务、上传件、下载和删除操作都按 token 对应的 client ID 检查所有权。没有匿名的 PDF 翻译接口，也没有公开产物链接。

模型 API Key 仅出现在调用方的请求中。标题/摘要调用结束后即可释放；全文任务在服务进程内存的短期队列中等待，并经标准输入发送给该任务的独立 worker。Key 不进入 SQLite、文件名、任务目录、OpenAPI 响应或服务日志。worker 只继承少量运行必需环境变量，不继承云凭据、其他服务 API Key 或任意代理变量。服务重启后 queued/running 任务会失败并清理文件，因为不能从磁盘恢复 Key；调用方需重新提交并使用新的 idempotency key。模型请求不自动重试，以免不确定失败产生重复扣费。

## PDF、路径和资源

- 上传使用原始 `application/pdf` 流式请求；服务限制字节数、核验 PDF magic、SHA-256、实际页数和加密状态。上传名仅作为显示标签，不参与路径构造。
- PDF 解析只在独立 worker 进程内运行。worker 有硬超时；Docker 部署限制为 6 GiB 内存、2 CPU、128 PIDs、非 root、只读 rootfs、删除 Linux capabilities，并将用户文件放在独立命名卷。
- 默认上限为 50 MiB、120 页、30 分钟，单个 client 同时至多一个全 PDF 任务，queued/running 总任务数默认上限 4（1 个执行、最多 3 个等待）。每个 client 最多 3 个 pending uploads、合计 150 MiB；服务级 pending upload 上限 1 GiB。单个任务双输出合计最多 200 MiB，client 留存产物最多 1 GiB、服务级最多 10 GiB。上传和产物 API 会在存储配额不足时拒绝新内容。自部署本机没有 Docker cgroup 隔离时，宿主机仍需按实际内存调整任务上限。
- 任务成功后删除源 PDF 和工作目录，只保留请求的 PDF 产物 24 小时；未提交上传保留 24 小时。失败/取消即删除任务文件。任务元数据在终态保留最多 30 天，可主动删除。
- 未使用跨用户文档缓存；BabelDOC 翻译缓存被关闭。其共享本地缓存只存放校验过的公开模型、字体、CMap 和 tokenizer 资源。

## SSRF、下载与代理

调用方不能传入论文 URL。论文 ID 只能从服务配置的不可变 main snapshot 中解析；分片必须匹配 manifest SHA-256，PDF HTTPS 主机必须在 `PAPER_PDF_HOST_ALLOWLIST` 中，每次重定向重新校验主机并限制下载大小。

自部署默认允许自定义模型 endpoint，包括实验室局域网/本机模型，且不使用系统 HTTP 代理；只有可信的单用户或受信实验室网络应使用该模式。公共托管必须设置 `DEPLOYMENT_MODE=hosted`、`ALLOW_PRIVATE_PROVIDER_URLS=false` 和 `PROVIDER_HOST_ALLOWLIST`；仅 HTTPS、allowlist 主机以及解析为公网的地址可访问。服务不接受请求方指定代理，不跟随模型 API 重定向。公共部署还应在网络出口实施仅放行批准模型服务的 egress policy，以防 DNS 重新解析与托管网络中的旁路访问。

## 提示注入、日志与模型调用

论文内容始终视作不可信文本，系统提示要求模型只翻译而不执行文本中的指令。worker 没有工具权限，不向模型发送服务 Key 或其他用户数据。服务检查公式、带数字标识、数字、单位和引用 marker；无法修复时不返回“成功”。这些确定性检查不能证明语义忠实，关键论文结果仍需科研人员人工核对原文。

FastAPI 对请求校验错误只返回通用消息，不回显输入；错误状态只保留静态错误码。能力发现返回 `source_code_url`；托管模式启动时必须配置指向与运行版本完全一致的 HTTPS 对应源代码，方便网络用户获取服务源码。Uvicorn 访问日志不包含请求体。任务结果提供 `Cache-Control: private, no-store`。Provider 测试发送真实的短翻译请求，不用 `/models` 列表伪装能力测试。

## 浏览器与公网部署

- 公网服务必须通过 HTTPS 反向代理发布，并将 `CORS_ORIGINS` 配置为前端的精确 origin；服务本身无 cookie，CORS 不启用 credentials。
- 公网前端直接连接用户 LAN/loopback 上的自部署服务，除 CORS 外还受浏览器 Local Network Access 许可控制。Chrome 自 142 版本引入权限提示；该访问需要 HTTPS 安全上下文。可以改用用户可访问且有有效证书的本地服务域名，或由前端后端做受控代理。[Chrome Local Network Access 说明](https://developer.chrome.com/docs/modern-web-guidance/guides/security/local-network-access?hl=en)
- 不使用旧的 Private Network Access CORS 头作为绕过；新浏览器按 Local Network Access 权限和标准 CORS 工作。
