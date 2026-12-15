# 快速开始

中文 | [English](quickstart.en.md)

AI Conference Papers 收录 2023–2026 年 11 个 CCF-A 会议主会论文 97,155 篇。同一份语料，两个入口：人用网页查，Agent 用代码查。按你的目的选一条路线，每条都能独立走完。

![AI Conference Papers 首页](https://raw.githubusercontent.com/Violet2726/ai-conference-papers/frontend/docs/images/home.png)

| 你想做什么 | 路线 | 需要安装 |
|---|---|---|
| 查论文、读摘要、整理阅读清单 | [路线一：直接用网站](#路线一直接用网站) | 无 |
| 离线使用，或改前端代码 | [路线二：本地跑前端](#路线二本地跑前端) | Python 3.10+ |
| 翻译论文标题、摘要或全文 PDF | [路线三：加翻译服务](#路线三加翻译服务byok) | Python 3.12 + uv，或 Docker |
| 让 Agent / 脚本检索论文 | [路线四：Python SDK](#路线四python-sdkagent-检索) | Python 3.10+ |

仓库有三个独立分支（`main` 数据与 SDK、`frontend` 网站、`services` 翻译服务），历史互不相交。需要哪个就单独克隆哪个，不要合并分支。

## 路线一：直接用网站

打开 <https://ai-conference-papers-web.vercel.app/>，无需注册。按会议和年份加载论文分片后即可检索标题、作者、摘要和研究方向，筛选、比较（2–5 篇）、阅读清单、个人笔记和 BibTeX/RIS/CSV 导出都在浏览器本地完成；笔记和清单只存本机。

检索以原始学术元数据和英文术语为基础，不支持中文检索词——用英文关键词效果最好。

## 路线二：本地跑前端

需要 Python 3.10+，不需要 Node，也没有构建步骤。

```bash
git clone -b frontend https://github.com/Violet2726/ai-conference-papers.git acp-frontend
cd acp-frontend
python tools/update_data.py
python -m http.server 8765 --bind 127.0.0.1 --directory .
```

打开 <http://127.0.0.1:8765/>。`tools/update_data.py` 按 `data-version.json` 固定的快照下载并校验 42 个数据分片（约 52 MB），生成本地 `assets/data/`；之后离线也能用。更新数据时重跑这条命令即可。

## 路线三：加翻译服务（BYOK）

翻译是可选的自部署服务：你提供模型端点和 API Key，项目不提供模型额度，也没有共享译文库。网站本身不跑模型，检索阅读不受翻译服务影响。

需要 Python 3.12 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)（或 Docker，见下）。

```bash
git clone -b services https://github.com/Violet2726/ai-conference-papers.git acp-services
cd acp-services
uv sync --locked --group dev
uv run scisvc create-client --label researcher
```

`create-client` 显示的令牌**只显示一次**，先存好。然后启动服务（把令牌填进环境变量）：

```powershell
# Windows PowerShell
$env:SCISVC_CLIENT_TOKEN="粘贴上一步的令牌"
uv run uvicorn scisvc.app:app --reload
```

```bash
# macOS / Linux
SCISVC_CLIENT_TOKEN="粘贴上一步的令牌" uv run uvicorn scisvc.app:app --reload
```

Docker 路线：把 `.env.example` 复制为 `.env`，然后 `docker compose up --build -d`，再 `docker compose exec services scisvc create-client --label lab-member` 建令牌。Compose 默认只绑定本机 `127.0.0.1:8000`。

接着打开网站（[线上站](https://ai-conference-papers-web.vercel.app/)或路线二的本地前端），进入翻译面板，填三样东西：

1. 服务地址：`http://localhost:8000`
2. 客户端令牌：上面 `create-client` 显示的令牌
3. 模型端点和 API Key：你自己的（OpenAI 兼容接口均可）

连接成功后即可翻译标题与摘要，或在论文阅读页提交全文 PDF 翻译，产物为双语/中文 PDF。几个容易踩的点：

- **CORS**：默认只允许线上站和 `localhost:3000`。用本地前端（`127.0.0.1:8765`）连接时，把该来源加进 Services 的 `CORS_ORIGINS` 环境变量（或 `.env`），重启服务。用线上站连本地服务不用改。
- **Chrome 本地网络权限**：线上站访问你电脑上的 `localhost:8000` 时，浏览器可能弹窗询问本地网络访问，允许即可。
- **Key 不保存**：客户端令牌和模型 API Key 只存在当前浏览器标签页内存中，刷新或关标签页后要重填。这是刻意的安全设计，不是 bug。
- **费用**：翻译调用你自己的模型额度；全文 PDF 一篇通常消耗数十万 tokens，先用标题摘要试通再跑全文。
- 译文质量未经语义逐段验证，技术含义和术语请对照原文核对。

## 路线四：Python SDK（Agent 检索）

`confpapers` 只用 Python 标准库，检索元数据与摘要（BM25 排序），不读 PDF 正文。

```bash
pip install git+https://github.com/Violet2726/ai-conference-papers.git
python -m confpapers search "multi-agent debate" -y 2025-2026
```

也可以克隆后直接跑：`git clone --depth 1 https://github.com/Violet2726/ai-conference-papers.git`，在仓库目录里执行同样的 `python -m confpapers ...`。数据按需下载、SHA-256 校验、本地缓存为不可变快照。Python API（`load` / `get` / `search` / `facets` / `iter_papers`）和导出格式（BibTeX / CSV / Markdown / JSONL）见 [main 分支 README](../README.md)。

## 常见问题

**网站打开了，但检索不到论文？**
先按会议和年份加载分片（首页「选择检索范围」），加载后才能检索。检索词用英文；标题、摘要、研究方向支持 BM25 排序和词干匹配。

**翻译面板连不上本地服务？**
依次检查：Services 进程是否在跑（浏览器打开 <http://localhost:8000/healthz> 应有响应）；服务地址是否填 `http://localhost:8000`；用本地前端时 `CORS_ORIGINS` 是否包含你的前端来源；Chrome 是否拒绝了本地网络访问权限（在站点设置里改回允许）。

**令牌丢了怎么办？**
令牌只显示一次，无法找回。再跑一次 `uv run scisvc create-client --label researcher` 建一个新令牌即可，旧令牌对应的任务历史不会迁移。

**数据多久更新一次？**
快照日期见 [main 分支 README](../README.md) 的数据概况表。数据更新靠人工采集校验后发布新快照，网站和 SDK 消费的都是固定快照，不会悄悄变化。

**翻译会把论文发给第三方吗？**
翻译内容只发给你自己配置的模型服务商，不经过项目方的任何服务器；Services 本身跑在你自己的机器上。

**可以商用 / 二次开发吗？**
代码按分支许可发布：`main` 与 `frontend` 为 MIT，`services` 因 PDF 引擎为 AGPL-3.0-only。论文标题、摘要和 PDF 的权利属于作者与出版方，不在代码许可范围内。
