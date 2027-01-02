# 目录维护与复现

## 从 Git 核对

[论文目录](../paperdata/release/) 包含目录、索引和定位信息，`paperdata/pin.json` 固定清单指纹。普通检索和复现现有快照不需要抓取来源。在仓库根目录执行以下命令。编译使用 CPython 3.12、Unicode 15.0 和 uv 0.14.0，跨机器比较完整字节时还要核对 zlib。从源码构建需要 rustup。仓库在 `rust-toolchain.toml` 固定编译器，用 `core/Cargo.lock` 固定共享库依赖。日常使用可直接安装[预编译包](../README.md)。

~~~sh
uv sync --locked --python 3.12 --no-install-project
uv run --no-sync maturin develop --release --locked
cargo test --locked --manifest-path core/Cargo.toml
python3 core/notices.py --check
uv run --no-sync ruff check confpapers paperdata tools tests core/notices.py
uv run --no-sync ruff format --check confpapers paperdata tools tests core/notices.py
uv run --no-sync mypy confpapers paperdata --exclude 'paperdata/pipeline/'
uv run --no-sync python -m tools.schemas --check
uv run --no-sync python -m pytest -q
uv run --no-sync python -m confpapers verify
~~~

`tools.schemas --check` 对照源码、`contracts/catalog` 及当前快照的内嵌定义，包括查询向量。修改命令契约后运行 `python -m tools.schemas`，随新快照一起重建并验收，保留已发布快照的原始字节。

激活 `.venv` 后，从已核验的展示记录重建全部索引。重建输出目录必须是新目录。比较页码、来源和查询时保留完整的 SHA-256 指纹。

~~~sh
PIN=$(python -c 'import json; print(json.load(open("paperdata/pin.json"))["snapshot"])')
python -m paperdata.pipeline.rebuild paperdata/release --snapshot "$PIN" --output work/rebuilt
diff -qr paperdata/release work/rebuilt
python -m tools.assess work/rebuilt --snapshot "$PIN" --reports work/reports
~~~

仅修正 ACM 出版题名排印时，可从旧快照和逐篇出版登记重建。先在 `paperdata/sources/decisions.json` 保存原题名、校订值、独立证据和日期。核验该届记录的完整差异，再更新该届的 `release_sha256`。用上面的重建命令增加 `--release data-YYYY.MM.DD` 和逐篇的 `--title-deposit work/doi.json`。每个文件是订正记录中 Crossref 单篇接口的原始 JSON。DOI、出版年、署名次序、题名匹配键、原记录和校订值必须同时一致。已订正记录或身份变更走完整的来源复核流程。检查新旧记录、证据、索引和实际检索结果，再从候选快照做一次不带订正参数的逐字节重建。

当会议卷册和独立会程同时证实预印本署名有别于正式论文时，先核对原文、完整题名、出版 DOI、全部作者及其顺序。在订正登记中绑定原记录规范 JSON 的 SHA-256、两个不同来源文件的 SHA-256、确切页码、日期及预印本版本。对只有一处署名变化、摘要仅来自该预印本的记录，可在旧快照重建命令中增加 `--byline-review PAPER_ID VOLUME_PDF PROGRAM_HTML --release data-YYYY.MM.DD`。命令验证人工复核的文件和原记录，重新走书目入库校验。摘要标为归属不明，保留原标识与链接。来源文件任何变化都须重新核验。其他身份变动走完整采集流程。

`tools.assess` 分别输出逐篇扫描对照、客户端重放、印刷名称和主题相关性。印刷名称检查区分 TeX 回退和 Unicode 上下标。后者从题名独立采样，用普通数字键入，核对命中身份、原文和完整高亮坐标。`tests/relevance.json` 包含 26 个研究意图。后十项覆盖跨领域组合查询，先混排常规检索和主题探索前十，再补评改变词项覆盖、短语和距离策略带来的新候选。分级由 AI 根据题名和摘要做出，尚无独立人工复评。0 表示无关，1 仅相关背景，2 直接研究核心任务，3 同时满足具体要求。前十精度以 2 或 3 为正例，nDCG 用 `2^grade - 1` 作增益。`pool_recall_at_10` 只衡量前十找到的已评正例比例。候选池不能估计全库召回率，比较版本时须固定同一评集。出现未评条目时保留 ID，暂不汇总。按既定标准盲评补齐后再比较。可用 `--judgments` 提供相同结构的外部评集。比较检索性能时使用同一份数据、相同解释器和查询顺序，区分启动、首次查询、会话内检索和完整校验。

