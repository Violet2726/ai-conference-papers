# AI Conference Papers · 论文翻译服务

[在线检索](https://ai-conference-papers-web.vercel.app/) · [SDK 和目录](https://github.com/Violet2726/ai-conference-papers/tree/sdk) · [网页源码](https://github.com/Violet2726/ai-conference-papers/tree/frontend)

[English](README.en.md) · [接口](docs/frontend-integration.md) · [部署](docs/operations.md) · [数据与安全](docs/security.md) · [验收](docs/verification.md)

在自己的机器上把英文论文题名、摘要或指定 PDF 页面译成简体中文。可以从一页预览开始，核对原文后再决定是否处理全文。检索、引用和公开复核文件独立于这项服务。

服务以 [AGPL-3.0](LICENSE) 开源。无需注册、订阅或购买额度。允许部署者接入已有的本机模型，默认没有模型提供方。使用第三方服务时，数据处理和费用由所选提供方决定。**自动检查只覆盖部分结构和用词风险，不能证明语义准确。** 重要结论请对照原文。

## 网页云端翻译

在线站点用户使用邮箱登录后可直接选择“翻译 → 云端翻译”，无需在本机运行下文的服务。云端使用同一套任务管理、模型网关、预检、隔离排版和质量检查。`scisvc.cloud` 每个进程只接受一个受控操作，不开放 HTTP 监听。执行协议见[单次任务与接续](docs/cloud.md)。部署、凭据和保留期见[云端运行与发布](https://github.com/Violet2726/ai-conference-papers/blob/frontend/docs/cloud.md)。

## 先试一次，无需模型

首次使用时只需克隆 `services` 分支。

~~~sh
git clone --depth 1 --branch services https://github.com/Violet2726/ai-conference-papers.git papers-service
cd papers-service
~~~

推荐在 Linux 或 WSL 用 Python 3.12 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。从本分支根目录运行。首次安装依赖需要软件包来源，可以使用已有的本地缓存。

~~~bash
uv sync --locked --no-dev --python 3.12
.venv/bin/python -m scripts.http_acceptance
.venv/bin/python -m scripts.recovery_acceptance
~~~

第一条测试在临时回环端口启动真实 API 和固定应答，完成提交、回执找回、历史、下载和删除。第二条测试主动断开客户端，并在收到模型请求后终止自己的测试进程，验证重启恢复。两条命令都使用临时身份和公开测试材料，结束后清理。固定应答仅用于验证流程。

## 接入自己的本机模型

1. 准备支持 OpenAI Chat Completions 的本机模型。确认它已在回环地址监听，记下它实际暴露的模型名。
2. 将 `.env.example` 复制到未跟踪的 `.env`。把 `PROVIDERS=[]` 改成下例，并按本机实际情况替换地址和模型名。保持 `PDF_ENABLED=false` 即可只运行文本翻译。
3. 运行下列命令。保存创建时只显示一次的客户端令牌。每个客户端使用独立令牌。

~~~dotenv
PROVIDERS=[{"id":"local","label":"本机模型","base_url":"http://127.0.0.1:8080/v1","models":["research"],"requires_key":false}]
~~~

~~~bash
.venv/bin/scisvc doctor
.venv/bin/scisvc create-client --label researcher
.venv/bin/scisvc serve
~~~

默认地址为 `http://127.0.0.1:8000`。调用方先读 `/v1/capabilities`，再用客户端令牌读取 `/v1/session`。只有显式提交翻译任务才会请求模型。服务接受部署者登记的模型 ID 和请求预算。每次任务记录已知用量，未收到用量时保留未知状态。如何在命令行请求第一条译文见[调用示例](docs/frontend-integration.md)。

便携检索站点默认使用 `http://127.0.0.1:8765`。在该站点的服务设置中填 `http://127.0.0.1:8000` 与客户端令牌。若还要连接[在线检索站](https://ai-conference-papers-web.vercel.app/)，请先确认信任该来源，再把 `.env` 中的 `CORS_ORIGINS` 设为 `http://127.0.0.1:8765,https://ai-conference-papers-web.vercel.app` 并重启。按浏览器提示允许访问本机服务。网站不提供公共翻译账户。

## 按需使用托管模型

已有 API 使用权时，按[部署说明](docs/operations.md#optional-hosted-provider)登记允许的模型与 HTTPS 地址。核对每次发送的文本和预算。仅在[明确提交翻译](docs/frontend-integration.md#using-an-explicit-hosted-provider)时传入临时密钥。不要把密钥写入配置、历史记录或公开复核文件。外部提供方可能计费。无需下载本机翻译模型。

## 选装 PDF

原生 Linux 路径使用 Bubblewrap 为每次预检和渲染建立单独的工作目录、进程与网络命名空间。需要可用的非特权用户命名空间、受信的 `bwrap`、BabelDOC 的本机资源和足够的磁盘空间。按[部署说明](docs/operations.md)准备资源后运行下列命令。

~~~bash
uv sync --locked --no-dev --extra pdf --python 3.12
.venv/bin/scisvc doctor --render
~~~

`--render` 会本地生成一页测试纸、预检并运行排版引擎，没有模型请求。启用后可上传有权处理的文本型 PDF。可选择任意合法连续页段或全文。可请求单语、双语或两者。无资源或隔离不可用时 PDF 功能关闭，文本接口仍可用。纯扫描、加密、表单及带附件的文件不支持。

按论文 ID 取件还需要只读的固定目录、清单指纹和出版站白名单，默认关闭。调用方不能传入任意取件地址。访问受限或指纹不一致时，先核对目录指纹，或使用获准的本地文件。

## 阅读译稿

任务成功后，先查看 PDF 页码对照表和质量提醒。双语版左侧是原文，右侧是译文。密集数值表、勾选表和带逐词着色或彩框标记的样本可能保留原文，方便核对数值与标注。印刷目录中能确认编号和页码的条目按行翻译，保留原页码。遇到公式、表格、图内文字和跨页句时，可按原文页逐项核对。译文中的引文和编号按实际文字与链接目标重新定位。跨行引用可有多个点击区域，未能确定对应位置的链接会留待核对。

多行单元格在表线、文字列和标签位置都能确定时按单元格组织。当表注和模板列出的字段一致，或独立底色框中有多行带标签的填空字段时，保留模板和原始实验示例，继续翻译表注及周围正文。对有独立行标签、下划线及删除线的对照例句，保留例句原文，让线条仍指向被标注的字词。请按“处理记录”中的页码查看。引用随正文移至相邻页时，只有能确认其原文出处和唯一新位置，才恢复跨页链接。跨栏的完整句子可以一起翻译。矩阵两侧的正文可以按同一句话处理，矩阵保持在原位。排版时，各段只接收属于自己的公式字形。脚注若在网址旁留下未完成的谓语，服务尝试局部修订并重新验证。省略号和未能自动匹配的段落需对照原文判断。

术语提示里的次数表示建议译法的字面匹配。长术语覆盖的短语按完整概念核对，同一段中独立出现的短语仍单独核对。小标题与正文一致使用另一种译法时，服务用该文档的实际译文作参照。人工判断时仍要检查上下文和限定条件。遇到倍数和上限时，区分新值相对原值的比例和增加量。

公式和代码按原文字形处理。自动检查会逐份核对译文区域的数学分隔符、变量上方的附加符号和代码行。当同一组操作数或同一串下标中的分隔符发生变化时，报告会列出页码。原始 PDF 保持不变。若字体带有下标列表，且所有可见逗号都有明确的数学或索引排版依据和字符映射，程序会在独立排版副本中保护该分隔符。两种输出均须恢复原始映射，随后逐份检查。程序也会核对固定宽度代码中的标识符和参数顺序。核对不到完整代码行时需要人工确认。

有些插图由矢量轮廓和不可见的检索文字组成。这类图保留原样，图注参与翻译。报告中的“插图内的文字按原文保留”表示检索文字已在各份输出的译文侧匹配。图外正文仍独立检查。

- `checked` 表示自动检查未发现需要提示的项目。翻译的含义、论证与结论仍需读者判断。
- `review` 表示可下载并有待核对之处。例如部分文字可能未译、数字与原文不一致或链接可能失效。页码从 1 开始，无法定位的提醒适用于整份文档。
- `retained_only` 表示所选范围无需翻译，例如只有参考文献。保留的图形、代码和公式不计为已翻译正文。

若发现局部漏译、数值偏差或译文未显示，服务按原文词数估计覆盖范围，在每份输出中核对可见中文字。每份都能确认过半正文且文件结构完整时，仍提供译稿并标出疑点。缺页、文件损坏、排版标记泄漏或大部分正文无法确认时，任务会失败。片段计数不能当作准确率。

## 保管和恢复

每个私有数据目录仅由一个服务进程管理。上传和成果默认保留 24 小时，操作回执留有额外的恢复窗口。断连后先按原操作键查回执。服务重启不会自动重发未确认的模型请求。取消和删除不能撤回提供方已经收到的内容或工作。

[机器可读 OpenAPI](docs/openapi.json) · [部署及清理](docs/operations.md) · [隐私边界](docs/security.md) · [第三方许可](docs/third-party-notices.md)
