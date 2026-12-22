# sling 全场景图解教程（Windows 实测版）

> 本文每个场景都先在本机 **真实跑一遍**：命令在 `D:\workplace\sling` 下的
> PowerShell 中执行，捕获终端输出（API Key 打码），再渲染成下图。
> 截图文件在 [`docs_assets/img/`](docs_assets/img/)，原始输出在 [`docs_assets/raw/`](docs_assets/raw/)。
>
> 运行环境：Windows / PowerShell 5.1 / uv 0.13.13 / Python 3.12.16 / sling v0.6.0。
> 全部截图走项目 `.env` 里的 **AMD Radeon Cloud**（`GLM-5.3-Flash`）配置，
> 与你 clone 后的默认环境一致。

---

## 0. 环境自检（30 秒）

先确认 uv、Python、9 个工具都正常：

```powershell
cd D:\workplace\sling
uv --version
uv run --locked python -c "import sys; print('python', sys.version.split()[0]); from sling.tool.box import TOOLS; print('tools registered:', len(TOOLS))"
```

![环境自检](docs_assets/img/env_check.png)

看到 `uv 0.13.13`、`python 3.12.16`、`tools registered: 9` 就绪。

---

## 1. 准备：安装与 API Key（只做一次）

### 1.1 安装

```powershell
uv sync --locked        # 创建 .venv 并安装锁定依赖
```

### 1.2 配置 Key：推荐 `sling login`（v0.6 新增）

v0.6 起凭证不再只靠 `.env`——`sling login` 把 key 存进用户目录
（`~/.sling/credentials.json`），任何工作目录下都能用：

```powershell
uv run --locked sling login       # 隐藏输入 key，可带 --provider/--base-url/--model
uv run --locked sling status      # 显示 key 从哪来
uv run --locked sling logout      # 删除存储的凭证
```

![sling status 显示 key 来源](docs_assets/img/login_status.png)

`status` 的 `active key source` 一行显示优先级中生效的那一层：

```
真实环境变量  >  sling login 存储的凭证  >  项目 .env
```

### 1.3 或者用 `.env`（老方式，仍然支持）

在项目根写 `.env`（已被 `.gitignore` 排除）：

```ini
SLING_PROVIDER=openai
SLING_BASE_URL=https://developer.amd.com.cn/radeon/api/v1
SLING_MODEL=GLM-5.3-Flash
SLING_API_KEY=rc-开头的 key
```

DeepSeek 官方接口同样支持：`SLING_PROVIDER=deepseek`、
`SLING_BASE_URL=https://api.deepseek.com`、`SLING_MODEL=deepseek-v4-flash`。

---

## 2. 入口 A：交互 REPL

```powershell
uv run --locked sling
```

启动后是大字 banner + 上下文行（模型、工作区、守卫状态、轮数上限）：

### 2.1 提问并退出

在 `Please enter your command ->` 后输入任务，输出实时流式打印；
输入 `quit` / `exit` / `bye` / `/quit` 退出（也可按两次 `Ctrl+C`）。

![REPL 启动与提问](docs_assets/img/repl_hello.png)

### 2.2 权限系统（v0.6 重做）：四层静态评估

v0.6 在"问你之前"先做一层静态评估，绝大多数日常操作不再打扰你：

| 层 | 行为 | 例子 |
| --- | --- | --- |
| Tier 1 | **直接拒绝**，不问你 | `del`、`rmdir`、`format`、`shutdown`、`reg delete` |
| Tier 2 | **强制询问**，allow 名单也绕不过 | 命令里出现绝对路径、`..`、`cd` |
| Tier 3 | **静默放行**，不问 | `dir`、`type`、`findstr`、`git status`、`echo`、`python -m pytest` |
| Tier 4 | 按工具默认：`run_bash`/`run_sandbox`/`run_subagent` 要问 | 其它命令形状 |

`dir` 这类只读命令整个回合静默完成——一个权限提示都没有：

![安全命令免问：dir 直接执行](docs_assets/img/repl_allow.png)

而不在免问名单里的命令（比如 `python 脚本.py`）会弹出三选一：

```
the agent will use the tool: run_bash: command="..."
ALLOW or Not(yes / always / no) ->
```

