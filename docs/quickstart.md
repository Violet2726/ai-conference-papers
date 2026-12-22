# 从一个问题到可复核的论文清单

[English](quickstart.en.md) · [回到首页](../README.md) · [查询契约](schema.md)

## 1　先确认本地版本

首次运行 `confpapers status` 会返回 `SNAPSHOT_MISSING` 和退出码 3。运行 `confpapers sync` 安装内置 ACL 2023，由本地文件解压，无需联网。通过环境变量 `CONFPAPERS_HOME` 或子命令前的 `--root` 指定一个独立的资料目录。不要把它放到待安装的源目录内。

~~~sh
confpapers --root ./research sync
confpapers --root ./research verify
confpapers --root ./research status
~~~

下文省略 `--root`，使用默认目录。如果你选择了自定义目录，请在每次调用中使用相同设置。要直接读一份未安装的、可信的解压目录，请同时提供 `--root` 与子命令后的 `--snapshot`。

## 2　先看候选，再取证据

~~~sh
confpapers search 'retrieval augmented generation' --edition acl/2023 --facets years,tracks
confpapers search '"retrieval augmented generation"' --edition acl/2023 --fields title,match
confpapers resolve 'https://aclanthology.org/2023.acl-short.133/'
confpapers get acl-2023-short.133 acl-2023-long.467 --fields title,authors,abstract,url,evidence
~~~

在真实 ACL 样本中，第一条的总数为 5，第二条为 2。前者允许跨字段，后者要求同一字段且连续。摘要没有进入本次发行时，读取 `abstract_missing`，从原始条目核对。不向用户声称已读全文。

~~~python
from confpapers import Catalog, Query

with Catalog.open() as db:
    query = Query(q="retrieval", editions=["acl/2023"])
    after = None
    while True:
        result = db.search(query, fields=["title"], cursor=after, limit=5)
        for paper in result.items:
            print(paper.id, paper.title)
        after = result.next_cursor
        if after is None:
            break
~~~

跨次调用保留 `snapshot`。游标绑定查询、排序、投影与分面。可以缩小下一页的条数或字节预算。改条件时从第一页开始。发生部分失败，按索引查看 `items` 的状态。看见 `OUTPUT_TOO_SMALL` 时请求更少字段，或按 `error.details.minimum` 提高预算。

## 3　交接

~~~sh
confpapers link 'retrieval' --edition acl/2023 --paper acl-2023-short.133
confpapers export 'retrieval' --edition acl/2023 --format review --select acl-2023-short.133 --output review.json
confpapers export 'retrieval' --edition acl/2023 --format bibtex --output refs.bib
~~~

每个输出都有附带校验摘要的 `.receipt.json` 回执。默认不覆盖文件。用 `--output -` 将目标文件写到 stdout，此时不额外写回执，需检查进程退出是否成功。复核文件只列公开条件及选择，收件方须按相同指纹重新执行。链接的片段仍会留在历史记录中，分享前检查条件。笔记、模型请求和令牌不属于公开复核。

## 4　更换和恢复

`sync --from <目录或 ZIP> --snapshot <可信 SHA-256>` 在临时目录完成校验，再切换指针。旧版本保留。用 `Catalog.open(snapshot=旧指纹)` 读取某一已安装版本。重新执行旧包的安装命令可切回。要修复已安装文件，用已核对的原包再次安装相同指纹，损坏副本将保留在 `quarantine`。输入损坏时，先重新获得匹配文件，不编辑清单或手动改名绕过。

显式的 `sync --release <发行标签> --snapshot <可信指纹>` 才会访问仓库 Release 附件。这个候选没有上传，使用离线包。其他查询命令不联网。范围外和未收录均不能推断某一方向没有研究成果。
