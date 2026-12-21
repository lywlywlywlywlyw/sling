# sling 全场景图解教程（Windows 实测版）

> 本文每个场景都先在本机 **真实跑一遍**：命令在 `D:\workplace\sling` 下的
> PowerShell 中执行，捕获终端输出（API Key 打码），再渲染成下图。
> 截图文件在 [`docs_assets/img/`](docs_assets/img/)，原始输出在 [`docs_assets/raw/`](docs_assets/raw/)。
>
> 运行环境：Windows / PowerShell 5.1 / uv 0.13.13 / Python 3.12.16。
> 除第 6 章外的截图走 DeepSeek 端点（保证可复现）；
> 第 6 章直接用项目 `.env` 里的 **AMD Radeon Cloud**（`GLM-5.3-Flash`）配置。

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

> 如果连 `--help` 都报 `RuntimeError: [api error] ...`，说明没读到 key，见 [第 9 章](#9-错误场景与自动重试)。

---

## 1. 准备：安装与 API Key（只做一次）

```powershell
uv sync --locked        # 创建 .venv 并安装锁定依赖，最后显示 Installed 20 packages
notepad .env            # 写入 key
```

本项目支持两种接口，二选一（`.env` 示例）：

**方式 A：AMD Radeon Cloud（当前配置，已实测可用）**

```ini
SLING_PROVIDER=openai
SLING_BASE_URL=https://developer.amd.com.cn/radeon/api/v1
SLING_MODEL=GLM-5.3-Flash
SLING_API_KEY=rc-开头的 key
```

**方式 B：DeepSeek 官方**

```ini
SLING_PROVIDER=deepseek
SLING_BASE_URL=https://api.deepseek.com
SLING_MODEL=deepseek-v4-flash
SLING_API_KEY=sk-开头的 key
```

`.env` 已被 `.gitignore` 排除，不会被提交。

---

## 2. 入口 A：交互 REPL

启动后进入问答循环，`run_bash` 等危险工具**每次调用都会征求你的同意**。

```powershell
uv run --locked sling
```

### 2.1 提问并退出

在 `Please enter your command ->` 后输入任务，输出实时打印；
输入 `quit` / `exit` / `bye` 退出（也可按两次 `Ctrl+C`）。

![REPL 启动与提问](docs_assets/img/repl_hello.png)

### 2.2 工具确认：输入 yes 放行

当 Agent 要执行 `run_bash` 时，会停下等你确认，**输入 `yes` 才真正执行**：

![工具确认放行](docs_assets/img/repl_allow.png)

图中可以看到完整链路：`the agent will use the tool: run_bash: {"command": ...}` →
你输入 `yes` → 命令执行返回 9 行结果 → 汇总回答。

### 2.3 工具确认：输入 no 拒绝

输入 `no` 则工具**不执行**。Agent 收到 `Failed denied` 后不会重试同一个调用，而是提出替代方案：

![工具确认拒绝](docs_assets/img/repl_deny.png)

### 2.4 会话记忆：继续上次对话

如果工作目录下存在 `sling.json`，启动时会先问一句。回答 `yes` 就带着上次整段对话继续：

![启动时询问是否继续上次对话](docs_assets/img/repl_resume.png)

> 想开新会话：删掉 `sling.json`，或启动时回答 `no`。

---

## 3. 入口 B：单次任务 `--task`

无人值守，结束时打印一行 `####SLING_RUN####` 遥测 JSON（评测脚本读这行）。
**注意：`--task` 模式下 `run_bash` 不再询问，会直接执行。**

### 3.1 最小成功运行

```powershell
uv run --locked sling --task "Reply with the single word PONG and nothing else. Do not call any tools." --telemetry-out run.json
```

![单次任务与遥测](docs_assets/img/task_ping.png)

遥测读法（本图）：
- `outcome: completed` —— 成功结束；退出码 0
- `calls: 0, turns: 1` —— 没调工具，一问一答
- `prompt_total: 3334, completion_total: 3` —— 本轮累计的输入 / 输出 token
- `[ctx]: 3334 / 300000 tokens` —— 当前上下文占 3334，压缩阈值 30 万

### 3.2 真实调用多个工具

```powershell
uv run --locked sling --task "Do these steps: 1) read README.md and tell me its title line. 2) run the shell command `dir /b` in the terminal. 3) write the word DONE into sandbox/note.txt. Keep every reply to one line."
```

![多工具任务](docs_assets/img/task_tools.png)

工具调用逐个打印在输出里，模型的最终回答也确实压成了一行；
末尾 `calls_by_tool` 是 `read_file` 2、`grep_file` 1、`run_bash` 1、`write_file` 1，
`calls: 5`、`ok: 5`，五个调用全部成功。

---

## 4. 入口 C：TUI 全屏界面

```powershell
uv run --script tui.py            # 正常启动（读 .env 的 key）
uv run --script tui.py --demo     # 离线演示，不需要 key、不产生费用
uv run --script tui.py --help
```

![TUI 帮助](docs_assets/img/tui_help.png)

下面两张就是 TUI 的真实界面（中文提问）。主界面上，你的输入、模型的回答、
工具调用卡片分区显示；底部状态栏实时显示阶段（`COMPLETED`）、token 数和工具次数：

![TUI 中文提问：两轮对话](docs_assets/img/feed.png)

当 Agent 要执行 `run_bash` 时，界面中央弹出审批对话框，列出工具名和完整参数，
选 `Allow once` 放行或 `Deny · Esc` 拒绝；背后能看到左侧会话列表和消息流：

![TUI 审批对话框](docs_assets/img/modal.png)

TUI 内的常用快捷键：

| 快捷键 | 作用 |
| --- | --- |
| `Enter` | 发送输入 |
| `Ctrl+N` | 新建会话 |
| `F2` | 显示/隐藏左侧会话列表 |
| `Ctrl+E` | 展开/收起全部工具调用详情 |
| `Ctrl+C` | 中止当前任务（已完成的文件修改保留） |
| `Ctrl+Q` | 保存并退出 |

工具调用会以卡片形式出现，**run_bash 等危险工具会弹“PERMISSION REQUIRED”对话框**，
选 `Allow once` 放行或 `Deny · Esc` 拒绝。`--demo` 模式下数据全是本地模拟，不联网。

### 4.1 TUI 里切换模型（`/model` 或 `Ctrl+M`）

在输入框输入 `/model`（或按 `Ctrl+M`），TUI 会从接口**实时拉取可用模型列表**：

- ↑↓ 移动高亮，`Enter` 选中，`Esc` 取消
- 选中后右上角 `LOCAL AGENT` 标牌立即显示当前模型名
- **从下一条消息开始生效**——worker 子进程按消息启动，换模型不用重启 TUI

> 列表拉取失败时（断网、key 无效），弹窗会提示手动设 `SLING_MODEL`。
> 拉取用的是 `.env` 里配置的接口；在 AMD 接口下列出的是第 6.4 节那 16 个模型。

选中的模型随下一条消息传给 worker 子进程，实测切到 `Qwen3.8-27B` 后遥测的
prompt token 数与 GLM 明显不同，确认请求真的发给了新模型。

---

## 5. 中文提问示范

前面章节的任务指令都是英文，因为项目提示词和工具输出是英文，混在一起不好区分
「你问的」和「它答的」。**用中文提问就没有这个问题**：中文是你的输入，
工具名和框架日志保持英文，一眼分得清。

### 5.1 中文单次任务

```powershell
uv run --locked sling --task "只回复两个字：连通。不要调用任何工具。"
```

![中文单次任务](docs_assets/img/zh_task_ping.png)

`连通` 两个字原样返回，遥测里 `"outcome": "completed"` 确认成功——
中文指令和英文指令在框架里完全等价。

### 5.2 中文 REPL：读文件并总结

```powershell
uv run --locked sling
```

在 `Please enter your command ->` 后输入中文任务：

![中文 REPL 读文件](docs_assets/img/zh_repl_hello.png)

图中可以分清三种内容：黄色提示符后是你输入的中文；`read_file: {...}` 是工具调用
（框架发英文参数）；最后一段中文是模型的回答。

### 5.3 中文任务 + 工具审批

让 Agent 跑命令，提示符出现后输入 `yes` 放行：

![中文 REPL 放行](docs_assets/img/zh_repl_allow.png)

输入 `no` 拒绝，Agent 收到 `Failed denied` 后用中文道歉并给出替代方案：

![中文 REPL 拒绝](docs_assets/img/zh_repl_deny.png)

### 5.4 中文任务触发安全边界

往工作区根目录写文件会被拒，Agent 原样引用英文拒绝消息后改写到 `sandbox/`：

![中文任务写限制](docs_assets/img/zh_guard_write.png)

读 `.env` 同样被拒：

![中文任务读 .env 被拒](docs_assets/img/zh_guard_secret.png)

> 中文提问时，模型的回答和它引用的拒绝消息都是中文或英文原句，
> 但框架自身的工具行（`read_file:`、`[ctx]:`、`[outcome]:`）永远是英文格式——
> 这正是区分「AI 在说话」还是「框架在打印」的可靠标志。

---

## 6. AMD Radeon Cloud 接口

### 6.1 配置生效检查

```powershell
Get-Content .env
uv run --locked python -c "from sling.config import CONFIG; print(CONFIG.provider, CONFIG.base_url, CONFIG.model_main)"
```

![AMD 配置检查](docs_assets/img/amd_wiring.png)

python 打印的三行（`provider` / `base_url` / `model`）与第 1 节 A 方案一致，配置就生效了。

### 6.2 真实请求

```powershell
uv run --locked sling --task "Reply with the single word PONG and nothing else. Do not call any tools."
```

![AMD 真实请求](docs_assets/img/amd_live.png)

`PONG` 加 `outcome: completed` 说明接口和 key 都通了。
注意 `[ctx]: 3125 / 64000 tokens` 里的阈值是 64000：AMD 走 openai 档，压缩阈值比 DeepSeek 档小，见第 8 章。

### 6.3 多轮工具调用

```powershell
uv run --locked sling --task "Read README.md and tell me its first heading line. Then run the shell command `dir /b src\sling` and count the entries. Reply in two lines."
```

![AMD 多轮工具](docs_assets/img/amd_tools.png)

> **本项目为此修过一个真实 bug**：AMD 的流式接口每个 chunk 都带 `role`，
> OpenAI SDK 会累加成 `assistantassistantassistant...`，第二轮请求发回去就被
> AMD 服务端以 `unknown variant` 拒绝。修复方式是在 `agent.py`（响应归一化）和
> `config.py`（发送前兜底校验）把非法 role 修正为 `assistant`。
> 上图是修复后的实测：3 轮、3 次工具调用（`read_file`、`glob_file`、`run_bash`）、全部成功。

### 6.4 可选模型与临时切换

从 `/models` 接口实际拉取的模型（16 个）：

| 分类 | 模型 ID |
| --- | --- |
| DeepSeek | `DeepSeek-V4.1-Flash`、`DeepSeek-V4-Flash` |
| GLM | `GLM-5.3-Flash`（当前默认） |
| Qwen | `Qwen3.8-27B`、`Qwen3.8-Flash-Next`、`Qwen4-35B-A3B`、`Qwen3-Embedding-8B` |
| MiniCPM | `MiniCPM5-2B`、`MiniCPM-V-4.7-1B`、`MiniCPM-V-4.7-35B-A3B` |
| 其他 | `Clef`、`d3`、`d3-flash`、`Gemma-4-31B-IT`、`Hy4-flash`、`MiMo-V2.6-Flash` |

**临时换模型**（只对本次命令生效，不用改 `.env`）：

```powershell
# PowerShell：换模型后直接跑（也可以用 --model 参数，见下）
$env:SLING_MODEL='deepseek-flash'
uv run --locked sling --task "Reply with the single word PONG and nothing else. Do not call any tools."
```

![临时换模型](docs_assets/img/model_switch.png)

遥测里 `"model": "deepseek-flash"` 说明覆盖生效。写全名同样有效，下面是显式指定
`deepseek-v4-flash` 的对照：

![显式指定 deepseek-v4-flash](docs_assets/img/model_deepseek.png)

**永久换模型**则改 `.env` 里的 `SLING_MODEL`。

### 6.5 命令行参数速查（本项目新增）

```powershell
uv run --locked sling --model GLM-5.3-Flash --task "..."   # 临时换模型
uv run --locked sling --provider deepseek --task "..."     # 临时换接口档
uv run --locked sling --ui zh                              # 中文界面提示
```

- `--model`：优先级高于 `.env` 和 `$env:SLING_MODEL`，只对本次运行生效
- `--ui zh`：把 REPL 提示符、工具确认语、退出语换成中文
  （`请输入你的任务 ->`、`Agent 想调用工具: ... 允许吗？(yes/no) ->`、`再见！`）；
  也可以设 `SLING_UI=zh`。框架自身的日志行（`[ctx]`、`[outcome]`）保持英文
- 另外两处体验修正：流式回复和 `[ctx]` 统计行之间现在会换行，不再黏在一起；
  Windows 下系统提示词自动注入 cmd.exe 命令对照（用 `dir` 不用 `ls` 等），
  Agent 首轮试错会少一次

---

## 7. 安全边界（5 个防线实测）

### 7.1 敏感文件读不到

让 Agent 读 `.env`，直接被拒绝并原样回显错误：

![读 .env 被拒](docs_assets/img/guard_secret.png)

### 7.2 只能写 `sandbox/`

往工作区根目录写文件会被挡下，提示落到 `sandbox/` 才成功：

![写限制](docs_assets/img/guard_write.png)

> 文件状态类拒绝（`need_read` / `stale` / `exists`）会把**当前文件内容**一起返回，
> Agent 不必再猜文件里是什么；权限类拒绝（上面这种 `PermissionError`）只给原因，不带内容。

### 7.3 改文件前必须先读过

没读过就直接 `edit_file`，返回 `need_read` 拒绝：

![未读编辑被拒](docs_assets/img/guard_stale.png)

### 7.4 子 shell 里看不到密钥

`run_bash` 的子进程环境被过滤（`*KEY*`/`*TOKEN*`/`*SECRET*`/`*PASSWORD*`/`*AUTH*`
全部剔除），三个 key 变量打印出来都是 `None`，`PATH` 则正常：

![密钥过滤](docs_assets/img/guard_bash_env.png)

### 7.5 Windows 限制：run_sandbox 不可用

`run_sandbox` 依赖 `os.getuid()`，Windows 没有该函数，调用返回失败但**不会让进程崩溃**：

![run_sandbox 限制](docs_assets/img/guard_sandbox.png)

需要真容器隔离请用 WSL2。另外注意：`run_bash` 在本机走的是 `cmd.exe`，
`ls` 不可用，要写 `dir`。

### 7.6 评测档会放开以上限制

```powershell
$env:SLING_PROFILE='bench'
uv run --locked sling --task "..."
```

![bench 档](docs_assets/img/bench_profile.png)

首行 `profile = bench, guard = False/False, turns = 300` 说明读写限制被全部解除
（`False/False`）、轮数上限提到 300、系统提示词换成“不许提问、自己决定”的评测版。
**平时别开，只在跑 benchmark 时用。**

---

## 8. 上下文压缩

把阈值调小到 3600 token，再丢长任务，就会看到自动压缩：

```powershell
$env:SLING_COMPACT_LIMIT='3600'
uv run --locked sling --task "Read these files ONE AT A TIME with read_file, exactly one file per reply, in this order: README.md, pyproject.toml, uv.lock (offset 1 limit 80), tui.py (offset 1 limit 80), QUICKSTART.md, TUTORIAL.md, .editorconfig, .gitignore, README.md (offset 2 limit 40), QUICKSTART.md (offset 2 limit 40), pyproject.toml (offset 1 limit 40), tui.py (offset 100 limit 60). After the last file, reply with the single word DONE."
```

![上下文压缩](docs_assets/img/compaction.png)

读法：
- `[ctx]: 6256 / 3600 tokens` —— 数值已超过阈值 3600
- `[compact content]: compacting the content....` —— 每轮开头发现超限，先压缩
- `[compact content]: compact done -- 2.2s` —— 换到子模型（`SLING_SUB_MODEL`，默认与主模型同名）把旧历史压成摘要，
  被删掉的原文留档到 `sling_history.jsonl`
- 本例压缩了 3 次（2.2s / 3.4s / 7.3s），12 次读文件全部成功（`calls: 12`、`ok: 12`），任务正常收尾

DeepSeek 档默认阈值 30 万 token，正常使用几乎碰不到；**AMD / OpenAI 档是 6.4 万**，
第 6 章截图里就是 64000。想更早压缩就调小 `SLING_COMPACT_LIMIT`。

---

## 9. 错误场景与自动重试

### 9.1 没有 API Key

命令行入口 `sling` 会连 `--help` 一起在 import 阶段失败，这是设计如此，
不是安装坏了（TUI 的 `--demo` 不读配置，不受影响）：

![无 key 报错](docs_assets/img/err_nokey.png)

### 9.2 Key 无效（401）

`--task` 模式打印 `[run failed]` 和遥测行，退出码 1：

![401 报错](docs_assets/img/err_401.png)

### 9.3 网络不通（自动重试）

连接类错误自动指数退避：最多发 5 次请求，日志打出 4 行 `[retry]`
（间隔 2s → 4s → 8s → 16s，编号 1/5 到 4/5），第 5 次仍失败才报错：

![自动重试](docs_assets/img/err_retry.png)

> 退出码速查：`completed=0`、`error=1`、`exhausted=3`（轮数耗尽）、
> `timeout=4`（超时）、`interrupted=130`（Ctrl+C）。

---

## 10. 排错速查表

| 症状 | 原因 | 处理 |
| --- | --- | --- |
| `RuntimeError: [api error]: set ...` | 没读到 key | 检查 `.env` 或 `$env:SLING_API_KEY` |
| `401 / Invalid bearer token` | key 无效或与接口不匹配 | 换 key；AMD/DeepSeek 的 key 不能混用 |
| 连续 `[retry] ... n/5` | 网络或接口地址错 | 检查 `SLING_BASE_URL` |
| `PermissionError: ... .env` | 安全边界生效（正常） | 让 Agent 别读敏感文件 |
| `PermissionError: ... restricted in sandbox` | 写到了 `sandbox/` 外 | 指令里明确写 `sandbox/xxx.py` |
| `need_read` / `stale` 拒绝 | 没读过文件或文件被改过 | 先 `read_file` 再 `edit_file` |
| `module 'os' has no attribute 'getuid'` | `run_sandbox` 在 Windows 不可用 | 改用 `run_bash` 或 WSL2 |
| 命令总是 90 秒超时 | 交互式/前台长命令 | 加 `-y` 等非交互参数，或后台运行 |
| 中文乱码 | 终端编码 | `chcp 65001` 或 `$env:PYTHONUTF8='1'` |

---

## 附录：这些截图是怎么来的

```powershell
cd D:\workplace\sling

# 1) 重跑全部 29 个场景，真实输出存进 docs_assets/raw/*.json
#    （默认走 DeepSeek；加 raw_env 的场景直接用项目的 .env / AMD 配置）
.venv\Scripts\python.exe docs_assets\capture.py

# 2) 渲染成 Windows Terminal 风格截图，输出到 docs_assets/img/*.png
#    （渲染用自带 Pillow 的系统 Python）
"D:\DSH\home\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" docs_assets\render.py
```

- `capture.py` 用 `wait_for` 等待提示符出现再输入，所以 REPL 的 `yes`/`no` 不会错位；
  键入的文字按时间线回放合并进输出。
- `render.py` 按语义着色：错误红、提示黄、工具调用青、遥测绿；
  超过 54 行的输出截头留尾并标注省略行数。
- 所有出现的 API Key 在渲染前统一替换为 `***REDACTED***`。