## 核心与平台交付

共享库的版本、调用协议 ABI 和数据契约独立于目录 SHA-256。Python 用 PyO3 的 CPython 稳定 ABI。iOS 直接链接静态库，网页 Worker 加载同一 crate 的独立 wasm32 产物。两个宿主通过 [C 接口](../core/confpapers.h) 各自持有会话，按需读取文件。每次调用前完整填入命令和负载，下一次写入前读完结果。WebAssembly 扩容后须重新取得内存视图。

书库同步不打开论文目录。Web 与 Swift 将同一次请求和响应交给 [`sync_page`](../core/src/sync.rs)。核心检查版本、回执、游标及删除标志，按记录返回当前变更。记录正文原样传递，客户端继续核对字段和身份。仅在存在未提交的并发修改时才调用 [`reconcile`](../core/src/sync/reconcile.rs) 比较本地基准、本地编辑和服务器内容。归并结果明确区分需要重新提交的修改与需要用户复核的冲突。身份、网络、数据库和恢复事务仍由各端负责。

请求发出前，按账号、记录和已确认修订号持久化本机尝试提交的 mutation ID。核心的 `sync_fields` 同时记录相对基准改动过的收藏、已读、打开时间、检索置顶和删除标志。标签按成员分别记录 SHA-256 摘要，摘要只用于比对。重试同一修改只记一次，不保存旧稿正文。这组信息仅留在设备，收到更高修订时在应用回执的同一事务中清除。若回执命中较早的本机修改，保留最新待提交内容并更新基准。若另有未确认的旧请求且回执未命中，宿主向核心传入 `unconfirmed`。此时即使笔记已撤回到基准正文，只要本地笔记版本递增且远端正文不同，仍需保留两份供复核。若撤回的是旧请求可能改过的标志或标签，按本地编辑处理，未改动的标签沿用远端结果。旧版设备只记了 ID，升级时无法推断这些字段。

复核冲突时，宿主在同一个写事务中核对已展示的冲突、读取当前记录、更新记录和待提交队列、移除冲突。选择保留当前版本时只移除已核对的冲突。采用本机版本或合并笔记时调用 `resolve_conflict`，明确传入 `local`、`remote`、`current`，用 JSON null 表示删除。笔记只替换仍与冲突时相同的正文，保留后续字段修改。整条恢复或删除需要当前记录仍与当时完全一致。检查失败时保留冲突和当前记录供再次对照。

`open` 接受固定指纹及原始清单。会话仅返回清单和已校验目录所引用的分块描述。宿主收到 `need` 后，对每个原样压缩块执行 `feed` 并重放原调用。核心校验文件名、大小、SHA-256、解压边界与位置索引。选届只改变候选范围，全量词频及稀有度保持不变。书库过滤由宿主传入有序号的窗口条件，检索词和笔记无需发送到服务端。

本地 SDK 读取各自独立的原始压缩块。静态站点按 `version.packs` 指定的传输版本发布。`directory` 会从已验证的目录推导同一角色各分块的路径、字节偏移和包长度，`need`、`blocks` 和 `plan` 沿用这些位置。版本 1 的每个包按目录顺序连续拼接，最多 128 个原始块、最多 1 MiB。根目录文件单独保留。单次查阅可用 HTTP Range，批量下载可连续读取。按偏移切分后仍对每个分块校验，不改变快照指纹或重新压缩论文。

`records` 按请求顺序返回至多 200 条紧凑书目或带摘要及来源的论文记录，保留重复项。`hits` 在同一张已校验的页面上按查询生成记录与证据，按传入序号逐条返回。宿主只传 `query`、`role`、`ordinals` 和显示选项。位置是原文 Unicode 码点的左闭右开区间。命中证据不能接受宿主回传的文本。解压记录缓存按 8 MiB 预算优先释放同页未读记录，再按最近访问顺序淘汰。宿主负责选择紧凑书目或带摘要的完整记录、管理持久化缓存和处理中断。内存不足时释放会话即可，已校验的磁盘对象与个人资料独立于会话。

