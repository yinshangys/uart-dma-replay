# Reporting a security issue · 安全问题反馈

If a report could expose private data or lead to unsafe behavior on a connected device, keep the details out of public issues, pull requests and screenshots.

1. Use **Security → Report a vulnerability** when the repository offers [private reporting](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately).
2. If the button is unavailable, open an issue titled "Private contact requested" with no technical details. Wait for a maintainer to arrange a private channel.
3. In private, include the version or commit, host OS and toolchain, affected operation, impact and the smallest safe reproducer. Use synthetic bytes whenever possible. Do not include credentials or a memory dump of the application.

A maintainer can reproduce a report offline first, prepare a regression test and coordinate disclosure with the reporter. Ordinary receive errors with synthetic test data can use the bug report form.

## 反馈前请检查

可能泄露数据或影响设备运行的问题，请优先使用仓库 **Security → Report a vulnerability**。若没有该入口，只在公开议题中请求私下联系，待约定渠道后再发复现细节。说明版本、操作系统、工具链、触发步骤和影响。普通收发问题可使用缺陷模板。

- 优先提供合成数据。串口日志、JSON、HTML 和截图都可能保留原始字节、用户名、路径、设备序号及产品信息。删除文件名中的敏感信息还不够，请同时检查内容。
- 先读脚本和输入来源。回放网页包含可执行 JavaScript，自定义 C 适配器会在本机编译并执行。复核陌生记录时先用可信版本的工具读取已脱敏的数据。
- 复现接收问题通常无需连接硬件。明确执行采集的脚本可能暂停目标、覆盖 SRAM、复位设备或向指定串口发数据。请只在可中断的专用测试台使用。
