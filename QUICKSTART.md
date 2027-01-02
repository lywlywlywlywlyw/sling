# sling 快速启动（Windows 实测版）

> 本文所有命令都在 `D:\workplace\sling` 下、PowerShell 中**实际执行过**：
> uv 0.13.13 / Python 3.12.16 / Docker 28.5.1。
> 其中包含一次**真实调用 DeepSeek 并成功返回**（见第 4 节），不是只写没验证。
> 上游 `README.md` 面向 macOS 与 Linux，Windows 有几处差异，见 [第 6 节](#6-windows-已知限制实测)。

## 一分钟版

```powershell
cd D:\workplace\sling
uv sync --locked          # 建 .venv 并装锁定依赖（只需一次）
uv run --locked sling login   # 存 key 到 ~/.sling/credentials.json（推荐）
uv run --locked sling
```

---

## 0. 环境自检

```powershell
cd D:\workplace\sling
uv --version
docker --version
```

| 依赖 | 本机状态 | 说明 |
| --- | --- | --- |
| **uv** | ✅ 0.13.13（`D:\uv\bin\uv.exe`） | 有它就不必手动装 Python |
| **Python 3.12+** | ✅ 由 uv 自动下载 3.12.16 | 项目要求 ≥3.12；**不要**用 Anaconda 的 3.8 |
| **Docker** | ✅ 28.5.1 | 只有 `run_sandbox` 需要，而它在 Windows 上不可用（见第 6 节） |
| **DeepSeek Key** | ❗ 需要你填 | <https://platform.deepseek.com/api_keys> |

## 1. 安装依赖（一次）

```powershell
uv sync --locked
```

- 在项目内创建 `.venv/`（Python **3.12.16**），安装 20 个锁定版本的包
- 成功标志：最后出现 `Installed 20 packages`（重复执行时显示 `Audited`）
- uv 把进度写在 **stderr**，PowerShell 可能渲染成红色，**这不是错误**

## 2. 填 API Key（三选一）

**方式 A：`sling login`（推荐，存一次到处可用）**

```powershell
uv run --locked sling login
```

按提示输入 key（**隐藏输入，不回显**），存到 `C:\Users\你\.sling\credentials.json`。
也可以一行写完（适合脚本）：

```powershell
uv run --locked sling login --key "rc-你的key" --provider openai `
    --base-url "https://developer.amd.com.cn/radeon/api/v1" --model "GLM-5.3-Flash"
```

- key 存在**用户主目录**，不在项目文件夹里，永远不会误传到 GitHub
- 查看当前 key 来自哪里：`sling status`；删除：`sling logout`
- 换 key 只需重新跑一次 `sling login`

**方式 B：环境变量**（只对当前窗口有效）

```powershell
$env:DEEPSEEK_API_KEY = "sk-你的key"
```

**方式 C：`.env` 文件**（每次启动自动读取）

```powershell
notepad .env
```

```ini
DEEPSEEK_API_KEY=sk-你的key
```

> **优先级**：真实环境变量 > `sling login` 凭证 > `.env`。
> `.env` 已被 `.gitignore` 排除，不会入库。
> 程序用 `find_dotenv(usecwd=True)`，从**当前所在目录**向上查找 `.env`。
>
> ⚠️ 实测提醒：它会一路向上找。本项目已在 `D:\workplace\sling\.env` 里填过 key，
> 所以在 `sling` 目录下运行**不设任何变量也能读到**（就近目录的 `.env` 优先）。
> 用了 `sling login` 之后，建议把 `.env` 里的 key 行删掉，避免两处维护。

## 2.5 项目级指令（AGENTS.md，可选）

在**启动 sling 的目录**放一个 `AGENTS.md`，sling 每次会话都会自动把它注入系统提示词：

```markdown
# 项目规则

- 本项目在 Windows 上跑，shell 是 cmd.exe（用 dir 不用 ls）
- 测试命令：uv run --locked pytest tests/
- vendor/ 目录不要动
```

- 文件不存在 → 一切照旧；超过约 2.4 万字符会截断
- 冲突时 AGENTS.md 的指令**优先于**内置默认提示词
- 其它编码代理（Claude Code 等）也认这个文件名，一份文件大家共用

## 3. 三种入口

| 入口 | 命令 | 特点 |
| --- | --- | --- |
| **交互 REPL** | `uv run --locked sling` | 危险工具会逐次征求同意；`quit` / `exit` / `bye` 退出 |
| **单次任务** | `uv run --locked sling --task "把 README 里的工具整理成表格" --telemetry-out run.json` | 无人值守，结束时输出一行结构化 JSON |
| **TUI** | `uv run --locked sling-tui` | 全屏界面；加 `--demo` 可**不填 key** 直接看 |

> **踩坑提示**：直接敲 `sling-tui` 或 `sling` 会报「无法将该项识别为 cmdlet……」。
> 这些脚本装在项目 `.venv` 里，不在 `PATH` 上，**必须通过 `uv run --locked` 启动**，
> 它会替你进入 venv 再执行。下面所有命令同理。

**第一次建议先跑 TUI demo** —— 不需要 key、不产生费用，能立刻看到界面长什么样：

```powershell
uv run --locked sling-tui --demo
```

想先花几分钱试试真实效果，用这道**只读、不跑命令**的小题（实测约 0.02 元）：

```powershell
uv run --locked sling --task "read README.md then summarize it in two sentences."
```

## 4. 一次真实运行长什么样

未填有效 key 时（实测输出，说明请求确实发到了 DeepSeek）：

```
[sling]: profile = local, work_space = D:\workplace\sling, guard = True/True, turns = 50, wall = None
[run failed]: agent run failed: AuthenticationError: Error code: 401 - ...
####SLING_RUN####{"profile": "local", "model": "deepseek-v4-flash", "outcome": "error", ...}
```

填上有效 key 后，**实测成功的一次运行**（原文照录，用 `deepseek-v4-flash`，耗时 1.2 秒）：

```powershell
uv run --locked sling --task "Reply with the single word PONG and nothing else. Do not call any tools." --telemetry-out run.json
```

```
[sling]: profile = local, work_space = D:\workplace\sling, guard = True/True, turns = 50, wall = None
PONG[ctx]: 3334 / 300000 tokens, out 3
####SLING_RUN####{"profile": "local", "model": "deepseek-v4-flash", "thinking": "enabled",
  "outcome": "completed", "calls": 0, "turns": 1, "ok": 0, "last_prompt": 3334,
  "prompt_total": 3334, "completion_total": 3, "wall": 1.198, "err": ""}
