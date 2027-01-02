# AI Conference Papers

[在线检索](https://ai-conference-papers-web.vercel.app/) · [English](README.en.md) · [论文目录](paperdata/release/manifest.json) · [来源与覆盖](docs/sources.md) · [查询与证据](docs/schema.md) · [维护与复现](docs/maintenance.md)

在电脑、手机或离线 Agent 中检索会议论文，核实命中段落和来源，整理个人书库，阅读原文与译文。公开目录可独立使用。登录后，Web 和 iPhone 可以同步书库、模型设置、翻译任务与文件。

| 从这里开始 | 运行与交付 |
| --- | --- |
| [Web](web/README.md) | 在仓库根目录执行 `npm ci && npm run dev`。生产构建输出到 `web/dist`。 |
| [iPhone](ios/README.md) | iOS 26 原生阅读器。按需读取会议目录和文档，设备包与模拟器分别构建。 |
| [Agent SDK 与 CLI](confpapers/AGENT.md) | 安装对应平台的 Python wheel，可完全离线使用。 |
| [翻译引擎](translation/README.md) | 进入 `translation/` 独立构建，按需安装 PDF 处理能力。 |

[共享引擎](core/) 在原生库、WebAssembly 和 Python 中执行相同的检索、排序、证据定位与版面计算。Web 和 iPhone 的书库同步共用同一套回执校验与冲突处理规则。[论文数据](paperdata/) 负责从来源记录编译索引、验证并发布目录。[云端](cloud/) 通过 [API](api/) 提供账号、同步、存储与任务调度。[公共契约](contracts/) 不依赖客户端界面。引擎、数据、客户端和服务可以在同一提交中修改，按[实际依赖](tools/impact.py)分别构建。

## Agent 的离线检索

Python SDK 和命令行面向需要定位出处、检索和交付候选清单的 Agent。安装包内含完整离线目录和 Web、iOS 共用的原生检索核心。无需额外的 Python 运行依赖、账户、远程检索服务或模型。没有遥测。

### 查找第一篇论文

在 [GitHub Actions](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ci.yml?query=branch%3Adev%2Fmonorepo) 选择通过验证的 `dev/monorepo` 提交。登录 GitHub，按系统与 CPU 下载对应的 `confpapers-*` 产物并解压。在解压目录使用标准 CPython 3.12 或更新版本的虚拟环境执行。安装、校验和首次查询均可断网。

~~~sh
python -m pip install --force-reinstall --no-index --find-links . confpapers
python -m confpapers status
python -m confpapers search '"retrieval augmented generation"' --edition acl/2023 --limit 5
python -m confpapers get acl-2023-short.133 --fields title,authors,abstract,url,evidence
~~~

Windows x64 选 `windows-2025`，Windows ARM64 选 `windows-11-arm`。Apple Silicon 选 `macos-26`，Intel Mac 选 `macos-26-intel`。Linux 需要 glibc 2.34 或更新版，按 x86_64 和 ARM64 选择 `ubuntu-24.04` 或 `ubuntu-24.04-arm`。产物附带 SHA256SUMS。建议从源码目录外运行，升级时在新产物目录重跑安装命令并执行 `python -m confpapers verify`。开发者参见[源码构建](docs/maintenance.md)。

上面的检索限定了 ACL 2023 主会长、短文 1,075 条。短语命中 2 条。去掉短语引号后，三个词可分别出现在不同字段，共 5 条。省略 `--edition` 即可搜索全部会议。

已经有原题名时，用 `--title` 保留词序。标题中的冒号、引号、星号和 `OR` 不会触发查询指令。[题名示例](docs/quickstart.md)也可直接用于 SDK、导出与分享链接。

~~~sh
confpapers search --title "Back to the Future: Toward a Hybrid Architecture for Ad Hoc Teamwork"
confpapers search DPO --expand --fields title,match --limit 5
~~~

如果只有研究问题，用 `--explore` 在题名、摘要和主题中寻找部分匹配。多个关键词检索时，论文中常一起出现的同根词也能帮助排序，例如 `retrieve` 和 `retrieval`。作者、会议和年份筛选仍然有效。需要所有条件都满足时，用默认的严格检索。

~~~sh
confpapers search --explore "How can retrieval help question answering?" --venue ACL --fields title,match
confpapers search 'ScanNet++' --venue ICCV
confpapers search --author 'Bernhard Scholkopf' --fields title,authors,match
~~~

终端阅读可加 `--format text`，例如 `confpapers search --author 'Bill Byrne' --fields title,authors,match --facets years --format text`。命中位置 `author[2][5:10]` 指原署名中第 3 位作者的第 6 到第 10 个 Unicode 码点。索引从 0 开始，右端不计入。批量 `get` 的方括号序号也从 0 开始，跨页保持输入顺序。脚本和 Agent 请使用默认 JSON。`--max-bytes` 按紧凑 JSON 计算。

## 确认数据范围

内置目录覆盖 2023–2026 年的 11 个会议、42 个届次。**97,150 条书目中有 97,035 条带摘要**。其余 115 条仍可按题名、署名和标识查找。`--with-abstract` 只看有摘要的候选。检索范围不包含 PDF 正文。

数据位于 `paperdata/release/`，清单指纹在 `paperdata/pin.json`。普通查询只校验读取的分块。要检查全部文件、查阅各届覆盖范围，可运行下列命令。

~~~sh
confpapers verify
confpapers status --detail
confpapers search '"high dimensional spheres"' --edition iclr/2023
~~~

最后一条定位到 [ICLR 2023 录用记录](https://openreview.net/forum?id=r90KYcuB7JS)。用 `--fields title,abstract,evidence` 复核摘要出处。来自预印本的摘要可能与会议出版稿有差异。

## 在 Agent 中调用

~~~python
from confpapers import Catalog, Query

with Catalog.open() as db:
    q = Query(q='"retrieval augmented generation"', editions=["acl/2023"])
    page = db.search(q, limit=5)
    print(page.snapshot, page.scope, page.total)
    ids = [hit.id for hit in page.items]
    if ids:
        details = db.get_many(ids, fields=["title", "authors", "abstract", "url", "evidence"])
        for item in details.items:
            if item.status == "ok":
                print(item.record.title, item.record.url)
        db.export(q, "review.json", "review", selected_ids=ids)
        print(db.review_link(q, paper=ids[0]))
~~~

默认一页 10 条，仅返回 ID、题名、会议与年份。先看精简候选，再批量请求证据。用 `confpapers schema search` 获取请求和返回的 JSON Schema。精确定位、续页、故障恢复与引用见[快速上手](docs/quickstart.md)。

分享时选择公开复核文件，或把 `link` 生成的片段附到使用同一快照的静态网页。私人笔记和令牌不进入任何公开导出。基础检索与选装的翻译服务互相独立。

## 开源与内容边界

SDK 与客户端使用 [MIT](LICENSE)，独立的[翻译引擎](translation/LICENSE)使用 AGPL-3.0-only。用 `evidence.abstract.locator` 核对实际采用的文本，`evidence.preprint` 单独标明相关预印本。引用时按原顺序保留作者、题名和出处。见[来源与范围](docs/sources.md)和[署名说明](docs/data-disclaimer.md)。

如发现错配或需要订正，请在[项目问题区](https://github.com/Violet2726/ai-conference-papers/issues)提供公开 ID、指纹和原站依据，无需上传 PDF、密钥、私人笔记或完整日志。