- `yes`：本次放行
- `always`：**本会话内**该工具不再问（v0.6 修复：跨回合生效）
- `no`：拒绝

下图里第一次调用问了，回答 `always`；第二次运行同一命令**没有再问**：

![危险命令确认 + always 免后续](docs_assets/img/repl_allow_yes.png)

### 2.3 输入 no 拒绝

输入 `no` 则工具不执行。Agent 收到拒绝后不会重试同一个调用，
而是说明情况并提出替代方案：

![输入 no 拒绝](docs_assets/img/repl_deny.png)

### 2.4 Tier 1 静态拒绝：连问都不问

`del` 这类破坏性命令在静态层就被拦下（`-> Failed denied`），
Agent 随后解释发生了什么并给出非破坏性替代方案：

![静态拒绝：del 被直接拦下](docs_assets/img/repl_deny_static.png)

### 2.5 斜杠命令（v0.6 扩充）

REPL 里输入 `/` 开头的命令由本地处理，不进模型：

| 命令 | 作用 |
| --- | --- |
| `/model [name]` | 查看或切换模型（不带名字打开列表，先向端点验证名字） |
| `/new` | 新会话（旧的立即存盘，新会话文件惰性创建） |
| `/sessions` | 列出所有会话（最新在前，`->` 标当前） |
| `/resume [n]` | 切到第 n 个会话（不带编号时列出再选） |
| `/skill [name] [args]` | 运行一个 skill（不带名字列出） |
| `/help` | 显示命令列表 |

一张图看全 `/help`、`/sessions`、`/skill`：

![REPL 斜杠命令](docs_assets/img/repl_slash.png)

### 2.6 会话存储与 /resume

会话存在 **`~/.sling/sessions/`**（v0.6 起，与 TUI 共享一个库），
每个会话一个 JSON，标题取你第一条消息。`/resume 1` 切到最新会话，
接着上次的上下文继续：

![/resume 切换会话](docs_assets/img/repl_resume.png)

> "空会话不落盘"：开了 `/new` 又没说话就退出，不会在列表里留垃圾。

### 2.7 Skill：可复用的指令模板（v0.6 新增）

Skill 是带 frontmatter 的 Markdown 文件，查找顺序
项目 `.sling/skills/` → `~/.sling/skills/` → 内置。内置三个：

| skill | 用途 |
| --- | --- |
| `review` | 按路径做严格代码评审，按严重度输出问题 |
| `summarize` | 把文件/目录总结成结构化概览 |
| `fix` | 诊断并修复一个失败，用测试验证 |

`/skill review pyproject.toml` 直接运行——模板里的 `$ARGUMENTS`
替换成你的参数，作为一轮真实任务跑（该评审就评审、该调工具就调工具）：

![/skill review 实测](docs_assets/img/repl_skill.png)

自定义一个 skill 只需放一个 `.md`：

```markdown
---
name: todo
description: 把一段话整理成 todo 列表
---
把下面的内容整理成带优先级的 todo 列表：$ARGUMENTS
```

---

## 3. 入口 B：单次任务 `--task`

无人值守，结束时打印一行 `####SLING_RUN####` 遥测 JSON（评测脚本读这行）。
**`--task` 模式走 bench 语义，工具直接执行、不询问。**

### 3.1 最小成功运行

```powershell
uv run --locked sling --task "Reply with the single word PONG and nothing else. Do not call any tools." --telemetry-out run.json
```

![单次任务与遥测](docs_assets/img/task_ping.png)

遥测读法（本图）：
- `outcome: completed` —— 成功结束；退出码 0
- `calls: 0, turns: 1` —— 没调工具，一问一答
- `prompt_total / completion_total` —— 本轮累计输入/输出 token
- `[ctx]: ... / 64000 tokens` —— 当前上下文与压缩阈值

### 3.2 真实调用多个工具

```powershell
uv run --locked sling --task "Do these steps: 1) read README.md and tell me its title line. 2) run the shell command `dir /b` in the terminal. 3) write the word DONE into sandbox/note.txt. Keep every reply to one line."
```

![多工具任务](docs_assets/img/task_tools.png)

末尾 `calls_by_tool` 逐工具计数，`calls`/`ok` 是总调用与成功数。

---

## 4. 入口 C：TUI 全屏界面

