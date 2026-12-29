# 账号、同步与云端翻译

用户操作见[阅读工作台](../README.md#个人资料和离线使用)。线上站点由 `frontend` 分支交付。纯静态构建仍提供公开检索、本机资料、离线目录和自托管翻译。

## 运行边界

| 模块 | 职责 |
| --- | --- |
| `sdk` | 发布论文目录、定位索引和快照契约。浏览器通过 Web Worker 检索固定版本的静态分块。 |
| `frontend/src` | 同一套阅读界面和本地事务。匿名书库在当前站点保存。登录后独立缓存对应账号的记录和待提交变更。 |
| `api/account.ts` | 邮箱验证码、会话、个人资料、增量同步、模型配置、密钥管理、导出和删除。 |
| `api/translation.ts` | 按账号检查模型、签发上传下载权限、管理原件、创建与取消任务、查询记录和回执。 |
| `api/worker.ts` | 消费 Vercel Queues 消息，调度独立计算实例，核验输出并更新 PostgreSQL。 |
| `services` | 独立 Python 翻译引擎，可自托管。云端使用[单次执行协议](https://github.com/Violet2726/ai-conference-papers/blob/services/docs/cloud.md)。引擎不需要账号、数据库或存储管理员权限。 |

三个同源 Functions 共享 `server/` 里的业务模块。[数据库结构](../db/schema.sql)保留六张表。`accounts` 以 Descope 的签名主体绑定内部 UUID，邮箱和昵称可独立于该 UUID。`library` 存储书库记录，`models` 存储模型参数与密文，`jobs` 存储单个任务的请求、状态、执行代次和累计用量，`files` 存储私有对象元数据，`operations` 关联同一用户的幂等提交和已受理资源。

## 部署

1. 在 Vercel 关联仓库，生产分支选 `frontend`，使用仓库内的 `vercel.json` 与 Node.js 24。默认 Functions、Sandbox 和数据库使用 `iad1`。使用 Vercel Marketplace 的 **Neon Free**，关闭内置认证。连接私有 Vercel Blob。预览与生产使用独立数据库和密钥。预览数据库名可用 `ACP_DATABASE_NAME` 选定。连接、权限与容量仍由所在的 Neon 项目管理。
2. 接入 **Descope User Auth Free**。在 [One-time Password 设置](https://docs.descope.com/auth-methods/otp/settings) 打开 **Enable API & SDK**，邮箱用 Descope 连接器与系统模板。设置六位验证码、3 分钟有效期、10 分钟会话令牌及 30 天刷新令牌。服务端 SDK 校验会话并在需要时刷新。站点使用同源、Secure、HttpOnly、SameSite=Lax 的主机 Cookie。在应用请求中校验账号 UUID，防止已切换账号的标签页继续写入。
3. 给各环境准备下表的变量。用只包含目标环境数据库连接的终端运行 `npm ci`、`npm run db:apply`。初始脚本可以重复执行。发布前核对当前数据库和权限，预览验收使用单独的数据。不要把云端凭据放入客户端变量或 Git。
4. 在同一个 Git 对象库中获取前端固定的 Services 和 SDK 提交。用目标 Vercel 项目授权运行 `node tools/translation-image.ts`。脚本只归档固定提交中的代码、依赖清单和定位数据，完成隔离渲染、目录与空模型配置检查后创建基础快照。将返回的快照 ID 写入 `ACP_SANDBOX`。运行用户任务的实例一律不做快照。
5. 先部署 Preview。使用真实邮箱和两个独立浏览器核验登录、模型、任务、保存和下载。生产发布前先应用可重复执行的数据库脚本，确认没有正在运行的旧任务，核对 `ACP_SANDBOX` 与固定的 Services 提交。推送正式分支会触发部署。通过域名、部署标识和 CI 结果核对交付。保留可回滚的发布镜像，清理前核查旧部署和在途任务的引用。

| 配置 | 用途 |
| --- | --- |
| `VITE_ACCOUNTS=1` | 仅公开功能开关。未启用时可直接分发静态站点。 |
| `DESCOPE_PROJECT_ID` | Marketplace 提供的项目 ID。登录和校验无需管理密钥。 |
| `DATABASE_URL` | Neon 池化连接地址。使用 TLS 校验，事务内锁定目标记录。 |
| `ACP_DATABASE_NAME` | 可选的数据库名。当前预览使用 `papers_preview`，生产使用连接地址自带的数据库。 |
| `BLOB_READ_WRITE_TOKEN` 或 `BLOB_STORE_ID` | 私有 Blob 授权，留在 Functions。Sandbox 只接收指定文件、时限和操作的签名地址。 |
| `ACP_SANDBOX` | 与 [Services 源码版本](../src/translation/endpoint.ts) 一致的基础快照。 |
| `ACP_KEY_VERSION` 和 `ACP_KEY_V1` | 当前版本号及独立的 Vercel Secret。每个环境生成不同的 32 随机字节并编码为标准 Base64。 |
| `ACP_SLICE_SECONDS` | 可选的接续演练参数。正常发布留空。 |

## 个人资料与模型

同一账号的本地记录与待提交变更在一笔 IndexedDB 事务中写入。前端带上记录基准版本、变更 UUID 和拉取游标。服务端锁定账号行，将已接纳的新增、修改或删除分配到单调递增的提交序列。删除保留无内容的版本标记。客户端每页合并已确认结果和变更，持久化游标时保留请求飞行期间的新编辑。两个设备改不同字段时按字段合并。并发修改同一笔记时保留本机副本，支持人工选择。匿名导入只复制缺失记录。

模型配置包含自定义兼容 HTTPS 地址、名称、模型 ID、默认选择、JSON 模式、推理参数与 token 参数格式。服务端仅返回密钥存在状态。密钥使用 AES-256-GCM、随机 96 位 nonce 和 128 位认证标签加密。认证数据绑定账号、配置版本或任务、基础地址。模型修改以版本号校验。使用中的配置更新时，在同一事务内将原密钥重新加密绑定至在途任务。排队和运行中的任务保持原参数，后续任务使用新版本。仍被直接引用的密钥或配置需在相关任务完成或取消后清除。单次密钥及在途任务的独立密文随终态事务擦除。

账号保存 PDF 页段、输出格式和保留偏好。设置跨设备写入时检查版本。可见标签页每 45 秒及回到前台、恢复网络时核对模型、任务和文件状态，同浏览器用 BroadcastChannel 通知变更。任务的更新时间和产物状态共同标记版本，包括删除和过期。站内阅读器只在打开已校验的 PDF 时加载。书库记录以原件 SHA-256 和页段区分位置，单双语结果共享原文页码，不同页段的并发编辑分别合并。禁用阅读历史时不记录页码。清空历史会清除各原件及页段的位置。

导出使用一致的只读快照，包含资料、书库、模型参数、任务和文件清单。验证码、模型密钥、签名链接和执行参数不会导出。退出全部设备会撤销 Descope 刷新令牌，数据库的 `revoked_at` 同时使已签发的旧会话失效。永久删除应用资料需要新的邮箱验证码，先完成或取消活跃任务。Descope 保留邮箱登录身份，其他设备可能仍有离线缓存。

### 密钥轮换

1. 在目标环境加入新 Secret，例如 `ACP_KEY_V2`。暂时保留 V1 和原版本号。先发布同时能读取两版的应用，确保回滚版本也能读取新密文。
2. 将 `ACP_KEY_VERSION` 改为 `2`，部署并验证新写入。待仅持有旧版密钥的运行任务结束后，用一次性的构建参数 `--build-env ACP_ROTATE_KEYS=1` 部署同一代码。构建会调用 `npm run db:rotate`，每批锁定并更新 50 行。失败后保留两把密钥，修复问题后可重复执行。
3. 核对 `models.secret->>'version'` 与 `jobs.one_time_key->>'version'` 的分组计数，确认旧版密文和仍在写入旧版的部署均已退出。验证模型复用，按备份与恢复策略保留必要的密钥，最后再从活动环境移除旧版本。切勿输出密钥或用户密文。

## 任务与文件

任务和操作回执在同一个 PostgreSQL 事务中受理。账号行锁和唯一索引防止重复受理。活跃任务签名涵盖原件、目标、页段、输出组合、引擎、模型配置版本、用户预算、保存方式和接续来源。单次密钥使用按账号隔离的带密钥摘要区分。客户端丢失响应后通过 `POST operations/{key}/resolve` 核对。服务器在同一账号行锁下返回已受理、已删除或明确未受理。未受理的编号随即封存，迟到的提交不能启动任务。只读查询本身不封存编号。

`jobs.tick` 和 `wake_at` 随任务状态提交，记录下一次调度意图。提交后通知 [Vercel Queues](https://vercel.com/docs/queues/concepts) 的 `paper-jobs` 主题。队列消息只携带任务 ID 和代次。发布失败会在当前 Function 可用时间内退避重试。独立的 [Vercel Schedules](https://vercel.com/docs/schedules/handle-runs) 静态计划 `recover-paper-jobs` 每 30 分钟向同一主题投递检查通知，重新派发逾期 90 秒以上的任务。它只做异常补偿。Hobby 存在 [15 分钟调度抖动及每账期运行次数限制](https://vercel.com/docs/schedules/limits)，补偿时间受平台可用性影响。Preview 的计划通常停用，可用 `vercel schedules invoke recover-paper-jobs --user <id>` 在 CLI 预览中演练。生产通过 `vercel schedules list` 核对。

消费者按任务加锁，丢弃陈旧代次。先持久化计算槽和实例名，再启动指定快照。命令 ID 和截止时间落库后才通过 stdin 写入任务和密钥。命令回执丢失时只观察已绑定实例。取消推进代次，停止实例，移除私有中间文件并释放槽。没有可核验结果时任务停止，无法确定是否已计费的请求不会自动重发。

PDF 的成功响应以输入摘要和出现次序索引。宿主在观察进度时校验检查点的长度、SHA-256 和回复数。首次保存后，每积累至少五条新回复就更新一次。512 KiB 以内的滚动检查点和进度在同一数据库事务中提交，只保留最新一份。较大检查点与会话交接文件放在私有 Blob。进程意外退出后按需将小检查点发布至私有 Blob 以供接续。成功和取消时删除检查点，失败时最多保留七天。只有引擎明确在下一次模型请求前暂停、且检查点通过核验时自动接续。重新打开的实例重验原件指纹，复用已完成的响应，累计实际报告的用量并扣除用户预算。失去执行结果时显示不确定状态，由用户核对供应商记录再决定是否继续。

版本化的 arXiv 来源必须由用户主动选用。会议取件失败时可打开原文，在浏览器下载后上传。关联上传在隔离进程中对照固定目录核对首页题名，保存可识别的版本号、页数和 SHA-256。题名相符不能证明与会议原件逐字节一致。局部重译和接续会再次核验同一份私有原件，前者只处理选定页段并产生独立译稿。

私有原件由浏览器直传，或由隔离进程从公开 HTTPS 地址获取。显式填写的文献名称可跨设备查看。模型请求固定目的主机和路径，解析到公网地址并保持 TLS 主机名，禁止模型重定向。出版方取件不携带用户 Cookie。所有请求的产物都通过长度与 SHA-256 校验后，才在同一事务中发布。浏览器下载时二次校验。模型调用不提供完整用量时显示未报告或部分用量。

| 资源 | 保留方式 |
| --- | --- |
| 账号、书库、模型、任务历史、已存摘要 | 长期保存。清空密钥、删除任务、删除书库内的摘要是不同操作。 |
| PDF、独立上传、失败任务的检查点 | 文件默认 7 天可用。成功译稿与原件可在到期前选择长期保存。独立上传单独管理。调度检查同时清理过期的小检查点，私有文件使用 [Blob TTL](https://vercel.com/docs/vercel-blob/using-blob-sdk) 回收临时文件，实际物理清理可能晚于可访问期限。 |
| 上传预留与临时授权 | 预留 15 分钟，浏览器直传授权最长 10 分钟，下载授权最长 90 秒。链接不得外传。 |

## 资源与日常维护

- [Sandbox Hobby](https://vercel.com/docs/sandbox/pricing) 单次最多 45 分钟，团队最多并发 10 个实例。默认在 2,110 秒处寻找下一次安全交接点，单次引擎最长 2,400 秒，给写入和关停留出时间。内存、磁盘、单次文件大小及供应商容量会限制任务。当前单文件输入最多 96,000,000 字节，单任务输出合计最多 192 MiB，渲染工作区 4 GiB。支持连续选页，按实际页数和所需资源预检。
- 构建发布镜像前检查 [Sandbox 快照用量](https://vercel.com/docs/sandbox/pricing)。Hobby 的快照存储额度为 15 GB。若隔离渲染已通过，保存快照时才返回 402，先核对已持有的快照和平台返回的额度类别。保留当前线上、回滚和仍有任务引用的镜像，只删除确认停用的构建快照。
- 在团队 Usage 核对 Blob 高级操作、部署存储和 Sandbox 活跃 CPU。上传新文件并设置 1 到 60 天 TTL 各计一次高级操作，删除不返还已用次数。前端开发用本地正式目录做重复回归，按发布候选合并预览。引擎版本和目录未变时复用已验证的空白计算镜像。
- 查看 [Vercel Functions](https://vercel.com/docs/functions/limitations)、[Queues](https://vercel.com/docs/queues/pricing)、[Blob](https://vercel.com/docs/vercel-blob/usage-and-pricing)、[Neon](https://neon.com/docs/introduction/plans) 和 [Descope](https://www.descope.com/pricing) 的用量与计划。免费额度属于平台或项目，耗尽时能力可能暂停。模型费用由用户选择的提供方结算。
- 若任务停止推进，使用响应的 `X-Request-Id` 和任务 ID 检索 Vercel 日志。关注 `http.failure`、`database.retry`、`job.accepted`、`queue.deferred`、`queue.recovered`、`job.transition` 与 `job.retry`，日志仅记录阶段、标识、错误类别、计数和时间。核对 `jobs.status`、`tick`、`wake_at`、`deadline` 和队列投递状态。需要时手动触发补偿检查。供应商结果未知时不要把任务改回排队状态。
- 本地回归使用 Node.js 24 和独立 PostgreSQL。令 `DATABASE_URL` 与 `ACP_TEST_DATABASE_URL` 都指向测试库，运行 `npm run db:apply`、`npm run check`、`VITE_ACCOUNTS=1 npm run build` 和 `VITE_ACCOUNTS=1 npm run test:e2e -- tests/account.spec.ts`。浏览器测试隔离邮件发送，验收发布时另用真实邮件、模型和私有文件。