```

退出码 `0`，这一轮的账单约 **0.007 元**（3334 输入 + 3 输出）。

带工具调用的一次（实测，`read_file` 被真正执行）：

```
[sling]: profile = local, work_space = D:\workplace\sling, guard = True/True, turns = 50, wall = None
I'll read the README first.[ctx]: 3328 / 300000 tokens, out 47

read_file: {"file_path": "README.md"}
sling is a compact (~3,000-line) Python coding agent built for learning ...
[ctx]: 6062 / 300000 tokens, out 142
####SLING_RUN####{...
  "outcome": "completed", "calls": 1, "turns": 2, "ok": 1,
  "calls_by_tool": {"read_file": 1}, "last_prompt": 6062,
  "prompt_total": 9390, "completion_total": 189, "wall": 2.04, "err": ""}
```

读法：`calls=1` 是工具调用次数，`turns=2` 是两轮（第一轮决定调工具，第二轮总结），
`calls_by_tool` 是每个工具被用了多少次，`ok=1` 是成功次数。

> 顺带一个有意思的观察：如果你给"读 README"又同时要求"不许调用任何工具"，
> 模型会拒绝执行并反问你 —— 它不会为了完成任务去编造文件内容。
> 这恰好说明系统提示词里那句 "Verify rather than assume" 是生效的。

> 小瑕疵：流式输出和 `[ctx]` 之间不会换行，所以会看到 `PONG[ctx]: ...` 黏在一起，属正常现象。

几个读法：

- `[ctx]: A / B tokens, out C` —— 当前 prompt 占 `A` token，压缩阈值 `B`（默认 30 万），本次输出 `C`
- `run_bash` / `run_sandbox` / `run_subagent` 是"危险工具"：**交互模式**下每次都会问
  `ALLOW or Not(yes/no)`；**`--task` 模式不会问**，需要审批的调用会直接被拒绝，
  除非加上 `--approve-all`
- **只有 `--task` 模式**才打印 `####SLING_RUN####`（给评测脚本读的标记行）
- 退出码映射：`completed=0`、`error=1`、`exhausted=3`（轮数耗尽）、`timeout=4`、`context_limit=5`（prompt 超出模型上下文窗口）、`interrupted=130`