```powershell
sling-tui            # 正常启动（读 login 凭证或 .env 的 key）
sling-tui --demo     # 离线演示，不需要 key、不产生费用
```

v0.6 的 TUI 整个换新：流式回答渲染成 Markdown、工具调用卡片化、
状态栏带上下文进度条、权限卡片内嵌消息流、输入框带斜杠补全。

### 4.1 主界面：Markdown 流 + 工具卡片 + ctx 进度条

![TUI 主界面](docs_assets/img/feed.png)

读法：
- **流式回答**：打字期间是纯文本，回合结束瞬间渲染成 Markdown（代码块、粗体生效）
- **工具卡片**：`done · read_file sandbox\inline_probe.py 0ms` ——
  状态彩色（done 绿 / running 黄 / 失败红）、参数预览截 48 字符、耗时毫秒数；
  `Ctrl+E` 展开看完整参数和结果
- **状态栏**：`ctx 12% ▓░░…` 是上下文进度条——70% 转黄、85% 转红，
  阈值取自 `SLING_COMPACT_LIMIT`；旁边是输出 token、工具次数、会话标题

### 4.2 斜杠补全浮窗（v0.6 新增）

在输入框敲 `/`，上方浮出圆角候选框：内置命令 + 全部 skill 实时筛选。
↑↓ 移动、`Tab`/`Enter` 选中、`Esc` 关闭；选中后回填 `/review `，
空格后接参数再回车即运行：

![斜杠补全浮窗](docs_assets/img/slash.png)

### 4.3 内联权限卡片（v0.6 新增）

需要审批的工具不再弹模态框盖住消息流——一张 `PERMISSION REQUIRED`
卡片直接嵌进消息流，↑↓/jk 移动、`Enter` 确认、`y/a/n/1/2/3` 快捷键：

![内联权限卡片](docs_assets/img/inline.png)

选 `Always allow` 后**整个 TUI 会话**内该工具免问（存储在 App 侧，
跨回合有效）。

TUI 快捷键：

| 快捷键 | 作用 |
| --- | --- |
| `Enter` | 发送输入 |
| `Ctrl+N` | 新建会话 |
| `F2` | 显示/隐藏左侧会话列表 |
| `Ctrl+E` | 展开/收起全部工具调用详情 |
| `Ctrl+M` | 模型选择器（等价 `/model`） |
| `Ctrl+C` | 中止当前任务（已完成的文件修改保留） |
| `Ctrl+Q` | 保存并退出 |

> TUI 会话与 REPL 共存于 `~/.sling/sessions/`：REPL 里 `/resume` 能接着
> TUI 的对话继续，反过来也一样。

---

## 5. 中文提问示范

项目提示词和工具输出是英文，中文提问能一眼分清「你问的」和「框架打印的」。

### 5.1 中文单次任务

```powershell
uv run --locked sling --task "只回复两个字：连通。不要调用任何工具。"
```

![中文单次任务](docs_assets/img/zh_task_ping.png)

`连通` 原样返回，遥测 `"outcome": "completed"` 确认成功。

### 5.2 中文 REPL：读文件并总结

![中文 REPL 读文件](docs_assets/img/zh_repl_hello.png)

黄色提示符后是你输入的中文；`read_file: {...}` 是工具调用（英文参数）；
最后一段中文是模型的回答。

### 5.3 中文界面 + 确认语 + always

`--ui zh`（或 `SLING_UI=zh`）把整个界面换成中文——banner、提示符、
权限确认语全部中文。`always`（此会话总是）同样跨回合生效：

![中文界面 + always 免后续确认](docs_assets/img/zh_repl_allow.png)

第二次运行同一命令没有再出现"允许吗？"——`always` 生效了。

### 5.4 中文任务触发安全边界

根目录写文件被拒，Agent 原样引用拒绝消息后改写到 `sandbox/`：

![中文任务写限制](docs_assets/img/zh_guard_write.png)

读 `.env` 同样被拒：

![中文任务读 .env 被拒](docs_assets/img/zh_guard_secret.png)

---

## 6. AMD Radeon Cloud 接口

### 6.1 配置生效检查

```powershell
Get-Content .env
uv run --locked python -c "from sling.config import CONFIG; print(CONFIG.provider, CONFIG.base_url, CONFIG.model_main)"
```

