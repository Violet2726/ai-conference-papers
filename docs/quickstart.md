# 从一个问题到可复核的论文清单

[English](quickstart.en.md) · [回到首页](../README.md) · [查询契约](schema.md)

## 1　先确认本地版本

[安装对应平台的软件包](../README.md)后，在源码目录外运行。也可将 `confpapers` 换成 `python -m confpapers`。首次运行直接读取内置的 97,150 条记录，无需联网。先看版本、会议与摘要覆盖，必要时再执行完整校验。

~~~sh
confpapers status
confpapers verify
~~~

通过环境变量 `CONFPAPERS_HOME` 或子命令前的 `--root` 选择独立资料目录。显式指定的空目录返回 `SNAPSHOT_MISSING` 和退出码 3。用 `confpapers --root ./research sync` 将其指向随包数据，无需复制数据。后续每次调用使用相同设置。要直接读一份未安装的、可信的解压目录，请同时提供 `--root` 与子命令后的 `--snapshot`。

## 2　先看候选，再取证据

~~~sh
confpapers search 'retrieval augmented generation' --edition acl/2023 --facets years,tracks
confpapers search '"retrieval augmented generation"' --edition acl/2023 --fields title,match
confpapers resolve 'https://aclanthology.org/2023.acl-short.133/'
confpapers get acl-2023-short.133 acl-2023-long.467 --fields title,authors,abstract,url,evidence
~~~

在全量目录的 ACL 2023 主会范围内，第一条的总数为 5，第二条为 2。前者允许跨字段，后者要求同一字段且连续。目录中缺少摘要时，读取 `abstract_missing`，从原始条目核对。沿 `evidence.abstract.locator` 核对实际出处和版本。不向用户声称已读全文。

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

`max_bytes` 衡量整页紧凑 JSON 的 UTF-8 字节，包括查询、分面和游标。SDK 在条数上限内返回能放下的最长连续结果。最后一页没有续页游标，有时比尚未结束的短页更小。不能放下任何一条时，`error.details.minimum` 给出当前起点所需的最小预算。

### 从问题找候选

~~~python
from confpapers import Catalog, Query

with Catalog.open() as db:
    q = Query("How can retrieval help question answering?", explore=True, venues=["acl"])
    page = db.search(q, fields=["title", "match"], limit=5)
    print(page.terms, page.unmatched)
    for hit in page.items:
        print(hit.title, [(m["field"], m["text"]) for m in hit.match])
~~~

主题探索接受英文问句或关键词，允许部分匹配。`terms` 是能在目录里检索的词，`unmatched` 列出未收录的词。没有相应信息时，Python 属性返回空集合，JSON 仍省略相应字段。逐条核对命中语境和原文，避免从排序推断论文结论。需要限定署名可加 `author="Bernhard Scholkopf"`，输入 `Schölkopf` 则只匹配带该重音的拼写。同名仍需核对。

严格检索命中很少且你愿意接受部分匹配时，可以调用 `q.topic_alternative()`。它为普通多词查询保留原始筛选与排序，返回一个开启主题探索的新查询。含有引号、字段、排除项或 `OR` 的查询返回 `None`。新查询须从第一页开始。

### 从完整题名找回一篇论文

~~~sh
confpapers search --title "Back to the Future: Toward a Hybrid Architecture for Ad Hoc Teamwork" --year 2023
~~~

~~~python
from confpapers import Catalog, Query

title = "Back to the Future: Toward a Hybrid Architecture for Ad Hoc Teamwork"
q = Query.for_title(title, years=[2023])
with Catalog.open() as db:
    page = db.search(q, fields=["title", "authors", "url"])
    for hit in page.items:
        print(hit.id, hit.title, hit.authors)
~~~

这篇的 ID 是 `aaai-2023-25070`。题名按连续词查找，更长的题名也可能包含这段短语。引用前核对作者、年份及来源。CLI 的 `search`、`export`、`link` 都能使用 `--title`。题名以减号开头时，传一个完整的 `--title=原题名` 参数。将输入作为参数数组的一项，避免拼到 shell 命令里。

原始题名最多 504 个 Unicode 码点。双引号作为分词边界，连续空白会合并。`A*`、`ScanNet++` 等保留技术符号。SDK 生成的标准查询可用 `q.json()` 传递给 JSON 调用方。原题名与自定义的 `q` 不能同时提供。题名太长时，可选择有辨识度的连续片段，或直接解析 DOI。

接收用户在检索框输入的名称时，可用 `db.interpret(Query("K²VAE"))` 取得目录中实际出现的题名表达式，再将返回的 `Query` 用于检索、分页和分享。粘贴整条题名可传 `pasted=True`。对已有链接或复核文件直接执行原查询。

核对本地 PDF 时，可用 `db.suggest_papers(metadata_title=title, first_page=runs)`。两项输入均可省略。首页每个排版片段提供 `text`、`bold`、字号 `size`（点）、可选的 `font`，以及从页面左上角起算的相对坐标 `x`、`y` 和相对宽度 `width`。SDK 不打开文件，无需安装 PDF 库。用 `matched_by` 区分首页印刷题名和元数据题名，再核对作者和年份。题名相符仍需确认版本。

### 只读有摘要的论文

~~~sh
confpapers search "vision language" --venue CVPR --with-abstract --limit 5
confpapers resolve arXiv:2302.02091
~~~

`Query("vision language", venues=["cvpr"], with_abstract=True)` 与第一条使用相同条件。`scope` 给出所选届次的总覆盖，`total` 才是筛选后的命中数。预印本标识仅解析到实际采用的元数据版本或其无版本编号。

## 3　交接

~~~sh
confpapers link 'retrieval' --edition acl/2023 --paper acl-2023-short.133
confpapers export 'retrieval' --edition acl/2023 --format review --select acl-2023-short.133 --output review.json
confpapers export 'retrieval' --edition acl/2023 --format bibtex --output refs.bib
~~~

每个输出都有附带校验摘要的 `.receipt.json` 回执。默认不覆盖文件。用 `--output -` 直接流式写出内容，无需可写临时目录，也不额外写回执。错误写入 stderr。中途出错可能已输出部分数据，接收方仅在退出码为 0 时采用结果。复核文件只列公开条件及选择，收件方须按相同指纹重新执行。链接的片段仍会留在历史记录中，分享前检查条件。笔记、模型请求和令牌不属于公开复核。

## 4　更换和恢复

`sync --from <目录或 ZIP> --snapshot <可信 SHA-256>` 在临时目录完成校验，再切换指针。保留已安装的文件。恢复时请选择仍获准使用且兼容的指纹。运行 `confpapers sync` 可切回随包数据。用 `Catalog.open(snapshot=旧指纹)` 读取某一已安装版本。重新执行旧包的安装命令可切回。要修复已安装文件，用已核对的原包再次安装相同指纹，损坏副本将保留在 `quarantine`。输入损坏时，先重新获得匹配文件，不编辑清单或手动改名绕过。

SDK 不发起网络请求。单独更新目录时，从通过验证的发布任务下载 `catalog-offline`，解开外层压缩包。独立核对该次受信提交中 `paperdata/pin.json` 的 `snapshot`，不要仅凭同一个下载包内的校验信息决定信任。执行 `confpapers sync --from data.zip --snapshot <可信 SHA-256>`，再用 `confpapers status` 核对版本和指纹。重新打开会话后使用新目录。供 Web 与 iOS 读取的分段目录另存为 `catalog-ranges`。

若收到 `SNAPSHOT_WITHDRAWN`，该指纹已停止使用。核对替代版本的来源，明确切换目录后重新检索。旧游标和复核文件保留其原指纹。