> ⚠️ 安全提醒：`--task` 模式下，内置允许名单里的 `run_bash` 命令仍会直接执行；
> 加上 `--approve-all` 后，其他需要审批的命令也**不征求同意**，会在你的工作目录直接执行 shell。
> 在不受信任的目录里跑，请优先用交互模式；`write_file` / `edit_file` 仍受"只能写 `sandbox/`"限制。

交互模式里想看 agent 刚才干了什么，用 `/trace`：每次工具调用（参数、成败、耗时）、
每次上下文压缩、每轮结束状态都记进会话文件，失败调用带着拒绝原因（`need_read` / `stale` / `denied`）：

```
/trace          整个会话的轨迹
/trace 20       只看最近 20 条
```

## 5. 它默认怎么限制 Agent

| 项 | 默认行为 | 怎么调整 |
| --- | --- | --- |
| 读文件 | 仅限工作目录；`.env`、`*.key`、`*.pem`、`.ssh/` 一律拒绝 | 代码内 `deny_name` / `deny_dir` |
| 写文件 | **只能写 `sandbox/`**，写到别处会被 `PermissionError` 挡下（首次写入会自动创建该目录） | 让 Agent 写 `sandbox/xxx.py` |
| bash 环境变量 | 过滤掉 `*KEY*` / `*TOKEN*` / `*SECRET*` / `*PASSWORD*` | `config.py` 的 `bash_env_deny` |
| bash 超时 | 90 秒 | 代码内 `bash_timeout` |
| 轮数上限 | 主 Agent 50 轮 / 子 Agent 20 轮 | 代码内 |
| 上下文压缩 | prompt 超过 30 万 token 才压缩，保留最近 20 条 | `SLING_COMPACT_LIMIT` |
| 会话记忆 | 存 `~/.sling/sessions/`（每会话一个 JSON），REPL 里 `/new` 开新会话、`/resume` 切回旧会话 | REPL 里 `/sessions` 列出全部会话 |
| 文件可写性校验 | 改文件前必须**读过**，且读后不能变 | 代码内 `edit_require_read` 等 |

## 6. Windows 已知限制（实测）

1. **`run_sandbox` 用不了。**
   代码用 `os.getuid()` / `os.getgid()` 指定容器内用户，Windows 没有这两个函数
   （实测 `hasattr(os, "getuid") == False`）。调用该工具会返回一条执行失败结果，不会让进程崩溃。
   需要真正的容器隔离 → 用 **WSL2** 跑本项目。

2. **`run_bash` 走的是 `cmd.exe`，不是 bash。**
   `ls` / `rm -rf` / `export` 都不成立，应写 `dir` / `del` / `set`。
   项目提示词是按 Unix 写的，首轮可能出现一两次试错，属正常。

3. **中文可能乱码**：先 `chcp 65001`，或设 `$env:PYTHONUTF8 = "1"`。

