# 构建、验收与恢复

## 发行内容与维护工具

源码树和 wheel 自带相同的 97,150 条书目及 83,028 条可检索摘要。首次查询从 `confpapers/data/` 读取，无需初始化。ACL 2023 的 1,075 条主会论文也可单独编译为安装与恢复测试用的小目录。

wheel 同时包含只读 SDK、CLI、机器可读契约、目录指纹与撤回登记。维护工具位于源码树的 `tools/`。网页和可选服务可从同一份清单中选择所需文件，运行时相互独立。私有采集文件、模型、个人资料与站点构建物不进入此分支。

## 在干净签出中验证

用 CPython 3.12 和 uv 0.14.0 构建。编译固定使用 Unicode 15.0 表。不同压缩库的输出可能不同，要求复现发行字节时核对工具链、zlib、契约和输入散列。

~~~sh
uv sync --locked --no-install-project --python 3.12
uv run --no-sync python -m tools.schemas --check
uv run --no-sync ruff check confpapers tools tests
uv run --no-sync ruff format --check confpapers tools tests
uv run --no-sync mypy confpapers
uv run --no-sync python -m pytest -q
SOURCE_DATE_EPOCH=1798243200 uv run --no-sync python -m build --wheel --no-isolation
~~~

`python -m tools.oracle` 仅在刻意改变语义时重写合成向量。CI 重算判据并比较固定文件。新机器直接安装含全量数据的 wheel，执行 `confpapers verify`。源码和 wheel 的默认目录均为 `confpapers/data/`。更新前在独立目录构建、审阅并验证全部文件，在同一次提交替换目录与 `confpapers/pin.json`。构建 wheel 时从干净的检出目录开始，避免旧数据混入。开发工具和原始输入不是 SDK 的安装依赖。

## 复现一个已有发行包

下面的 INPUT 为校验通过的完整解压包目录，PIN 为受信的 manifest.json SHA-256。输出目录不得已存在。此次复现只使用过滤后的发行记录，不需要联网或重新抓取。

~~~sh
python3.12 -m tools.rebuild "$INPUT" --snapshot "$PIN" --output work/rebuilt
python3.12 -m tools.package work/rebuilt work/offline.zip
python3.12 -m tools.assess work/rebuilt --snapshot "$PIN" --reports work/reports
~~~

最后一个命令针对内置目录，执行 60 个确定性任务、14 个直接扫描对照，并准备 120 个待评意图。包含 80 个开发意图和 40 个留出意图。两名独立评审应另行合并比较基线的候选、盲评并裁决。没有评分前不从这份表格推断相关性优势。评估程序只在本机处理资料。

## 查询性能复测

使用同一目录、解释器和查询集，区分首次执行、已打开会话中的重复查询及独立 CLI 进程。每个会话分别限制解码后的词位数组和按论文编号存储的分数数组，预算为 16 MiB 与 12 MiB，另有数据分块缓存。这些数值不代表整个进程的常驻内存上限。长短语从最稀少的词开始，按偏移逐步求交。跨字段或不同作者的相邻词位不能组成短语。

## 审阅新输入

维护环境使用开发依赖。原始输入、作者页和核验材料留在私有目录。`tools.collect` 用于新的采集批次。重建已发布数据只需上一节的公开目录。

1. 依据 `sources/editions.json` 核对每届输入字节、日期、轨道和状态。用 `python -m tools.volumes --input work/input` 下载 `sources/volumes.json` 登记的出版材料，下载字节变化时先审阅。不要用另一次采集的同名目录替换原件。
2. 在 `work/metadata` 放入 `sources/abstracts.json` 固定的文件。OpenReview 使用年度 JSONL。ACM 使用按会议和年份归档的原始 JSONL。Crossref 按 DOI 小写排序装入 `crossref.jsonl`，每行含 `doi`、`title` 数组、`authors` 姓名对数组、`license` 原登记。arXiv 直接使用登记的 Cornell 元数据 ZIP。
3. 核实 `policies.json`、`decisions.json` 和 `unresolved-dois.json`。逐条比较新增、移除、题名、轨道、作者顺序、出版状态与来源。署名或撤回决定必须有公开依据和日期。对照 DOI 解析器和原卷书目重新核查失效链接。
4. 运行 `python -m tools.audit --input work/input --metadata work/metadata > work/proposed.json`。按届核对变化和来源计数。审核后将获准结果的 `release_sha256` 登记到 `sources/editions.json`。编译器逐届比较公开记录的全部字段，未登记或变化时中止。散列保护字节一致性，条款和内容需要单独审阅。

~~~sh
python -m tools.compile --example --release contract-1-example --output work/example > work/example.json
python -m tools.compile --input work/input --edition acl/2023 --release data-2026.12.26-acl23 --output work/acl > work/acl.json
python -m tools.compile --input work/input --metadata work/metadata --release data-2026.12.26 --output work/full > work/full.json
PIN=$(python -c "import json; print(json.load(open('work/full.json'))['snapshot'])")
python -m tools.audit --input work/input --release work/full --snapshot "$PIN" > work/audit.json
python -m tools.package work/full work/confpapers-data-2026.12.26.zip
~~~

## 独立安装与交付

使用未安装源码包的虚拟环境，在签出目录外用 `python -m pip install --no-index --no-deps <wheel>` 安装。把下列环境变量换成绝对路径。`SDK` 指向源码，`RUN` 指向上一节生成的 work 目录。

~~~sh
python -I -m confpapers verify
python -I "$SDK/tools/accept_wheel.py"
python -I "$SDK/tools/handoff.py" "$RUN"
python -I "$SDK/tools/accept_wheel.py" "$RUN" --output "$RUN/wheel.json"
python -I "$SDK/tools/handoff.py" --installed "$RUN/production.json.gz"
~~~

首个检查独立扫描详情中的 C++ 命中，与 SDK 分页的全部 ID 对照。全套重放覆盖安装、切换、CLI、批量查找、游标和公开复核。将最后一份文件交给网页分支的 `tests/production.json.gz`，同时更新清单指纹和 ZIP 的 SHA-256。三个产品在运行时不依赖对方的检出目录。用新标签和通过 CI 的提交发布，下载公开附件复核摘要与独立安装。

## 下架与恢复

1. 收到可信订正、权利通知或错误反馈时，先按指纹停止分发相关发行，登记来源、时间、涉及字段和所有下游资产。公告受影响版本和修复依据。不得就地覆盖已发布的不可变字节。
2. 把已撤回指纹登记在 `confpapers/withdrawn.json` 并随修复版 SDK 和其他消费者分发。离线副本无法远程抹除。更正或删除受限字段后新建快照，重复数据、查询、浏览器与服务边界验收。
3. 若新版本构建或安装失败，保留上一个仍允许使用的指纹。重新安装已验证包可恢复活动指针，受损数据隔离在 quarantine。不得恢复已被撤回的版本。切回时同时检查静态站、服务来源配置和告知信息。

本机测试不能证明发布者身份、远端 CI、独立复现环境、真人可用性或合法授权范围。每个发行应同时记录代码提交、构建软件、SBOM、包散列、可信签发者、限制和恢复路径。
