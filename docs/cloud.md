# 云端翻译的运行与发布

读者从论文的“翻译”进入，使用个人邀请码和自己的模型配置。操作说明见 [README](../README.md#连接翻译服务)。以下步骤只供站点维护者使用。

## 执行边界

- 检索、阅读、笔记和离线目录仍由静态前端完成。翻译面板在启用云端的 HTTPS 站点上恢复同站登录。纯静态站点仍可连接独立 Services。
- [同源 Function](../api/translation.ts) 验证邀请身份和操作范围。每个身份在私有 Blob 有独立目录。单份小型索引通过 `ifMatch` 和对象 ETag 条件更新，记录操作摘要、用量、任务状态与文件指纹。先占用任务位并登记命令，再送交凭据。相同请求回执只返回原任务，同一个回执更换内容会被拒绝。
- 每次检查或翻译启动独立的非持久 [Sandbox](https://vercel.com/docs/sandbox)，不暴露监听端口。服务使用私有挂载和 PID 命名空间，丢弃额外权限，再由原有 Bubblewrap 隔离 PDF。一个进程独占临时 SQLite、文件和 TaskManager。只有纯净构建环境可创建快照。
- [后台命令](https://vercel.com/docs/sandbox/sdk/javascript) 通过标准输入收到一次任务数据。用户模型密钥不进入命令参数、环境变量、Blob、工作流或渲染器。服务使用限定用途的模型网关，只允许固定的 `POST chat/completions` 和用户主动发起的 `GET models`。不跟随重定向，不接受内网、回环和混合地址。解析后固定连接 IP，保留 TLS 主机名。出版方地址只从与站点一致的 SDK 索引解析。网络策略另行限制出站主机。
- [私有 Blob](https://vercel.com/docs/vercel-blob/private-storage) 承载文件。[预签名链接](https://vercel.com/docs/vercel-blob/using-blob-sdk) 按单个对象、方法、时长和上传大小授权。原件浏览器直传最长 10 分钟，下载链接最长 90 秒。链接在有效期内是访问凭据，勿分享。服务端检查原件大小、散列和 PDF 结构。浏览器复核每份下载的 SHA-256。
- 进度读取运行中的进程状态，关闭网页不影响已受理的任务。所有成品上传后再发布完成清单。按任务签名的回调通知 Function 合并清单并停止实例。回调失联时打开任务或历史即可核对清单和真实进程，不会重新启动工作。进程消失且没有完成清单时明确失败，用量可能未知。取消和完成按条件写入顺序处理。已发出的模型请求可能收费。
- 登录身份、书库和模型资料互相独立。新版网页的私人备份可以包含本机译文，不包含凭据或模型配置。默认密钥留在标签页，记住后以明文保存在站点存储。登出清除会话和内存中的密钥，用户选择记住的配置仍在本机。共用浏览器配置不构成安全隔离。

## 使用限额与到期

每个邀请码代表一个读者，单次部署最多 4 个。请为每人分别生成。登录 Cookie 为 Secure、HttpOnly、SameSite=Strict，有效期 30 天。服务端同时检查页面携带的读者标识，避免另一个标签页切换登录后误用配置。

| 项目 | 上限 |
|---|---|
| 并发 | 每位读者同一时间一个检查或翻译 |
| 近 24 小时 | 24 次题名摘要，6 次 PDF，10 次上传授权，24 次检查（含列表、连接和上传预检） |
| 原件 | 每份 50 MiB，120 页，每人最多 6 份 |
| 存储 | 每人 240 MiB，按实际用量和本次预留量准入，单任务译稿合计最多 140 MiB |
| 模型调用 | 题名摘要最多 3 次，PDF 最多 1,000 次。单任务输入和输出上限分别为 200 万、100 万 token |
| 执行 | 翻译最多 1,800 秒，取件、预检和发布另有有限时间。超限后不会自动重试 |

原件和任务各自开放 24 小时。未完成的上传预留 15 分钟。操作摘要保留 48 小时，删除或到期的资源不能借回执重新访问。删除任务会撤销可见性并删除其成品，独立上传的原件可在“全部任务”单独删除。已下载副本及浏览器书库由读者管理。

文件写入时均设置 `ttlDays=1`。即使无人再访问，平台也会清理。Blob 的[到期清理](https://vercel.com/docs/vercel-blob/using-blob-sdk)按 UTC 日处理，物理删除会晚于应用拒绝访问的时刻。读者索引在写入时剔除过期条目，整个索引最后一次写入后设 3 天 TTL。服务不会删除第三方模型提供方的记录。

Hobby [普通函数](https://vercel.com/docs/functions/limitations)最长 300 秒，默认请求体 4.5 MB。[Sandbox 单次会话](https://vercel.com/docs/sandbox/pricing)最长 45 分钟。计算与 [Blob 用量](https://vercel.com/docs/vercel-blob/usage-and-pricing)另受团队额度约束，额度用尽可能暂停服务。自动检查不保证语义准确。扫描、加密、附件或交互式表单类 PDF 可能被拒绝。

## 准备部署

1. 使用 Node.js 24 和已登录的 Vercel CLI，核对团队和项目。`vercel link` 关联现有项目。`npm ci` 安装锁定依赖。使用 `vercel env pull` 在受保护的本地路径获取短期 OIDC 凭据。不向模型转发此凭据。只为可信部署打开云端功能。
2. 每个环境单独创建私有存储。例如 `vercel blob create-store acp-preview --access private --region iad1 --environment preview --yes`。设置对应的 `BLOB_STORE_ID`，让 SDK 使用 Vercel OIDC。不要把存储令牌交给浏览器或实例。不要把访问真实文件的环境连接给不受信任的预览代码。
3. 从同一 Git 仓库获取 [Services 提交](../src/translation/endpoint.ts) 和 [SDK 提交](../data-version.json)。运行以下命令。镜像工具只读取指定提交里的程序和 locator 文件，不会复制本机 `.env`、运行库或论文。安装锁定的 PDF 依赖和资源并执行 `scisvc doctor --render`。仅在目录、隔离、排版检查全部通过且模型提供方数量为零时，才创建不自动过期的基础快照。将返回的 `ACP_SANDBOX` 设置为服务端环境变量。

~~~sh
git fetch origin services sdk
node --env-file=/path/to/private-vercel-env tools/translation-image.ts
~~~

4. 为每位读者生成 32 字节随机数的无填充 Base64URL 邀请码。安全交付邀请码，服务端仅保存逗号分隔的 SHA-256 十六进制验证值。验证值也用于会话签名，应作为 Secret 保管。以下示例在仓库外创建单人邀请码文件，并将验证值通过标准输入写入预览环境。

~~~sh
umask 077
invitation=$(mktemp)
node -e "process.stdout.write(require('node:crypto').randomBytes(32).toString('base64url'))" > "$invitation"
node -e "process.stdout.write(require('node:crypto').createHash('sha256').update(require('node:fs').readFileSync(0)).digest('hex'))" < "$invitation" |
  vercel env add ACP_INVITES --environment preview --sensitive --yes
~~~

5. 构建时仅向前端提供公开开关 `VITE_CLOUD_TRANSLATION=1`。不设置站点模型密钥。`npm run check` 后执行 `vercel deploy --environment preview`。两个身份分别登录，核对授权、真实摘要、指定页和全文、超出函数体积的文件、取消、进程中断和下载散列。若启用 Vercel 部署保护，需确保签名完成回调可以到达。无法回调时仍可在读者下次打开时核实结果，实例最迟在会话上限停止。
6. 验证后用独立的生产存储和邀请设置构建。`vercel deploy --prod --skip-domain` 可在不切换正式域名时检查生产配置。确认站点、模型测试和文件访问后再提升该版本或发布相同提交到生产分支。保留上一个生产部署，以便回滚。

更换 Services 或 SDK 时更新固定提交，重建并验证快照，再更新 `ACP_SANDBOX` 并部署。不要编辑正在运行的用户环境。旧部署不再使用且不用于回滚时移除其快照。撤销邀请码需移除对应的验证值并重新部署，同时退役仍接受旧验证值的历史部署。新邀请码对应新的独立空间。