`landmarks` 不需打开目录。宿主只在用户请求时将单页文字送入本地会话。命令传入 1 起算的 `page` 和以 PDF 点为单位的页面高度 `page_height`，双语并排文件指定 `side` 为 `left` 或 `right`。负载为最多 2048 个文本片段的 JSON 数组，每项包含 `text`（最多 512 个 Unicode 标量）、`bold`、字号 `size`、同页字体标识 `font`（可省略）及相对整页裁剪框左上角的 `x`、`y`、`width`。结果提供条目类别、标题、层级、页码、整页坐标和建议视口位置。章节优先采用出版方目录。图表、算法及公式使用原版编号定位，不重排正文。宿主负责权限、提取、取消和渲染。

公式条目的可选 `window` 给出相对整页的 `x`、`y`、`width`、`height`，覆盖编号及左右相邻的算式。宿主按需渲染这一矩形，超出页面的部分填白。`equation_crop` 接收像素宽 `width`（32–2048）、高 `height`（24–1024）及按行连续排列的白底 RGBX 字节。返回 `crop` 为可预览的整像素矩形或 `null`。预览保留原版图像，定位仍使用编号坐标。

`find_text` 在同一核心中逐页查找。命令的 `text` 是查找词，`limit` 限制返回条数，负载为单页原始 UTF-8（至多 1 MiB）。每次匹配给出原文 UTF-16 左闭右开范围 `start_utf16`、`end_utf16`。可选的 `omit_utf16` 是预览中省略的原文区间。传入 `previews: true` 时，按完整字素聚合匹配，每处另含 `snippet.{before,hit,after}`。预览把断行接起来，命中以外仅在同页能找到无连字符的完整小写单词且没有相反拼写时合并这类断词。选中、复制和摘录始终使用连续的原始范围，不能按片段长度倒推位置。逐个判断换行处的连字符，保留行内连字符、数学负号及上下标的区别。PDFKit 直接使用原文位置。Web 用 PDF.js 的 `hasEOL` 补入换行，定位到可选文本层前扣除补入的字符。两端分别负责翻页、取消和界面显示。文档文字和查找词都留在本机。

~~~sh
rustup target add wasm32-unknown-unknown
core/build-wasm.sh
uv run --no-sync maturin build --release --locked --out dist
~~~

Web Worker、命令行与 iPhone 都从 `core/` 选择实现，项目只保留一份 [Rust 依赖声明](../core/NOTICES.txt)。升级依赖后运行 `python core/notices.py`，审阅许可和变动。构建按[文件依赖](../tools/impact.py)选择工作流。共享核心变化时，CI 同时检查各目标和跨端契约。仅更新已发布目录时，CI 复核数据、客户端与定位记录，并输出 `catalog-offline` 和 `catalog-ranges`。原生应用可直接检查更新，Agent 可独立安装数据包。客户端包和网站不会随 CI 自动上线。

集成分支末条提交带 `[model-check]` 时，PDF 作业对[固定来源的公开论文](../tests/translation-papers.json)运行真实模型。默认用 Qwen3 处理论文全文，`[page-range]` 选择另一篇论文的第 4–7 页，`[statistics]` 选择统计学论文。模型可独立切换为 `[qwen35]` 或 `[gemma4]`。参数只作用于验收作业。产物包含原作者署名、文件摘要、页码映射、模型回答与质量提醒，需结合原文检查。用[模拟器联调步骤](../ios/README.md)检查阅读和覆盖安装。

