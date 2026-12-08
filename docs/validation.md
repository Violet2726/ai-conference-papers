# 验收记录

## 数据快照

`data-version.json` 固定到 `main@a54803bba32eff0c5230cb953b3340271b71ea9a`，原始 manifest SHA-256 为 `907c30c2c61aa3df3a669b078ce9e3e7c10ab637587926e617172dab97ab4d8f`。根目录 `tools/update_data.py` 已完成一次真实构建：42 个分片、97,155 条记录；manifest 与每个分片的哈希及篇数均通过。构建产物只在本地和部署产物中，不进入 Git。

## 本机验收

| 层级 | 命令 | 结果 |
| --- | --- | --- |
| Python 单元和同步逻辑 | `python -m pytest -q` | 13 passed |
| JavaScript 单元和契约 | `node --test tests/*.test.mjs` | 50 个测试文件全部通过 |
| 固定语料交互 | `python -m tests.check_fixture --browser chromium` | 全部 fixture 通过 |
| 固定语料跨浏览器 | `python -m tests.check_fixture --browser webkit` | 全部 fixture 通过 |
| 真实数据产品验收 | `python -m tests.check_frontend --browser chrome --full` | 97,155 条数据校验、工作台、检索、阅读、导出、恢复和性能预算通过；重复 ID、citekey、格式异常 ID 均为 0，406 个来源全部分类 |

Windows 本机 Playwright Firefox 无法启动（`spawn UNKNOWN`）。本轮根目录 CI 的 Firefox fixture 结果待推送后核验；此前旧目录版本的 GitHub Firefox/WebKit 矩阵通过。没有实体 iPhone/iPad、macOS Safari、VoiceOver/NVDA 或真实输入法设备，浏览器模拟不能替代这些设备验收。

## 本机性能基线

Chrome 159.0.8154.6，42 个分片、97,155 篇：首届结果可读 963ms，全量加载 7.35s；检索增强生成、multi-agent debate、短语查询、OR 查询中位数分别为 90.5ms、99.8ms、61.4ms、119ms；公式阅读器 46.4ms；500 篇清单首帧 123ms、完整呈现 668ms、移除一篇 81ms。42 个压缩分片合计 54,802,525 字节；Long Task 总计 601ms，单条最大 91ms。

交互 CLS 门禁统计搜索与阅读器操作，样本为 0。程序化替换 0/1/200/500 条清单的合成压力场景布局偏移为 0.092，单独记录且不冒充用户交互 CLS。此为本机单次自动化基线，没有真实用户 p75、异机前后对照或速度提升结论。缓存查询预算为 1,000ms；报告中的 300ms 目标仍未达成。

## 未完成项

- Vercel CLI 当前无本机凭据。现有 Vercel 项目的 Root Directory 仍需在控制台从 `web` 改为仓库根目录；生产分支保持 `frontend`。保存后需要实际部署并检查线上产品。
- 根目录历史重建后的 GitHub CI 尚未运行；推送后需检查 Chromium 全数据、Firefox/WebKit fixture 和最终结论。
