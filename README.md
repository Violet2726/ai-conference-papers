# AI Conference Papers

[在线检索](https://ai-conference-papers-web.vercel.app/) · [SDK 与离线目录](https://github.com/Violet2726/ai-conference-papers/releases/tag/data-2026.12.22) · [网页源码](https://github.com/Violet2726/ai-conference-papers/tree/frontend) · [可选翻译服务](https://github.com/Violet2726/ai-conference-papers/tree/services)

[English](README.en.md) · [Agent 使用规约](confpapers/AGENT.md) · [查询与证据](docs/schema.md) · [来源范围](docs/sources.md) · [维护与复现](docs/maintenance.md)

默认分支 `sdk` 提供面向 Agent 的 Python 库、命令行和同版离线目录。检索论文、核对出处，把同一批候选交给研究者复核。SDK 和 CLI 运行时只用 Python 标准库。无需账户、联网搜索服务、模型或付费订阅。没有遥测。

## 离线查找第一篇论文

**源码树和 wheel 都自带全量目录**。用 Python 3.12 或更高版本，无需下载数据、初始化数据库或创建索引。从源码树运行 `python -m confpapers`，也可以在单独的虚拟环境里安装[当前 wheel](https://github.com/Violet2726/ai-conference-papers/releases/download/data-2026.12.22/confpapers-2026.12.22-py3-none-any.whl)。

~~~sh
python -m pip install --no-index ./confpapers-2026.12.22-py3-none-any.whl
confpapers status
confpapers search '"retrieval augmented generation"' --edition acl/2023 --limit 5
confpapers get acl-2023-short.133 --fields title,authors,abstract,url,evidence
~~~

上面的检索限定了 ACL 2023 主会长、短文 1,075 条。短语命中 2 条。去掉短语引号后，三个词可分别出现在不同字段，共 5 条。省略 `--edition` 即可搜索全部会议。

已经有原题名时，用 `--title` 保留词序。标题中的冒号、引号、星号和 `OR` 不会触发查询指令。[题名示例](docs/quickstart.md)也可直接用于 SDK、导出与分享链接。

~~~sh
confpapers search --title "Back to the Future: Toward a Hybrid Architecture for Ad Hoc Teamwork"
~~~

## 确认数据范围

内置目录覆盖 2023–2026 年 11 个会议的 42 个届次，共 **97,150 条书目**。其中 **20,330 条带可查摘要**，来自 ACL 主会和 ICML 的正式出版卷。其余记录会注明摘要缺失或仅提供链接的原因。检索覆盖书目与获准收录的摘要。会议录用日程与已出版卷册分开标记。

数据位于 `confpapers/data/`，清单指纹在 `confpapers/pin.json`。普通查询只校验读取的分块。要检查全部文件、查阅各届覆盖范围，可运行下列命令。

~~~sh
confpapers verify
confpapers status --detail
confpapers search '"high dimensional spheres"' --edition iclr/2023
~~~

最后一条精确定位到 [ICLR 2023 的原始条目](https://openreview.net/forum?id=r90KYcuB7JS)。这份资料只支持从题名、署名和来源核对它。要了解具体结论，请打开原文。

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

代码使用 [MIT](LICENSE)，目录资料保留各自适用的条件。随包摘要取自 [ACL Anthology](https://aclanthology.org/faq/#copyright) 和 [PMLR](https://proceedings.mlr.press/pmlr-license-agreement.html) 的出版文本。获准摘要按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 保留署名、原始链接与文本整理说明。引用时应标注原论文。其他来源仅保留书目事实和链接。各来源数据库的使用条件独立适用，详见[范围与限制](docs/sources.md)。链接不授予下载或改编原文的权限。

如发现错配或需要订正，请在[项目问题区](https://github.com/Violet2726/ai-conference-papers/issues)提供公开 ID、指纹和原站依据，无需上传 PDF、密钥、私人笔记或完整日志。