4. **路径里别带逗号**（Docker 挂载参数会解析错），例如不要放在 `D:\a,b\`。

## 7. 目录速查

| 路径 | 作用 | 是否入库 |
| --- | --- | --- |
| `.venv/` | uv 建的 Python 3.12 环境 | 忽略 |
| `sandbox/` | **唯一可写目录** | 忽略 |
| `.local/tui-sessions/` | TUI 的会话存档 | 忽略 |
| `jobs/` | benchmark 产出 | 忽略 |

会话记忆不在项目目录里，统一存 `~/.sling/sessions/`（每会话一个 JSON，含执行轨迹）；
项目根遗留的旧版 `sling.json` 启动时会自动迁移过去。压缩时被删掉的旧历史留档在
`sling_history.jsonl`。

## 8. 排错速查

| 症状 | 原因 | 处理 |
| --- | --- | --- |
| `uv : 无法将"uv"项识别` | uv 不在 PATH | 用全路径 `D:\uv\bin\uv.exe`，或把它加进 PATH |
| `[api error]: set DEEPSEEK_API_KEY` | 没读到 key | 确认是在**当前目录**设的，或改用 `.env` |
| `401 Authentication Fails` | key 填错/失效 | 重新生成，注意不要带引号和空格 |
| `PermissionError: ... restricted in ...\sandbox` | 让 Agent 写到了 `sandbox/` 之外 | 明确要求它写 `sandbox/xxx.py` |
| 命令总是 90 秒超时 | 前台长任务 / 交互式命令 | 让它后台跑并重定向输出，或加 `-y` 等非交互参数 |
| `run_sandbox requires Docker` | Docker 未装或未启动 | 启动 Docker Desktop，或改用 WSL2 |
| 首次 `uv sync` 退出码非 0 | uv 把进度写到 stderr，PowerShell 会包成一条错误记录 | 再执行一次；判定成功看 `.venv` 是否为 Python 3.12 |
| TUI 打不开 | 终端不支持全屏 | 用 Windows Terminal，或先用 REPL |
| `sling-tui` / `sling` 报「无法识别」 | 脚本在 `.venv` 里，不在 `PATH` 上 | 加前缀：`uv run --locked sling-tui` |

## 9. 不花钱的验证清单

```powershell
# 1) 命令可用
uv run --locked sling --help

# 2) 9 个工具都注册上了（期望输出 9）
uv run --locked python -c "from sling.tool.box import TOOLS; print(len(TOOLS))"

# 3) TUI 入口可用
uv run --locked sling-tui --help

# 4) 无 key 也能看界面
uv run --locked sling-tui --demo
```

这前三条与项目 CI 里的离线检查等价，全过说明装好了。

> ⚠️ 一个重要设计：这个项目在 **import 阶段**就校验 key，没有 key 会直接
> `RuntimeError: [api error]: set DEEPSEEK_API_KEY ...`。
> 上面命令现在能跑，是因为它读到了就近的 `D:\workplace\sling\.env`；
> 把那个文件删掉，连 `--help` 都会失败 —— 这是它的设计，不是你装错了。
> （实测：设 `$env:PYTHON_DOTENV_DISABLED = "1"` 即可复现该报错。）

## 10. 常用环境变量

| 变量 | 作用 | 默认 |
| --- | --- | --- |
| `DEEPSEEK_API_KEY` / `SLING_API_KEY` | 密钥 | — |
| `SLING_MODEL` | 主/子模型 | `deepseek-v4-flash` |
| `SLING_SUB_MODEL` | 子 Agent 模型 | 同主模型 |
| `SLING_BASE_URL` | 接口地址 | `https://api.deepseek.com` |
| `SLING_WORK_SPACE` | 工作目录 | 当前目录 |
| `SLING_MAX_TOKENS_MAIN` / `_SUB` | 单次输出上限 | 100000 / 50000 |
| `SLING_COMPACT_LIMIT` | 压缩触发阈值（token），必须小于模型的上下文窗口 | 300000 |
| `SLING_REASONING_EFFORT` | 思考强度 | 未设（thinking 默认 enabled） |
| `SLING_PROFILE=bench` | 切无人值守评测档（放开读写、300 轮、禁提问） | `local` |
| `SLING_WALL_BUDGET` | bench 档总时长预算（秒） | 1400 |

> 想换新模型名，可设 `SLING_MODEL=deepseek-flash`（旧名 `deepseek-v4-flash` 仍可调用）。

## 11. 它和我写的 `mini/` 是什么关系

- `mini/mini_agent.py`（352 行）：只有 loop + 4 个工具，用来讲清**原理**
- `sling`（约 3000 行 + TUI）：加上文件状态跟踪、三层安全边界、
  流式与中断恢复、token 级压缩、双 profile、CI 与测试，用来讲**可信度**

逐项对照见 [`../mini/README.md`](../mini/README.md) 的「离工业级还差什么」。
