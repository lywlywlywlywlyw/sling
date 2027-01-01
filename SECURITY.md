# Security policy / 安全反馈

## Reporting privately / 私下报告

Please report issues affecting the current `main` branch through [GitHub private vulnerability reporting](https://github.com/lywlywlywlywlyw/sling/security/advisories/new) when available. If the form is unavailable, open an issue titled **Private security contact requested** with no technical details, and wait for a maintainer to arrange a private channel before sharing anything. Do not attach a proof of concept, logs, session files or credentials to a public issue.

Include: the affected commit, OS and Python version, minimal steps using fictional data, expected vs actual behavior, and any workaround. If a credential was accidentally disclosed, revoke it with its provider first.

Examples of in-scope reports: tools escaping the approval gates (#37's family), secrets leaking into session files or context, path-traversal via file tools, prompt injection through AGENTS.md or skills, unsafe sandbox escape in `run_sandbox`.

如需中文，请直接用中文提交私密报告：说明提交版本、系统和 Python 版本、使用虚构数据的最小复现步骤、预期与实际行为、可行的缓解办法。若凭据已泄露，请先在服务方撤销。请不要在公开 issue 附漏洞细节、复现代码、日志、会话文件或密钥。
