# AI Conference Papers

面向 AI 研究人员的顶会论文工作台。搜索和筛选在浏览器内运行，论文通过同源静态文件按届加载。当前库规模、会议和年份由论文目录提供。

## 本地运行

从仓库根目录运行。首次预览时如缺少 `web/assets/manifest.json`，先生成数据。

```sh
python web/tools/update_data.py
python -m http.server 8765 --bind 127.0.0.1 --directory web
```

访问 [本地预览](http://127.0.0.1:8765/)。已有可用的构建产物时可直接启动服务。使用支持 Worker、原生对话框和 gzip 解压的现代浏览器。

## 使用

- **论文检索**。搜索标题、作者、摘要与研究方向。首次输入关键词后，选一届论文加载即可继续原搜索。查询和论文使用 Unicode NFKC 规范化及不区分大小写的字母、数字词边界。连字符和破折号分开词，重音字符保留，中文连续字符作为词。普通词默认全部匹配，并做简单英文词尾归一。引号内词项须在同一字段中相邻且顺序一致，标点作为分隔符，不做词尾归一。普通词末尾的 `*` 匹配前缀，短语内部不支持前缀语法。筛选中的「匹配任一词」对普通词和短语整体切换 OR。结果支持四种排序、每页 20 或 50 篇、当前条件标签和查询链接。
- **会议浏览**。矩阵显示全库每届收录量。选中一格会加载该届并应用会议、年份筛选。筛选侧栏的数量来自当前已加载的检索范围。
- **阅读与比较**。标题打开摘要、完整作者、原文链接、引用与相关论文。`#paper=<id>` 可直接定位论文。阅读清单在当前浏览器保存。可比较 2–5 篇，展开相同项或导出完整对照 CSV。
- **导出**。清单与检索结果支持 BibTeX、RIS、Markdown、CSV、JSON。检索结果按当前排序完整导出，准备期间可关闭导出窗口取消。BibTeX 引用键由论文 ID 的 UTF-8 字节编码为小写十六进制并加 `p` 前缀。BibTeX 为标题与作者中的未转义 `%`、`#` 及普通文本中的 `&`、`_` 添加 LaTeX 转义，识别 `$…$`、`\\(…\\)` 和 `\\[…\\]` 数学定界符。论文原始字段不变。
- **本机设置**。可选浅色、深色或跟随系统，也可调整摘要字号、清除最近搜索、忘记先前加载范围或关闭自动恢复。数据加载可暂停、继续和重试。暂停会等正在处理的一届完成。
- **快捷键**。按 `/` 或 `Ctrl/⌘ + K` 搜索，`J/K` 移动到论文，`Enter` 打开，`S` 收藏或移除，详情中 `←/→` 阅读上一篇或下一篇，`?` 查看帮助。

普通链接沿用 `q`、`venue`、`year`、`track`、`topic`、`presentation`、`author`、`sort`、`any`、`page`、`per` 查询参数。工具栏「复制检索链接」额外携带 `scope`，用于在其他浏览器恢复明确的已加载范围。此类链接会请求指定的届次。

## 数据与部署

`web/tools/update_data.py` 从 `web/data-version.json` 指定的不可变提交读取 manifest 与 JSONL，校验 manifest 和原始文件的 SHA-256 及篇数。在临时目录完整生成后，先写入 `web/assets/data/<会议目录>/<年份>.<gzip SHA-256>.json.gz`，再原子替换 `web/assets/manifest.json`，最后清理已不被新目录引用的分片。浏览器根据目录中的内容哈希读取文件，也可读取服务器已解压的 JSON 响应。这些文件是构建产物。

每条浏览器记录为固定顺序的数组。

```text
id, venue, year, title, authors, abstract, track, topic, presentation, url, pdf_url, doi, openreview_id
```

论文稳定 ID 中的会议目录与年份只有同时与 manifest 匹配时才用于定位下载。数据源定义见[论文 schema](../schema/paper.schema.json)和[数据说明](../docs/schema.md)。

Vercel 使用 `frontend` 分支、`web` 根目录与 Other 预设。`vercel.json` 声明构建命令 `python3 tools/update_data.py` 和静态输出目录 `.`。同步工作流比较上游完整 manifest 的 SHA-256，并在变化时更新提交与摘要。GitHub 的定时工作流必须存在于默认分支，且需要有权限更新 `frontend`。本地工作流文件本身不能证明线上定时已生效。

## 维护

- [产品设计与研究](docs/product-design.md)
- [设计系统与代码约定](docs/design-system.md)
- [浏览器回归、截图与实测结果](docs/validation.md)

前端仍是原生 HTML、CSS、JavaScript。本地 KaTeX 提供公式渲染与纯文本回退。
