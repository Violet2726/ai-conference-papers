# 账号、同步与云端翻译

用户操作见[阅读工作台](../README.md#个人资料和离线使用)。线上站点由 `frontend` 分支交付。纯静态构建仍提供公开检索、本机资料、离线目录和自托管翻译。

## 运行边界

| 模块 | 职责 |
| --- | --- |
| `sdk` | 发布论文目录、定位索引和快照契约。浏览器通过 Web Worker 检索固定版本的静态分块。 |
| `frontend/src` | 同一套阅读界面和本地事务。匿名书库在当前站点保存。登录后独立缓存对应账号的记录和待提交变更。 |
| `api/account.ts` | 邮箱验证码、会话、个人资料、增量同步、模型配置和密钥管理。 |
| `api/translation.ts` | 按账号检查模型、签发上传下载权限、管理原件、创建与取消任务、查询记录和回执。 |
| `api/worker.ts` | 消费 Vercel Queues 消息，调度独立计算实例，核验输出并更新 PostgreSQL。 |
| `services` | 独立 Python 翻译引擎，可自托管。云端使用[单次执行协议](https://github.com/Violet2726/ai-conference-papers/blob/services/docs/cloud.md)。引擎不需要账号、数据库或存储管理员权限。 |

三个同源 Functions 共享 `server/` 里的业务模块。[数据库结构](../db/schema.sql)保留六张表。`accounts` 以 Descope 的签名主体绑定内部 UUID，邮箱和昵称可独立于该 UUID。`library` 存储书库记录，`models` 存储模型参数与密文，`jobs` 存储单个任务的请求、状态、执行代次和累计用量，`files` 存储私有对象元数据，`operations` 关联同一用户的幂等提交和已受理资源。

## 部署

1. 在 Vercel 关联仓库，生产分支选 `frontend`，使用仓库内的 `vercel.json` 与 Node.js 24。默认 Functions、Sandbox 和数据库使用 `iad1`。使用 Vercel Marketplace 的 **Neon Free**，关闭内置认证。连接私有 Vercel Blob。预览与生产使用独立数据库和密钥。预览数据库名可用 `ACP_DATABASE_NAME` 选定。连接、权限与容量仍由所在的 Neon 项目管理。
2. 接入 **Descope User Auth Free**。在 [One-time Password 设置](https://docs.descope.com/auth-methods/otp/settings) 打开 **Enable API & SDK**，邮箱用 Descope 连接器与系统模板。设置六位验证码、3 分钟有效期、10 分钟会话令牌及 30 天刷新令牌。服务端 SDK 校验会话并在需要时刷新。站点使用同源、Secure、HttpOnly、SameSite=Lax 的主机 Cookie。在应用请求中校验账号 UUID，防止已切换账号的标签页继续写入。
3. 给各环境准备下表的变量。用只包含目标环境数据库连接的终端运行 `npm ci`、`npm run db:apply`。初始脚本可以重复执行。发布前核对当前数据库和权限，预览验收使用单独的数据。不要把云端凭据放入客户端变量或 Git。
4. 在同一个 Git 对象库中获取前端固定的 Services 和 SDK 提交。用目标 Vercel 项目授权运行 `node tools/translation-image.ts`。脚本只归档固定提交中的代码、依赖清单和定位数据，完成隔离渲染、目录与空模型配置检查后创建基础快照。将返回的快照 ID 写入 `ACP_SANDBOX`。运行用户任务的实例一律不做快照。
5. 先部署 Preview。用真实邮箱和两个独立浏览器核验登录、资料、模型、任务和下载。生产候选用 `vercel deploy --prod --skip-domain` 创建，检查同源接口、账号和私有文件后再提升到正式域名。保留一个可运行的发布快照，删除旧快照前确认没有活动任务或保留的部署引用它。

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

模型配置包含自定义兼容 HTTPS 地址、名称、模型 ID、默认选择、JSON 模式、推理参数与 token 参数格式。服务端仅返回密钥存在状态。密钥使用 AES-256-GCM、随机 96 位 nonce 和 128 位认证标签加密。认证数据绑定账号、配置版本或任务、基础地址。对排队和运行中的托管模型引用禁止替换或删除。单次密钥仅与该任务关联，结束时在同一状态事务中擦除。

### 密钥轮换

1. 在目标环境加入新 Secret，例如 `ACP_KEY_V2`。暂时保留 V1 和原版本号。先发布同时能读取两版的应用，确保回滚版本也能读取新密文。
2. 将 `ACP_KEY_VERSION` 改为 `2`，部署并验证新写入。待仅持有旧版密钥的运行任务结束后，用一次性的构建参数 `--build-env ACP_ROTATE_KEYS=1` 部署同一代码。构建会调用 `npm run db:rotate`，每批锁定并更新 50 行。失败后保留两把密钥，修复问题后可重复执行。
3. 核对 `models.secret->>'version'` 与 `jobs.one_time_key->>'version'` 的分组计数，确认旧版密文和仍在写入旧版的部署均已退出。验证模型复用，按备份与恢复策略保留必要的密钥，最后再从活动环境移除旧版本。切勿输出密钥或用户密文。

## 任务与文件

任务创建和消息发布共同构成受理过程。发布失败会回滚数据库写入。回执查询只读取业务状态。队列消息只含任务 UUID 和代次，消费者锁定单行后丢弃已处理代次。启动时先记录随机命名的非持久实例、命令 ID、截止时间及下一次观察，再经标准输入提交凭据。因上传、网络或浏览器关闭而未收到回执时先查操作记录。不要从浏览器轮询或用户刷新驱动任务。

[Vercel Queues](https://vercel.com/docs/queues/concepts) 提供延迟投递、租约和重试。每次处理只启动或观察一个执行实例。工作流的可重放步骤和长时间休眠适合跨服务、长等待的编排。本项目的执行与进度已由单行事务和引擎检查点管理，只使用一条队列。取消会推进代次，后台停止对应实例。网络重投仅重做观察，不重新派发状态不明的模型调用。

PDF 的成功响应以输入摘要和出现次序索引。宿主周期性持久化完整片段集，切换会话前再提交最终检查点。只有引擎明确在下一次模型请求前暂停、且检查点通过核验时自动接续。重新打开的实例重验原件指纹，复用已完成的响应，累计实际报告的用量并扣除用户预算。失去执行结果时显示不确定状态，由用户核对供应商记录再决定是否继续。

私有原件由浏览器直传，或由隔离进程从公开 HTTPS 地址获取。显式填写的文献名称可跨设备查看。模型请求固定目的主机和路径，解析到公网地址并保持 TLS 主机名，禁止模型重定向。出版方取件不携带用户 Cookie。所有请求的产物都通过长度与 SHA-256 校验后，才在同一事务中发布。浏览器下载时二次校验。模型调用不提供完整用量时显示未报告或部分用量。

| 资源 | 保留方式 |
| --- | --- |
| 账号、书库、模型、任务历史、已存摘要 | 长期保存。清空密钥、删除任务、删除书库内的摘要是不同操作。 |
| PDF、独立上传、失败任务的检查点 | 文件默认 7 天可用。成功译稿与原件可在到期前选择长期保存。独立上传单独管理。后台使用 [Blob TTL](https://vercel.com/docs/vercel-blob/using-blob-sdk) 回收临时文件，实际物理清理可能晚于可访问期限。 |
| 上传预留与临时授权 | 预留 15 分钟，浏览器直传授权最长 10 分钟，下载授权最长 90 秒。链接不得外传。 |

## 资源与日常维护

- [Sandbox Hobby](https://vercel.com/docs/sandbox/pricing) 单次最多 45 分钟，团队最多并发 10 个实例。默认在 2,110 秒处寻找下一次安全交接点，单次引擎最长 2,400 秒，给写入和关停留出时间。内存、磁盘、单次文件大小及供应商容量会限制任务。当前单文件输入最多 96,000,000 字节，单任务输出合计最多 192 MiB，渲染工作区 4 GiB。支持连续选页，按实际页数和所需资源预检。
- 查看 [Vercel Functions](https://vercel.com/docs/functions/limitations)、[Queues](https://vercel.com/docs/queues/pricing)、[Blob](https://vercel.com/docs/vercel-blob/usage-and-pricing)、[Neon](https://neon.com/docs/introduction/plans) 和 [Descope](https://www.descope.com/pricing) 的用量与计划。免费额度属于平台或项目，耗尽时能力可能暂停。模型费用由用户选择的提供方结算。
- 若任务停止推进，先查看 `jobs.status`、`tick`、`updated_at`、`deadline` 和对应队列的投递状态。结合命令 ID 和检查点计数判断已完成工作。供应商响应未知时不要手工把任务改回排队状态。恢复数据库和文件后，先核查摘要、授权和模型版本。
- 本地回归使用 Node.js 24 和独立 PostgreSQL。令 `DATABASE_URL` 与 `ACP_TEST_DATABASE_URL` 都指向测试库，运行 `npm run db:apply`、`npm run check`、`VITE_ACCOUNTS=1 npm run build` 和 `VITE_ACCOUNTS=1 npm run test:e2e -- tests/account.spec.ts`。浏览器测试隔离邮件发送，验收发布时另用真实邮件、模型和私有文件。
