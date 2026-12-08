# Frontend 接入契约

完整 OpenAPI schema 由运行中的服务提供：`GET /openapi.json`；交互调试文档：`/docs`。能力发现的 `source_code_url` 在配置后指向运行版本的源码。`GET /healthz` 和 `/v1/capabilities` 不需要认证，其余调用需要 `Authorization: Bearer <client-token>`。不得把公共/实验室共享 token 写进静态构建的 frontend bundle；公共产品应由受认证的后端代理调用本服务，或按用户签发独立 client token。

## 初始化与模型检查

```javascript
const headers = { Authorization: `Bearer ${clientToken}` };
const capabilities = await fetch(`${servicesUrl}/v1/capabilities`).then(r => r.json());

const check = await fetch(`${servicesUrl}/v1/providers/check`, {
  method: "POST",
  headers: { ...headers, "Content-Type": "application/json" },
  body: JSON.stringify({
    provider: {
      protocol: "openai-chat-completions",
      base_url: providerBaseUrl,
      api_key: providerKey,
      model: modelId,
      timeout_seconds: 90
    },
    target_language: "zh-CN"
  })
});
```

`/providers/check` 会进行一次小型真实翻译请求；成功表示本次配置/模型完成了该请求，不表示全文 PDF 质量已验收。Key 仅放在请求体内存，不写入浏览器永久存储；服务端不保存此配置。

## 标题与摘要

```javascript
const textResult = await fetch(`${servicesUrl}/v1/translations/text`, {
  method: "POST",
  headers: { ...headers, "Content-Type": "application/json" },
  body: JSON.stringify({
    provider: { protocol: "openai-chat-completions", base_url: providerBaseUrl,
      api_key: providerKey, model: modelId },
    title: paper.title,
    abstract: paper.abstract ?? "",
    target_language: "zh-CN",
    rights_confirmed: true
  })
});
```

返回原文输入对应的 `title`、`abstract`、可获得的 token 用量和基于调用方费率的可选估价。确定性标记校验覆盖公式、数字、标识和引文；语义是否忠实仍需人工检查。

## 上传 PDF 和试译

上传采用原始 PDF 请求体，不用 multipart：

```javascript
const upload = await fetch(`${servicesUrl}/v1/uploads`, {
  method: "POST",
  headers: { ...headers, "Content-Type": "application/pdf", "X-Filename": file.name },
  body: file
}).then(r => r.json());
```

上传或选库论文后都进入同一翻译 API：

```javascript
const task = await fetch(`${servicesUrl}/v1/translations`, {
  method: "POST",
  headers: { ...headers, "Content-Type": "application/json" },
  body: JSON.stringify({
    source: { type: "upload", upload_id: upload.upload_id },
    provider: { protocol: "openai-chat-completions", base_url: providerBaseUrl,
      api_key: providerKey, model: modelId },
    idempotency_key: crypto.randomUUID(),
    source_language: "en",
    target_language: "zh-CN",
    start_page: 1,
    end_page: 3,
    outputs: ["bilingual", "monolingual"],
    rights_confirmed: true
  })
}).then(r => r.json());
```

库内论文来源形态是 `source: { type: "paper", paper_id: "icml-2025-x5RQnF7Vw9" }`，使用服务端固定的 `PAPER_SNAPSHOT_REF`。若能力发现显示 `paper_library=false`，继续提供上传入口即可。服务不会尝试登录、绕过付费墙或下载任意客户端 URL。

`idempotency_key` 对同一 client 和同一翻译配置防止重复点击/网络重放触发第二次计费；重试时复用同一个 key。该 Key 不记录模型 API Key。上传 ID 在任务成功排入队列后会被消费；若任务失败需重新上传。

## 进度、下载、取消与删除

```javascript
let current = task;
while (["queued", "running"].includes(current.status)) {
  await new Promise(resolve => setTimeout(resolve, 2000));
  current = await fetch(`${servicesUrl}/v1/translations/${task.id}`, { headers })
    .then(r => r.json());
}
if (current.status === "succeeded") {
  const response = await fetch(
    `${servicesUrl}/v1/translations/${task.id}/artifacts/bilingual`, { headers }
  );
  const pdf = await response.blob();
  // Use a user-initiated download; revoke the object URL after use.
}
```

阶段名称和百分比来自 PDF 引擎事件；状态为 `queued`, `running`, `succeeded`, `failed`, `cancelled`, `expired`。所有全文结果还返回 `quality_status: "not_semantically_verified"`；`succeeded` 表示产物文件生成并通过结构检查，不替代人工科研校对。用户离开页面不会自动取消任务；页面提供明确“取消”操作调用 `POST /v1/translations/{id}/cancel`。删除任务和产物用 `DELETE /v1/translations/{id}`；单独未提交上传用 `DELETE /v1/uploads/{id}`。错误响应统一为 `{ "error": { "code": "...", "message": "..." } }`；按 `code` 显示可恢复状态，不显示模型原始异常或请求体。

## HTTPS、CORS 和本机服务

部署端点需在 HTTPS 站点和反向代理后，`CORS_ORIGINS` 精确包含 frontend origin。公网网页直连用户 `localhost` 或 LAN 自部署服务时，浏览器还可能显示 Local Network Access 权限提示；Chrome 将这类访问限制在 HTTPS 安全上下文并按目标地址空间授权。[Chrome 本地网络访问指南](https://developer.chrome.com/docs/modern-web-guidance/guides/security/local-network-access?hl=en)

避免把“本机 `http://localhost` 可访问”等同于公网前端一定能连接。公网前端无法访问用户设备的 `localhost`；LAN 服务需有效 HTTPS 证书、明确防火墙/路由、服务端 CORS 和用户同意。若这些要求不适合用户流程，使用前端受认证后端代理。翻译服务不可用、未配置或被关闭时，frontend 应继续提供已有论文列表、元数据、检索和阅读体验，不将翻译设为依赖项。