![AMD 配置检查](docs_assets/img/amd_wiring.png)

### 6.2 真实请求

```powershell
uv run --locked sling --task "Reply with the single word PONG and nothing else. Do not call any tools."
```

![AMD 真实请求](docs_assets/img/amd_live.png)

`PONG` + `outcome: completed` 说明接口和 key 都通了。
注意 `[ctx]` 阈值 64000：AMD 走 openai 档，压缩阈值比 DeepSeek 档小。

### 6.3 多轮工具调用

![AMD 多轮工具](docs_assets/img/amd_tools.png)

> **本项目为此修过一个真实 bug**：AMD 的流式接口每个 chunk 都带 `role`，
> OpenAI SDK 会累加成 `assistantassistantassistant...`，第二轮请求就被
> 服务端以 `unknown variant` 拒绝。修复在 `agent.py`（响应归一化）和
> `config.py`（发送前兜底校验）把非法 role 修正为 `assistant`。

### 6.4 可选模型与临时切换

AMD `/models` 接口当前返回 16 个模型（DeepSeek-V4-Flash、GLM-5.3-Flash、
Qwen 系列、MiniCPM 系列等）。**临时换模型**用 `--model`，只对本次生效：

```powershell
uv run --locked sling --model DeepSeek-V4-Flash --task "Reply with the single word PONG and nothing else. Do not call any tools."
```

![--model 临时换模型](docs_assets/img/model_switch.png)

遥测里 `"model": "DeepSeek-V4-Flash"` 确认请求真的发给了新模型。
（AMD 端点会校验模型名——写一个不存在的名字会 404。）
**永久换模型**则改 `.env` 的 `SLING_MODEL`，或 `sling login --model ...`。

---

## 7. 安全边界（实测）

### 7.1 敏感文件读不到

![读 .env 被拒](docs_assets/img/guard_secret.png)

### 7.2 只能写 `sandbox/`

根目录写文件被挡下，落到 `sandbox/` 才成功：

![写限制](docs_assets/img/guard_write.png)

> 文件状态类拒绝（`need_read` / `stale` / `exists`）会把**当前文件内容**一起返回，
> Agent 不必再猜文件里是什么；权限类拒绝只给原因，不带内容。

### 7.3 改文件前必须先读过

没读过就直接 `edit_file`，返回 `need_read` 拒绝：

![未读编辑被拒](docs_assets/img/guard_stale.png)

### 7.4 子 shell 里看不到密钥

`run_bash` 子进程环境过滤 `*KEY*`/`*TOKEN*`/`*SECRET*`/`*PASSWORD*`/`*AUTH*`，
三个 key 变量打印出来都是 `None`，`PATH` 正常：

![密钥过滤](docs_assets/img/guard_bash_env.png)

### 7.5 Windows 限制：run_sandbox 不可用

`run_sandbox` 依赖 `os.getuid()`，Windows 调用返回失败但进程不崩。
需要真容器隔离请用 WSL2。另外 `run_bash` 在本机走 `cmd.exe`，
用 `dir` 不用 `ls`（Windows 下系统提示词已自动注入这条对照）：

![run_sandbox 限制](docs_assets/img/guard_sandbox.png)

### 7.6 评测档：权限层整个旁路

```powershell
$env:SLING_PROFILE='bench'
uv run --locked sling --task "..."
```

![bench 档](docs_assets/img/bench_profile.png)

`profile = bench, guard = False/False, turns = 300`：读写限制解除、
四层权限评估旁路（unattended 模式）、轮数上限 300、提示词换成
"不许提问、自己决定"的评测版。**平时别开，只跑 benchmark 用。**

---

## 8. 上下文压缩

把阈值调小，丢一个长读文件任务进去：

```powershell
$env:SLING_COMPACT_LIMIT='3600'
uv run --locked sling --task "Read these files ONE AT A TIME with read_file, ... (见附录 capture.py)"
```

![上下文压缩](docs_assets/img/compaction.png)

读法：
- `[ctx]: 5747 / 3600 tokens` —— 已超阈值
- `[compact content]: compacting the content....` → `compact done -- 46.1s`
  —— 每轮开头超限就压缩：把旧历史交给子模型压成**六段结构化摘要**
  （原始目标 / 已完成步骤 / 关键约束 / 当前文件状态 / 剩余 TODO / 关键数据），
  被删原文留档到 `sling_history.jsonl`
