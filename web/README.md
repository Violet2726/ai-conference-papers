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

- **论文检索**。搜索标题、作者、摘要与研究方向。首次输入关键词后，选一届论文加载即可继续原搜索。多个词默认同时匹配，引号用于短语，`agent*` 用于前缀。筛选中的「匹配任一词」切换 OR。结果支持四种排序、每页 20 或 50 篇、当前条件标签和查询链接。
- **会议浏览**。矩阵显示全库每届收录量。选中一格会加载该届并应用会议、年份筛选。筛选侧栏的数量来自当前已加载的检索范围。
- **阅读与比较**。标题打开摘要、完整作者、原文链接、引用与相关论文。`#paper=<id>` 可直接定位论文。阅读清单在当前浏览器保存。可比较 2–5 篇，展开相同项或导出完整对照 CSV。
- **导出**。清单与检索结果支持 BibTeX、RIS、Markdown、CSV、JSON。检索结果按当前排序完整导出，准备期间可关闭导出窗口取消。引用与数据导出使用原始字段。
- **本机设置**。可选浅色、深色或跟随系统，也可调整摘要字号、清除最近搜索、忘记先前加载范围或关闭自动恢复。数据加载可暂停、继续和重试。暂停会等正在处理的一届完成。
- **快捷键**。按 `/` 或 `Ctrl/⌘ + K` 搜索，`J/K` 移动到论文，`Enter` 打开，`S` 收藏或移除，详情中 `←/→` 阅读上一篇或下一篇，`?` 查看帮助。

普通链接沿用 `q`、`venue`、`year`、`track`、`topic`、`presentation`、`author`、`sort`、`any`、`page`、`per` 查询参数。工具栏「复制检索链接」额外携带 `scope`，用于在其他浏览器恢复明确的已加载范围。此类链接会请求指定的届次。

## 数据与部署

`web/tools/update_data.py` 读取 `main` 的 manifest 与 JSONL，核对原始文件 SHA-256 和篇数后生成 `web/assets/manifest.json` 与 `web/assets/data/<会议目录>/<年份>.json.gz`。这些文件是构建产物。浏览器根据目录中的 gzip 内容哈希添加 `?v=<hash>`，并可读取服务器已解压的 JSON 响应。

每条浏览器记录为固定顺序的数组。

```text
id, venue, year, title, authors, abstract, track, topic, presentation, url, pdf_url, doi, openreview_id
```

论文稳定 ID 中的会议目录与年份只有同时与 manifest 匹配时才用于定位下载。数据源定义见[论文 schema](../schema/paper.schema.json)和[数据说明](../docs/schema.md)。

Vercel 使用 `frontend` 分支、`web` 根目录与 Other 预设。`vercel.json` 声明构建命令 `python3 tools/update_data.py` 和静态输出目录 `.`。同步工作流 `.github/workflows/sync-from-main.yml` 按中国标准时间每日 02:00 核对 `main` 的目录，用 `web/data-version.json` 触发更新。

## 维护

- [产品设计与研究](docs/product-design.md)
- [设计系统与代码约定](docs/design-system.md)
- [浏览器回归、截图与实测结果](docs/validation.md)

前端仍是原生 HTML、CSS、JavaScript。本地 KaTeX 提供公式渲染与纯文本回退。
