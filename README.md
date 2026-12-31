# AI Conference Papers

[在线检索](https://ai-conference-papers-web.vercel.app/) · [目录清单](confpapers/data/manifest.json) · [网页源码](https://github.com/Violet2726/ai-conference-papers/tree/frontend) · [可选翻译服务](https://github.com/Violet2726/ai-conference-papers/tree/services)

[English](README.en.md) · [Agent 使用规约](confpapers/AGENT.md) · [查询与证据](docs/schema.md) · [来源范围](docs/sources.md) · [维护与复现](docs/maintenance.md)

Python SDK 和命令行面向需要定位出处、检索和交付候选清单的 Agent。安装包内含完整离线目录和 Web、iOS 共用的原生检索核心。无需额外的 Python 运行依赖、账户、远程检索服务或模型。没有遥测。

## 离线查找第一篇论文

在 [Offline catalog](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ci.yml?query=branch%3Adev%2Fsdk) 选择通过验证的 `dev/sdk` 提交。登录 GitHub，按系统与 CPU 下载对应的 `confpapers-*` 产物并解压。在解压目录使用标准 CPython 3.12 或更新版本的虚拟环境执行。安装、校验和首次查询均可断网。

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

## 确认数据范围

内置目录覆盖 2023–2026 年的 11 个会议、42 个届次。**97,150 条书目中有 97,036 条带摘要**。其余 114 条仍可按题名、署名和标识查找。`--with-abstract` 只看有摘要的候选。检索范围不包含 PDF 正文。

数据位于 `confpapers/data/`，清单指纹在 `confpapers/pin.json`。普通查询只校验读取的分块。要检查全部文件、查阅各届覆盖范围，可运行下列命令。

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

代码使用 [MIT](LICENSE)。用 `evidence.abstract.locator` 核对实际采用的文本，`evidence.preprint` 单独标明相关预印本。引用时按原顺序保留作者、题名和出处。见[来源与范围](docs/sources.md)和[署名说明](docs/data-disclaimer.md)。

如发现错配或需要订正，请在[项目问题区](https://github.com/Violet2726/ai-conference-papers/issues)提供公开 ID、指纹和原站依据，无需上传 PDF、密钥、私人笔记或完整日志。
