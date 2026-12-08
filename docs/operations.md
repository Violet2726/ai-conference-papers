# 自部署与运维

## 本地开发

要求 Python 3.12 和 `uv`。安装、创建 client token、启动服务：

```powershell
uv sync --group dev
uv run scisvc create-client --label researcher
uv run uvicorn scisvc.app:app --host 127.0.0.1 --port 8000 --no-access-log
```

`create-client` 只显示一次 token；保存在受控的客户端密钥存储中，不提交 `.env` 或代码仓库。撤销 client：

```powershell
uv run scisvc revoke-client --client-id <client-id>
```

`.env.example` 固定了审查时的 main snapshot commit `a54803bba32eff0c5230cb953b3340271b71ea9a`。更新论文数据时先验证 main commit，再更新 `PAPER_SNAPSHOT_REF`；空值会关闭 paper-library lookup，但 PDF upload 仍可用。

无需模型凭据即可运行真实 PDF 解析冒烟：

```powershell
uv run scisvc engine-smoke --pdf C:\path\paper.pdf
```

该命令会在 `DATA_DIR/smoke/<uuid>` 保留本机 parse-only 产物供检查，不调用模型、不翻译。

## Docker Compose

```powershell
Copy-Item .env.example .env
# 按部署环境设置 CORS_ORIGINS 和 PROVIDER_HOST_ALLOWLIST
docker compose -f compose.yaml up --build -d
docker compose -f compose.yaml exec services scisvc create-client --label lab-member
```

Compose 默认只把 HTTP 端口绑到 `127.0.0.1:8000`，使用 `/var/lib/scisvc` 持久卷缓存公开引擎资源和私有任务文件。镜像以非 root、只读 rootfs 运行。数据卷不进入 Git。Dockerfile 固定 Python 3.12.16 基础镜像 manifest digest 和 uv 0.9.28，Python 包由 `uv.lock` 固定；更新基础镜像时应有意更新 digest 并重跑 CI。 [Python 官方镜像 tag](https://hub.docker.com/layers/library/python/3.12-slim)

远程用户访问时，在反向代理处终止 TLS；公网前端只连接 HTTPS 地址。反向代理限制请求体大小和速率，CORS 使用确切 origin。不要将没有 client bearer token 的服务暴露到公网。Compose 默认资源约束为 6 GiB 内存和 2 CPU；实际容量不足时降低页数/队列并发，而不是关闭解析资源限制。

## Hosted 配置

公共托管环境至少设置：

```dotenv
DEPLOYMENT_MODE=hosted
ALLOW_PRIVATE_PROVIDER_URLS=false
PROVIDER_HOST_ALLOWLIST=api.openai.com,api.deepseek.com
CORS_ORIGINS=https://papers.example.org
SOURCE_CODE_URL=https://github.com/Violet2726/ai-conference-papers/tree/<published-services-commit>
```

`SOURCE_CODE_URL` 必须指向与部署版本完全对应、网络用户可访问的源码。只列出部署方确认过的 endpoint host。修改该列表和网络出口策略都属于运维变更。仍需 HTTPS、反向代理鉴权/速率限制、持久化卷备份策略以及模型供应商数据处理条款审查。

## 任务与恢复

- client 需要为每个全文请求生成 UUID `idempotency_key`；相同 client、同一 key 和相同非密钥配置重复提交会返回原任务，不会启动第二次翻译。Key 不包含模型 API Key 的摘要。
- 每个 client 只能有一个 queued/running PDF 任务；所有 client 共用上限为 4 的 queued/running 总任务数，worker 并发为 1。待提交上传默认每 client 3 个/150 MiB、服务总 1 GiB；单次输出不超过 200 MiB、每 client 留存总量 1 GiB、服务总量 10 GiB。
- `GET /v1/translations/{id}` 返回真实阶段和百分比。关掉浏览器不会自动取消任务；client 可调用 cancel。服务重启会将未完成任务标为失败并删除源文件，必须由 client 明确重新提交。
- 成功产物自完成起保留 24 小时，未用上传也保留 24 小时；终态元数据保留 30 天。client 可主动删除任务或上传。
- Provider 429/超时没有自动重试。再次提交全文任务会产生新的模型调用和费用。

## CI 与更新

`.github/workflows/ci.yml` 仅在 push 到 `services` 和目标分支为 `services` 的 PR 上执行锁文件同步、Ruff、10 项确定性测试、wheel 构建及 Docker build。它不依赖收费模型。没有配置 `workflow_dispatch`：GitHub 要求手动触发工作流文件存在于仓库默认分支，而本次不修改 `main`。[GitHub `workflow_dispatch` 要求](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)

本地 Docker build 未执行，因为当前验证主机没有 Docker CLI；远端 CI 将执行同一 Dockerfile。真实翻译验收与确定性 CI 分开，需在有授权模型 Key 的受控终端运行 [真实验收脚本](../scripts/real_translation_acceptance.py)。升级 BabelDOC 时应先复跑 `engine-smoke` 和真实翻译样本，再更新 `uv.lock`。