用 `[model-check] [holdout]` 验证[跨版式样本组](../translation/docs/verification.md#evaluating-unfamiliar-layouts)。同一模型依次处理各篇，逐篇核对来源、页码映射、报告和两种译稿。组内产物按样本分目录。只需验证一篇时，使用 `[model-check] [holdout lasso]` 或手动验收的 `-f paper=lasso`，样本名见[固定清单](../translation/tests/fixtures/holdout.json)。单篇产物直接放在附件根目录。这组论文均不能用作阅读器联调输入。比较模型时固定引擎版本，核对请求分类、用量、耗时、双语版两侧与各自原件的差异。参与过调优的样本转作回归用例。

工作流中的临时 Wasm 和浏览器用例保留 2 天，离线与分块目录、模型译稿、数学测量和模拟器证据保留 7 天，SDK wheel 保留 14 天，验收通过的未签名 IPA 保留 30 天。归档下载后先对照运行记录核验摘要，再提取需要的文件，及时移除重复压缩包与旧的展开副本。目录由已提交的来源、清单与构建工具复现，过期的联读样本须重新生成。

### PDF 摘录与回到原页

[摘录契约](../core/src/reading/excerpts.rs)直接使用书库中的纯文本笔记。宿主先核验文件并限定到当前账号和论文，传入原件完整 SHA-256、文件类型、译稿任务和实际覆盖的原文页码。核心不访问文件和网络。

- `pdf_passage` 写入来源行、定位码和引文。定位码绑定原件、原文页码、选文与所在一侧，机译还绑定任务。原件和双语左侧共用原文，双语右侧可对应同任务单语版。定位码只供导航，不能据此授权、下载或验证文件。
- `pdf_note_preview` 为阅读、文本分享与 Markdown 导出生成副本，隐藏完整摘录来源行的定位码，保留机译标识、版本、页码及引文中的原换行。它不判断文件是否可用。编辑、复核冲突、同步、备份和回到原页始终使用原始笔记。验收时在预览和编辑间来回切换，追加批注后核对入库文本与返回位置。
- `pdf_excerpts` 只返回传入文件中可以导航的摘录及文件下标。核对修改选文、CRLF、同篇不同原件、节选页段、局部重译和版本切换。旧版 iOS 的纯页码摘录缺少指纹，允许读者选择文件。无定位码的普通笔记原样保留。
- 两端把选区中心换算为单侧纸面内的归一化位置，左上角为原点。通过 `find_text` 取同页文本匹配，宿主排除另一侧，`pdf_excerpt_hit` 只选位置相符的唯一候选。截断或歧义时保留原页，不标出推测的选区。双语跨侧选文只定位到页面。

## 手动验收

默认分支仍为 `sdk`，发起验收时必须明确选择 `dev/monorepo`。下列命令在已有权限的 GitHub CLI 执行。只验证一种模型与论文组合时用 `model`，只做原生联读、覆盖升级和下载验证时用 `reader`。已有有效译稿时直接复用。样本过期或需更换引擎版本时，分别生成节选与全文译稿。

~~~sh
gh workflow run ci.yml --ref dev/monorepo -f suite=model -f paper=range -f model=gemma4
gh workflow run ci.yml --ref dev/monorepo -f suite=model -f paper=statistics -f model=gemma4
~~~

核对两次运行的 `pdf / pdf` 作业与 `public-model-evaluation` 产物。将两个运行网址末尾的数字 ID 按节选、统计论文全文的顺序赋给 `RANGE_RUN` 和 `STATISTICS_RUN`。运行序号和作业 ID 均不能代替运行 ID。全量验收用 `full`，同时检查所有客户端、数据、各平台 wheel、云端和翻译，并独立执行所选的整篇或指定页段推理。下列两条按需选一条执行。

~~~sh
gh workflow run ci.yml --ref dev/monorepo -f suite=reader -f reader_runs="$RANGE_RUN $STATISTICS_RUN"
gh workflow run ci.yml --ref dev/monorepo -f suite=full -f reader_runs="$RANGE_RUN $STATISTICS_RUN" -f paper=article -f model=qwen3
~~~

推送时，全量验收必须在末条提交中同时写入 `[full-check] [reader-check 节选ID 全文ID] [model-check]`，可再指定模型与论文。仅联读可单用 `[reader-check 节选ID 全文ID]`。普通改动按差异选取作业。缺少样本、重复或冲突的选择会中止验收。

推送前先 `git fetch origin dev/monorepo`，在集成分支执行 `python3 tools/impact.py --push`。这会用工作区中的脚本读取已提交的末条消息与相对 `origin/dev/monorepo` 的完整差异，列出将运行的作业、推理和联读选择。预检不访问 GitHub，译稿是否有效由远端 `scope` 和联读作业确认。自动核验不评定语义，必须另外复核译稿及与原文的对应关系。

共享命令 `math_spans` 接收原文 `text`，不需打开目录。返回顺序互不重叠的左闭右开范围 `start_utf16`、`end_utf16`，含定界符，与 TextKit 及 DOM 的 UTF-16 单位一致。检索仍用原文 Unicode 标量偏移，先换算再映射到显示位置。`latex` 只供排版，`display` 区分行内与行间。导入时的双重转义及明确的数字百分号仅作显示修正。复制、摘录、指纹和来源核对始终读取原文。输入超过 100,000 个 UTF-16 单位、超过扫描预算或语法不支持时保留原文。Web 主线程复用 Worker 已校验的编译模块，另建无目录的实例，不传送工作内存。

阅读器通过同一个扫描器的 `reading_spans` 区分数学表达式 `formulas` 和可换行的样式组 `prose`。每组的 `pieces` 只含原文子范围与样式，不合成字符。只有能完整解释的排版命令才可以折叠。数学运算、混合结构或超出解析预算的内容仍交给公式渲染器或保留原文。完整组复制整段源码，局部选区只取所选文字。源码标记命中或已有源码选区无法还原时保留原样。宿主负责字体、换行和选区交互。

`ios/Scripts/test-web.sh` 还会用 [共同的目录扫描器](../tools/math/catalog.ts) 将含候选定界符的题名和摘要逐行送给 Swift，包括没有被识别为公式的字段。两端逐段核对公式与样式组的范围、样式、原始字节、排版输入和行间标记，Swift 另测选取全文、局部词组或单个公式附件的摘录，以及字号变化前选中公式内部一部分后能否保留该选区。缺少结尾计数、数量不符或结尾有多余数据都会失败。故障日志只记录已核对的字段和公式数量。这里模拟哪些公式能嵌入行内，实际字形、截边和系统交互需另查 macOS 排版测量和 iPhone 模拟器。

修改 [原生版面](../ios/App/FormulaLayout.swift)、[数学依赖](../ios/Scripts/math_package.py)、[扫描器](../core/src/math.rs)、`tools/math/` 或选择 `suite=math` 可重测目录。macOS 临时编译 SwiftMath 和 iosMath，分进程比较原始引擎、应用实际解析与尺寸保护、Web 严格 KaTeX 解析。统计保留全部带定界符的样本 `total`，包括在阅读器中按普通文字排版的部分。另列实际阅读器的公式数 `readerFormulas` 和样式组数 `styledGroups`，后者也包括未使用数学定界符的文字命令。按正文、行间模式和公式内容去重，解析与墨迹数量按出现次数计，耗时按唯一表达式计。

应用使用三倍像素密度，分别检查行内的 17 点、33 点字号（可用宽度 340 点）和可横向滚动的 29 点公式详情（上限 2,048 点）。按单张图片检查位图预算，`literal` 表示以原文显示。白底四周另留 4 点探测区，越界的明显墨迹（任一色道低于 160）、空白、宽度超限、崩溃、缺参分式等保护失效均会阻止阅读器通过。`clippedIndices` 记录前 20 个越界项在本版目录去重公式表中的零基序号。原始引擎使用二倍像素密度和自身推荐尺寸，单列对照。仅保留统计及自编示例。该探测无法证明符号语义或段落排版准确，需另查样图、真实 iPhone 模拟器中的基线与换行、选择、复制及读屏行为。

`coverage.json` 的 `inline` 按实际题名和摘要分组，分别在两档正文字号下交替运行逐次绘制与段内复用。单次排版只共享相同 UTF-8 公式和显示方式的位图，保留独立附件与原文位置。每字段最多处理前 48 项，共用 300 万像素预算。逐一比对原有可绘项的像素、尺寸、偏移及基线，另计新增可绘项。累计像素含裁剪前的留白，微秒数为 macOS 排版及绘制耗时，不代表进程峰值内存或手机端延迟。

## 采集更新

1. 用 `paperdata.pipeline.collect` 采集变化的届次，对照 [届次登记](../paperdata/sources/editions.json) 检查来源、输入散列、轨道、条数、DOI 和作者顺序。用 `python -m paperdata.pipeline.volumes --input work/input` 核对 ACL、PMLR 原始卷册和 SIGIR 日程。卷册有误时，在对应论文的 `articles` 条目中登记 PDF、订正后的摘要散列和逐处 `corrections`。原片段必须唯一，替换文字须能在同一篇出版稿的首页摘要中核实。保留上游文件与原始声明，核验材料不进入网页。
2. 按 [来源清单](../paperdata/sources/abstracts.json) 准备独立的 `work/metadata`。`archive/` 是指定历史提交的 `data/` 目录，`openreview/` 存放按年固定的记录，`arxiv.zip` 为元数据快照。来源清单中 `observations.path` 指向按 ID 排序的逐条核对结果，每行含 `id`、`title`、`doi`、`provider`、`locator`、`abstract` 和 `observed_on`。单独核实的预印本须保留版本链接和与出版记录一致的 `authors`。使用首页订正时另存 `<id>.pdf`，在 [订正记录](../paperdata/sources/decisions.json) 登记文件与核对文本的散列。核对公式、断行、摘要末尾和作者顺序，勿把正文、页脚或单独的材料链接并入摘要。
3. 运行 `python -m paperdata.pipeline.audit --input work/input --metadata work/metadata`，逐届核对观察日期、来源数量及变动项。新输入无法自动改写登记。确认后才更新 `release_sha256`。确切的订正要注明公开证据，预印本变更与会议出版状态分开处理。

   逐届查看 `preprint_byline_review`，作者位置从 1 起算。`link` 标出附加版本中仅有首字母和姓氏等弱证据的位置。对没有其他摘要的论文，自动匹配遇到规范化后仍有差异的署名时会暂缓采用文本（`withhold`）。逐项核对出版登记、预印本版本及首页，在 `abstracts.json` 的 `arxiv.byline_reviews` 按论文 ID 登记版本地址、出版依据、日期、说明和报告中的 `association_sha256`。复跑应显示 `reviewed`。双方题名、DOI、署名及顺序、预印本版本和原始摘要均参与摘要来源核验。不要批量复制指纹作为审核。
4. 在独立目录编译。新快照完成审阅后将 `paperdata/release/` 和 `paperdata/pin.json` 一起提交到 Git。工具的 `--release` 是本地目录版本名。

设置 `RELEASE` 为本次唯一的目录版本名，例如 `data-YYYY.MM.DD.N`，再运行以下命令。

~~~sh
python -m paperdata.pipeline.compile --input work/input --metadata work/metadata --release "$RELEASE" --output work/full > work/full.json
PIN=$(python -c 'import json; print(json.load(open("work/full.json"))["snapshot"])')
python -m paperdata.pipeline.audit --input work/input --release work/full --snapshot "$PIN" > work/audit.json
python -m tools.assess work/full --snapshot "$PIN" --reports work/reports
~~~

## 交接与恢复

从同一份已审定的来源登记生成浏览器、iOS 和安装包共用的检索对照。下面的命令从仓库根目录执行，先在构建环境生成对照，再用独立 Python 解释器从 wheel 读取数据。新环境不使用源码路径。目录中只放当前目标的一份 wheel。

~~~sh
uv run --no-sync python -m tools.handoff
uv venv work/wheel --python 3.12
uv pip install --no-index --no-deps --python work/wheel/bin/python dist/*.whl
ROOT="$PWD"
(
  cd work
  wheel/bin/python -I -m confpapers verify
  wheel/bin/python -I "$ROOT/tools/accept_wheel.py" "$ROOT/.checks" --output replay.json
)
~~~

`npm run catalog` 从相同原始分块生成可按字节范围访问的静态目录。检查发布目标对 Range、缓存和压缩类型的响应。客户端验证新快照后再切换。[iPhone 的启动清单](../ios/App/CatalogSeed.json)以已上线的内容为准。隔离联调以该清单启动，安装候选版本并断网重开，检查新回执优先于所附清单。新目录发布与应用交付各自验收，详见 [iOS 维护说明](../ios/README.md)。云端执行引擎仅读取固定指纹的清单和各届定位文件。对应[镜像构建](../cloud/README.md#部署)独立核对引擎和目录，在新镜像可用前保留原部署的镜像。

收到可信的订正或撤回证据后，检查对应来源和记录，重新编译受影响的展示、检索、导出与定位数据。严重损坏或错配的旧快照可登记在 `core/withdrawn.json`。离线副本不能远程修改。保留可核对的上个版本，恢复时选择完整提交，重验指纹后重新检索。不同指纹的游标和复核文件不可混用。