- 本例压缩 2 次，13 次读文件全部成功，任务正常收尾 `DONE`

DeepSeek 档默认阈值 30 万 token；**AMD / OpenAI 档是 6.4 万**。
想更早压缩就调小 `SLING_COMPACT_LIMIT`。TUI 状态栏的 ctx 条到 70%/85%
会变色预警。

---

## 9. 错误场景与自动重试

### 9.1 没有 API Key

![无 key 报错](docs_assets/img/err_nokey.png)

> v0.6 起 `sling login` 可以在零配置状态下运行（凭证模块不 import config），
> 先 login 再进 REPL 就不会见到这个错。

### 9.2 Key 无效（401）

![401 报错](docs_assets/img/err_401.png)

### 9.3 网络不通（自动重试）

连接类错误自动指数退避：最多 5 次请求，日志打出 4 行 `[retry]`
（2s → 4s → 8s → 16s），第 5 次仍失败才报错：

![自动重试](docs_assets/img/err_retry.png)

> 退出码速查：`completed=0`、`error=1`、`exhausted=3`（轮数耗尽）、
> `timeout=4`（超时）、`interrupted=130`（Ctrl+C）。

---

## 10. 排错速查表

| 症状 | 原因 | 处理 |
| --- | --- | --- |
| `RuntimeError: [api error]: set ...` | 没读到 key | `sling login`，或检查 `.env` / `$env:SLING_API_KEY` |
| `401 / Invalid bearer token` | key 无效或与接口不匹配 | 换 key；AMD/DeepSeek 的 key 不能混用 |
| `404 model not found` | 模型名端点不认 | 用 `/models` 列表里的名字；`--model` 会先验证 |
| 连续 `[retry] ... n/5` | 网络或接口地址错 | 检查 `SLING_BASE_URL` |
| `PermissionError: ... .env` | 安全边界生效（正常） | 让 Agent 别读敏感文件 |
| `PermissionError: ... restricted in sandbox` | 写到了 `sandbox/` 外 | 指令里明确写 `sandbox/xxx.py` |
| `-> Failed denied`（没问你） | Tier 1 deny 名单命中（正常） | 换非破坏性命令 |
| `need_read` / `stale` 拒绝 | 没读过文件或文件被改过 | 先 `read_file` 再 `edit_file` |
| `module 'os' has no attribute 'getuid'` | `run_sandbox` 在 Windows 不可用 | 改用 `run_bash` 或 WSL2 |
| 命令总是 90 秒超时 | 交互式/前台长命令 | 加 `-y` 等非交互参数，或后台运行 |
| 中文乱码 | 终端编码 | `chcp 65001` 或 `$env:PYTHONUTF8='1'` |

---

## 附录：这些截图是怎么来的

```powershell
cd D:\workplace\sling

# 1) 重跑全部场景，真实输出存进 docs_assets/raw/*.json
#    （走项目 .env 的 AMD 配置；场景清单在 capture.py 的 SCENES）
.venv\Scripts\python.exe docs_assets\capture.py

# 2) 渲染成 Windows Terminal 风格截图，输出到 docs_assets/img/*.png
#    （渲染用自带 Pillow 的系统 Python）
"D:\DSH\home\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" docs_assets\render.py

# 3) TUI 截图：headless 驱动真实 TUI 导出 SVG，再转 PNG
uv run --script docs_assets\tui_shot.py --shot feed
uv run --script docs_assets\tui_shot.py --shot slash
uv run --script docs_assets\tui_shot.py --shot inline
& "D:\DSH\home\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" docs_assets\svg_to_png.py feed slash inline
```

- `capture.py` 用 `wait_for` 等待提示符出现再输入，所以 REPL 的 `yes`/`always`/`no`
  不会错位；键入的文字按时间线回放合并进输出
- `render.py` 按语义着色：错误红、提示黄、工具调用青、遥测绿；
  超过 54 行的输出截头留尾并标注省略行数
- `tui_shot.py` 用 textual 的 `run_test` 驱动真实 TUI（真 API），在权限卡片
  出现/补全浮窗打开的精确时机截图
- 所有出现的 API Key 在渲染前统一替换为 `***REDACTED***`
