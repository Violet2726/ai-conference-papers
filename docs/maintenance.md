# 目录维护与复现

## 从 Git 核对

`sdk` 的 `confpapers/data/` 包含目录、索引和定位信息，`confpapers/pin.json` 固定清单指纹。普通检索和复现现有快照不需要抓取来源。编译使用 CPython 3.12、Unicode 15.0 和 uv 0.14.0，跨机器比较完整字节时还要核对 zlib。查询运行时仅使用标准库。

~~~sh
uv sync --locked --python 3.12 --no-install-project
uv run --no-sync ruff check confpapers tools tests
uv run --no-sync ruff format --check confpapers tools tests
uv run --no-sync mypy confpapers
uv run --no-sync python -m tools.schemas --check
uv run --no-sync python -m pytest -q
python3.12 -m confpapers verify
~~~

以下命令从已验证的展示记录重建全部索引。输出目录不得已存在。核对指纹后才可切换目录。

~~~sh
PIN=$(python3.12 -c 'import json; print(json.load(open("confpapers/pin.json"))["snapshot"])')
python3.12 -m tools.rebuild confpapers/data --snapshot "$PIN" --output work/rebuilt
diff -qr confpapers/data work/rebuilt
python3.12 -m tools.assess work/rebuilt --snapshot "$PIN" --reports work/reports
~~~

`tools.assess` 分别输出逐篇扫描对照、客户端重放与主题相关性。`tests/relevance.json` 包含 26 个研究意图。后十项覆盖跨领域组合查询，先混排常规检索和主题探索前十，再补评改变词项覆盖、短语和距离策略带来的新候选。分级由 AI 根据题名和摘要做出，尚无独立人工复评。0 表示无关，1 仅相关背景，2 直接研究核心任务，3 同时满足具体要求。前十精度以 2 或 3 为正例，nDCG 用 `2^grade - 1` 作增益。`pool_recall_at_10` 只衡量前十找到的已评正例比例。候选池不能估计全库召回率，比较版本时须固定同一评集。出现未评条目时保留 ID，暂不汇总。按既定标准盲评补齐后再比较。可用 `--judgments` 提供相同结构的外部评集。比较检索性能时使用同一份数据、相同解释器和查询顺序，区分启动、首次查询、会话内检索和完整校验。

## 采集更新

1. 用 `tools.collect` 采集变化的届次，对照 [届次登记](../sources/editions.json) 检查来源、输入散列、轨道、条数、DOI 和作者顺序。用 `python -m tools.volumes --input work/input` 核对 ACL、PMLR 原始卷册和 SIGIR 日程。卷册有误时，在对应论文的 `articles` 条目中登记 PDF、订正后的摘要散列和逐处 `corrections`。原片段必须唯一，替换文字须能在同一篇出版稿的首页摘要中核实。保留上游文件与原始声明，核验材料不进入网页。
2. 按 [来源清单](../sources/abstracts.json) 准备独立的 `work/metadata`。`archive/` 是指定历史提交的 `data/` 目录，`openreview/` 存放按年固定的记录，`arxiv.zip` 为元数据快照。来源清单中 `observations.path` 指向按 ID 排序的逐条核对结果，每行含 `id`、`title`、`doi`、`provider`、`locator`、`abstract` 和 `observed_on`。单独核实的预印本须保留版本链接和与出版记录一致的 `authors`。使用首页订正时另存 `<id>.pdf`，在 [订正记录](../sources/decisions.json) 登记文件与核对文本的散列。核对公式、断行、摘要末尾和作者顺序，勿把正文、页脚或单独的材料链接并入摘要。
3. 运行 `python -m tools.audit --input work/input --metadata work/metadata`，逐届核对观察日期、来源数量及变动项。新输入无法自动改写登记。确认后才更新 `release_sha256`。确切的订正要注明公开证据，预印本变更与会议出版状态分开处理。
4. 在独立目录编译。新快照完成审阅后将 `confpapers/data/` 和 `confpapers/pin.json` 一起提交到 Git。工具的 `--release` 是本地目录版本名。

~~~sh
python -m tools.compile --input work/input --metadata work/metadata --release data-2026.12.28.2 --output work/full > work/full.json
PIN=$(python -c 'import json; print(json.load(open("work/full.json"))["snapshot"])')
python -m tools.audit --input work/input --release work/full --snapshot "$PIN" > work/audit.json
python -m tools.assess work/full --snapshot "$PIN" --reports work/reports
~~~

## 交接与恢复

在干净的签出中用 `uv sync --locked --python 3.12 --no-editable` 安装，在源码目录外用该环境的 Python 执行下列命令。`SDK` 指向 SDK 签出，`WEB` 指向网页签出。

~~~sh
python -I -m confpapers verify
python -I "$SDK/tools/accept_wheel.py"
python -I "$SDK/tools/handoff.py" --installed "$WEB/tests/production.json.gz"
~~~

网页用 `data-version.json` 固定 SDK 的完整提交号、快照和目录版本。CI 分别验证独立样本和真实全量目录。服务可单独读取原样的 `manifest.json` 和每届 `locator` 文件，须显式设置对应指纹。变更后核对每条定位信息。

收到可信的订正或撤回证据后，检查对应来源和记录，重新编译受影响的展示、检索、导出与定位数据。严重损坏或错配的旧快照可登记在 `confpapers/withdrawn.json`。离线副本不能远程修改。保留可核对的上个版本，恢复时选择完整提交，重验指纹后重新检索。不同指纹的游标和复核文件不可混用。
