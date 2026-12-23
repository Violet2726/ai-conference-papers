# 构建、验收与恢复

## 发行内容与维护工具

源码树和 Python wheel 均自带完整固定目录，包含 11 个会议的 42 个届次、97,150 条书目和 96,706 条摘要，其中 76,376 条标记为 educational，仅供学习使用。首次查询直接读取 `confpapers/data/`，无需初始化或联网。ACL 2023 的 1,075 条主会论文是验收时可单独装入的小库。执行 `confpapers sync` 可将活动指针切回内置全量目录。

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
SOURCE_DATE_EPOCH=1797897600 uv run --no-sync python -m build --wheel --no-isolation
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

## 刷新目录

采集和编译需要开发依赖。pypdf 只用于构建时复核出版物首页、会议手册和获准发布的摘要。SDK 安装和检索全程只依赖标准库。修改数据时请审查来源和缺失原因，保留单一的内置目录。

把经审阅的获取材料放在独立私有目录。初始导入以固定的采集批次为准。需要新批次时才用 `python -m tools.collect --output work/input --venue acl --year 2023` 拉取来源。采集会联网并使用 .cache，下发前审核来源条款、获取方式与署名。未登记域名或拒绝访问时停止该来源。上游列表不是稳定输入，改动不得自动更新审批散列。

- `sources/editions.json` 明确届次、轨道数、状态、主源日期和输入散列。无空届次、无缺页、身份不重用。比较加入、消失、作者顺序、DOI、出版状态与轨道。缺少理由不能批准删除或重指。变更过多或覆盖下降需人工处理。
- `sources/volumes.json` 固定 ACL 和 PMLR 正式元数据以及缺失摘要的首页证据。运行 `python -m tools.volumes --input work/input` 显式获取，逐份核对 SHA-256。如果已更新，审阅差异，保留原版本，再更新登记。会议日程和出版卷通过明确 URL 对齐，题名冲突拒绝自动合入。
- `sources/policies.json` 控制许可。个别例外写入 `sources/decisions.json`，按 ID 记录 status、notice、effective_on、relations 或 withhold_abstract。优先限制。通过合成标记证明受限文本没有进入索引、日志和导出。
- 采集、权利过滤、生成、复验、发布分开。每次候选使用新目录和新发行名。发布标签、外部托管与证明签发需要另行授权。本仓库的工作流仅作验证。

~~~sh
python3.12 -m tools.compile --example --release contract-1-example --output work/example
python3.12 -m tools.compile --input work/input --edition acl/2023 --release data-2026.12.23-acl23 --output work/acl
python3.12 -m tools.compile --input work/input --release data-2026.12.23 --output work/full
python3.12 -m tools.audit --input work/input --release work/full --snapshot "$PIN" > work/audit.json
python3.12 -m tools.package work/full work/full-v1.zip
~~~

编译结果的单行 JSON 即 pin。把三份结果分别保存到与目录同级的 example.json、acl.json 和 full.json 后，`python -m tools.handoff work` 生成相邻的 `*-expected.json`。固定包外联调使用子目录 `integration/v1/`，同一工作区的 `packages/full-v1.zip` 与 wheel。由无源码环境的已安装 Python 以 `python -I /path/to/tools/accept_wheel.py /path/to/integration/v1 --output report.json` 运行。报告说明计时口径和完整命令成功率。

## 下架与恢复

1. 收到可信订正、权利通知或错误反馈时，先按指纹停止分发相关发行，登记来源、时间、涉及字段和所有下游资产。公告受影响版本和修复依据。不得就地覆盖已发布的不可变字节。
2. 把已撤回指纹登记在 `confpapers/withdrawn.json` 并随修复版 SDK 和其他消费者分发。离线副本无法远程抹除。更正或删除受限字段后新建快照，重复数据、查询、浏览器与服务边界验收。
3. 若新版本构建或安装失败，保留上一个仍允许使用的指纹。重新安装已验证包可恢复活动指针，受损数据隔离在 quarantine。不得恢复已被撤回的版本。切回时同时检查静态站、服务来源配置和告知信息。

本机测试不能证明发布者身份、远端 CI、独立复现环境、真人可用性或合法授权范围。每个发行应同时记录代码提交、构建软件、SBOM、包散列、可信签发者、限制和恢复路径。
