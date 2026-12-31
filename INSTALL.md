# 在 Windows 11 与 iPhone 上使用

选择 **AltStore Classic + AltServer**。一台经常开机的 Windows 电脑可以同时处理初装和续签，手机不需要保管配对文件或另设 VPN。只配置这一套工具。[Sideloadly](https://sideloadly.io/) 也提供后台刷新，但 Windows 的 iTunes、iCloud 依赖与当前 AltServer 指南不同。[SideStore](https://docs.sidestore.io/) 适合经常离开电脑的场景，需要另行管理配对和本机网络。

## 首次安装

1. 按 [AltStore 的 Windows 官方步骤](https://faq.altstore.io/altstore-classic/how-to-install-altstore-windows) 安装 Microsoft Store 最新 iTunes 与官方 AltServer。当前 Windows 指南不再要求 iCloud。按指南启动 AltServer，只允许可信专用网络访问。
2. USB 连接已解锁的 iPhone，确认信任。在 iTunes 登录并开启这台设备的 Wi-Fi 同步。在托盘 AltServer 中选择 **Install AltStore** 和目标手机。Apple 账号、双重认证和设备密码只在本人设备上操作。不要将它们发往聊天、仓库、构建日志或远程签名站点。
3. 按系统提示，在「设置 → 通用 → VPN 与设备管理」信任自己的开发者身份。在「设置 → 隐私与安全性 → 开发者模式」开启，重启后确认。[Apple 对开发者模式的说明](https://developer.apple.com/documentation/xcode/enabling-developer-mode-on-a-device)。开启会降低部分系统安全保护，只安装自己信任的构建。
4. 登录 GitHub，打开 [Papers iOS 的成功推送](https://github.com/Violet2726/ai-conference-papers/actions/workflows/ios.yml?query=branch%3Aios+event%3Apush+is%3Asuccess)。选择对应运行的 `Papers-iPhone-数字`。ZIP 中有 `manifest.json` 和未签名的 `.ipa`。模拟器附件仅供检查界面。
5. 最少转移步骤是在 iPhone 的 Safari 下载上述 ZIP，进入「文件」解压。保持 AltServer 运行，用同一可信网络或 USB 连接。在 AltStore Classic 的 **My Apps → ＋** 选取解压出的 IPA，按提示以同一 Apple 账号签名安装。首次打开 Papers 后在「账号与设置」核对版本、构建号、实际标识和目录版本。

## Windows 下载与核对

下载 [Get-Papers.ps1](https://github.com/Violet2726/ai-conference-papers/blob/ios/Scripts/Get-Papers.ps1)，检查脚本来源后，在脚本所在目录使用 Windows PowerShell。若已有 [GitHub CLI](https://cli.github.com/) 并已本机登录，直接执行第一种。也可以从浏览器下载完整 ZIP，再使用第二种。

```powershell
.\Get-Papers.ps1 -Reveal
.\Get-Papers.ps1 -Archive "$HOME\Downloads\Papers-iPhone-123.zip" -Reveal
```

第二种命令需将文件名改成实际构建。脚本将验证结果写入「下载 → AI Conference Papers」，并输出文件位置、构建号、Git 提交、SHA-256 与 AltServer 进程状态。保留完整 IPA 与清单，使用自己的可信文件传输方式将 IPA 交给 iPhone 的「文件」。下载记录只反映电脑上已保存的版本。手选的压缩包必须来自可信的 Actions 运行，附带校验值不能独立证明发布者身份。

## 续签、更新和恢复

- [免费个人签名](https://developer.apple.com/support/compare-memberships/) 通常 **7 天**到期。[AltStore](https://faq.altstore.io/altstore-classic/your-altstore) 对免费账号有 3 个活跃侧载应用的限制，AltStore 本身占一个。不要假设后台刷新总能运行。允许 AltStore 使用本地网络和后台刷新，电脑保持唤醒，AltServer 保持运行。每隔两三天打开 **My Apps → Refresh All**，检查 AltStore 和 Papers 两行的剩余天数都回到约 7 天。
- 续签延长现有安装的有效期。更新另需导入新 IPA。构建前的固定 Bundle ID 是 `io.github.violet2726.papers`，个人签名工具可能重写它。始终使用同一签名工具、账号、团队和有效标识，直接覆盖，避免卸载。遇到额外图标或标识变更时先停止，保留原应用和资料。
- 更新前同步并检查未提交修改、冲突数，再从「账号与设置 → 备份与恢复」导出书库和 PDF。JSON 中有可读的私人笔记，妥善保管。重新安装时可恢复缺少的记录。PDF 与 Papers-PDF.json 一起导出到空文件夹，再使用「从文件夹恢复 PDF」。文件会核对 SHA-256 与页数，原有账号、密钥和云端任务不会随备份复制。
- 刷新失败先检查 iTunes 是否识别手机、AltServer 是否运行、两端是否在同一非隔离网络。可退回 USB 直连。[连接排查指南](https://faq.altstore.io/altstore-classic/troubleshooting-guide)。若 AltStore 已过期，先从电脑用原账号将 AltStore 覆盖安装，再刷新 Papers。若 Papers 本身仍打不开，保留原安装，用原账号重新导入上一次验证成功的 IPA。签名或容器标识发生变化时无法保证本机数据继承。

## 真机验收

在设备上打开 `acl-2023-short.133`，收藏、写一条只有自己知道的笔记，打开原文、跳页、分栏、查找并摘录。断网退出应用后重开，核对检索、笔记、PDF 和页码。恢复网络后用相同产品账号检查网页端，再从网页编辑一次并在手机同步。覆盖安装新构建并刷新签名，复查版本、书库、离线 PDF、开发者身份和剩余有效期。成功的 CI 和模拟器测试都不能代替这些实机结果。
