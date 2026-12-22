# sling 实践指南 —— 按《How-Agentic》章节顺序学智能体

> 结构对照 [Datawhale《How-Agentic：从零开始设计智能体》](https://datawhalechina.github.io/how-agentic/zh/#project)
> 的小节顺序，但内容全是 sling 自己的功能与真实截图——不改他的代码，
> 只借他的章节地图。
>
> 贯穿案例：**做一个小旅行助手**（查天气 / 推荐目的地 / 生成三日行程）。
> 每一章问它一个问题，串起 sling 的十个能力面。
>
> 截图约定：**界面是英文**（产品真实样子），**用户提问全中文**——
> 中文=你问的，英文=框架打印的。环境 Windows / uv / Python 3.12 / sling v0.6.0，
> 全部实测，图在 [`docs_assets/img/`](docs_assets/img/)。
>
> 需要"每个命令+每张图怎么来的"逐条对照，见 [TUTORIAL.md](TUTORIAL.md)。

---

## 上篇：智能体基础

### 第 1 章 认识智能体 —— 从会回答，到会行动

**1.1 sling 是什么**

一个能读完源码的编码智能体：一个 agent 循环、九个工具、一个子系统一个文件。
它和"聊天机器人"的差别就在第 1 章这张图里：你不只是问，它会真的去
`read_file`、`dir`、写文件——行动需要权限，这就是后面几章的伏笔。

```powershell
cd D:\workplace\sling
uv sync --locked
uv --version
uv run --locked python -c "from sling.tool.box import TOOLS; print('tools registered:', len(TOOLS))"
```

![环境自检](docs_assets/img/env_check.png)

**1.2 三个入口**

| 入口 | 命令 | 用在哪 |
| --- | --- | --- |
| REPL | `uv run --locked sling` | 交互探索，日常主力 |
| 单次任务 | `sling --task "..."` | 无人值守，评测脚本 |
| TUI | `sling-tui` | 全屏界面，流式 Markdown |

**1.3 第一次提问：小旅行助手**

REPL 启动后英文提示符里输入中文任务（不写代码，先要方案）：

```powershell
uv run --locked sling
```

> Please enter your command ->
> **我想做一个小旅行助手：能查天气、推荐目的地、生成三日行程。先不要写代码，
> 给我这个助手需要哪些工具和模块，分三点说。**

![小旅行助手开场](docs_assets/img/repl_travel.png)

它把三个功能拆成三点：天气查询工具（缓存+降级+城市名校验）、目的地推荐
模块（知识库+主题匹配）、三日行程生成器（天气联动排期），外加一个把三者
串起来的编排器。**这就是智能体的第一层价值：把模糊需求收敛成可执行结构。**

第二问让它读真实文件感受一下"会行动"：

> **读一下 README.md，用两句话总结这个项目。除了 read_file 不要调用别的工具。**

![REPL 读文件总结](docs_assets/img/repl_hello.png)

**1.4 TUI 视角**

```powershell
sling-tui
```

同样的问题在 TUI 里：你的输入、流式渲染的 Markdown 回答、工具卡片、
底部 ctx 进度条（第 3 章细讲）：

![TUI 主界面](docs_assets/img/feed.png)

---

### 第 2 章 工具与执行 —— 行动需要权限

**2.1 九个工具一张表**

| 类别 | 工具 |
| --- | --- |
| 读 | `read_file` `grep_file` `glob_file` |
| 写 | `write_file` `edit_file` |
| 执行 | `run_bash` `run_sandbox` |
| 编排 | `run_todo` `run_subagent` |

**2.2 四层权限（v0.6 重做）**

问你之前先做静态评估——大部分日常操作根本不打扰你：

| 层 | 行为 | 例子 |
| --- | --- | --- |
| Tier 1 | **直接拒**，不问 | `del` `rmdir` `format` `shutdown` |
| Tier 2 | **强制问**，绕不过 | 绝对路径、`..`、`cd` |
| Tier 3 | **静默放行** | `dir` `type` `findstr` `git status` `echo` |
| Tier 4 | 按工具默认 | `run_bash` 等要问 |

中文任务要求跑 `dir`，整轮一个确认提示都没有（Tier 3 直接过）：

![安全命令免问：dir 直接执行](docs_assets/img/repl_allow.png)

**2.3 三选一：yes / always / no**

不在免问名单里的命令（`python 脚本`）会停在英文确认行：

```
the agent will use the tool: run_bash: command="..."
ALLOW or Not(yes / always / no) ->
```

回 `always` 之后**本会话**同工具免问——第二次运行没再弹：

![危险命令确认 + always 免后续](docs_assets/img/repl_allow_yes.png)

回 `no` 则不执行，它改提替代方案：

![输入 no 拒绝](docs_assets/img/repl_deny.png)

**2.4 Tier 1 静态拒绝**

`del` 这种连问都不问，直接 `-> Failed denied`，它随后解释并给非破坏性建议：

![静态拒绝：del 被直接拦下](docs_assets/img/repl_deny_static.png)

**2.5 TUI 的内联权限卡**

TUI 不弹模态框盖住消息流，权限卡嵌在流里，`y/a/n` 快捷键：

![内联权限卡片](docs_assets/img/inline.png)

> 第 9 章会看到：`--task` 评测档绕过整套权限层；写操作永远只能落在 `sandbox/`。

---

### 第 3 章 理解上下文 —— 窗口、阈值与进度条

**3.1 ctx 是什么**

每次请求都带全量历史，`[ctx]: 3218 / 64000` 是当前 token 数与压缩阈值。
AMD 档 6.4 万，DeepSeek 档 30 万。

**3.2 TUI 进度条**

状态栏 `ctx 12% ██░░…`：20 格方块，<70% 灰、<85% 黄、≥85% 红——
快到阈值时变色预警（见上方 TUI 主界面图底部状态栏）。

**3.3 阈值怎么调**

```powershell
$env:SLING_COMPACT_LIMIT='3600'   # 本次进程生效；永久改 .env
```

**3.4 到阈值自动压缩**（第 5 章展开）

![上下文压缩](docs_assets/img/compaction.png)

图里 `[ctx]: 5747 / 3600` 超限 → `[compact content]: compacting…`
→ `compact done -- 46.1s`，压缩 2 次后任务仍正常跑完。

---

### 第 4 章 知识与记忆 —— 会话、项目指令、凭证

**4.1 会话存在哪**

**`~/.sling/sessions/`**，每会话一个 JSON，REPL 与 TUI 共享一个库：
TUI 里的对话，REPL 里 `/resume` 能接着聊。

**4.2 列出会话、切换会话**

```
/sessions        # 列出（最新在前，-> 标当前）
/resume 1        # 切到第 n 个
```

![/resume 切换会话](docs_assets/img/repl_resume.png)

开新会话用 `/new`——旧的立即存盘；没说话就退出不会留垃圾文件。

**4.3 项目指令：AGENTS.md**

工作区根的 `AGENTS.md` 自动追加为第二条 system 消息（>24k 字符截断），
项目约定写这里，每个会话都生效。

**4.4 凭证也是知识**

```powershell
uv run --locked sling login    # 存 ~/.sling/credentials.json
uv run --locked sling status   # 看 key 当前从哪来
```

![sling status 显示 key 来源](docs_assets/img/login_status.png)

优先级：**真实环境变量 > sling login > 项目 .env**。

---

## 下篇：专题设计与实践

### 第 5 章 智能体记忆 —— 压缩成六段交接书

上下文满了怎么"记住但不超载"？sling 的做法是把旧历史压成
**六段结构化摘要**（借鉴 KamaClaude compactor）：

1. **Original Goal** —— 你最初要什么
2. **Completed Steps** —— 做了哪些（文件、命令、决策）
3. **Key Constraints & Discoveries** —— 中途学到的约束
4. **Current File State** —— 每个改动文件的现状
5. **Remaining TODOs** —— 剩什么没做
6. **Critical Data** —— 下一实例必须逐字拿到的值

> 设计目标：**另一个模型实例只看这 6 段就能无缝接手**。被删的原文留档在
> `sling_history.jsonl`。触发截图见第 3 章压缩图。

---

### 第 6 章 多智能体协作 —— run_subagent

可拆分的子任务交给子智能体，它花自己的轮数，只返回摘要：

| agent_type | 职责 |
| --- | --- |
| `explore_agent` | 探查、读文件、定位 |
| `coding_agent` | 写代码、改文件 |
| `planning_agent` | 读+分析、出计划 |

`run_subagent` 属于 Tier 4 默认要确认的工具——你看它带着任务摘要被批准：

![run_subagent 多智能体](docs_assets/img/repl_subagent.png)

> 系统提示词的 O2：**只在子任务真的可分时用**——子智能体不免费。

---

### 第 7 章 自进化智能体 —— skills 积累经验

智能体的"经验"沉淀成 skill（带 frontmatter 的 Markdown），下次直接 `/skill` 调用：

| 内置 skill | 用途 |
| --- | --- |
| `review` | 严格代码评审，按严重度输出 |
| `summarize` | 文件/目录结构化概览 |
| `fix` | 诊断修复失败，用测试验证 |

![/skill review 实测](docs_assets/img/repl_skill.png)

查找顺序：项目 `.sling/skills/` > `~/.sling/skills/` > 内置——
**项目可覆盖内置**，这就是"自进化"：踩过的坑写成 skill，团队共享。

自定义一个只要放个 `.md`：

```markdown
---
name: trip-plan
description: 按城市和天数生成行程
---
给 $ARGUMENTS 生成一份行程：第 1 天 / 第 2 天 / 第 3 天，标注室内备选。$ARGUMENTS 是城市和天数。
```

> 旅行助手的行程生成能力，第一版不用写代码——`/skill trip-plan 北京 3天` 就是。

TUI 里敲 `/` 直接浮出全部 skill 实时筛选：

![斜杠补全浮窗](docs_assets/img/slash.png)

---

### 第 8 章 Agentic RL —— 评测档与遥测

**8.1 遥测 JSON**（评测脚本的接口）

```powershell
uv run --locked sling --task "只回复两个字：连通。不要调用任何工具。" --telemetry-out run.json
```

![单次任务与遥测](docs_assets/img/task_ping.png)

`####SLING_RUN####{...}` 一行含 `outcome/calls/turns/ok/prompt_total/
completion_total/calls_by_tool`——多工具任务的逐工具计数：

![多工具任务](docs_assets/img/task_tools.png)

**8.2 bench 档：无干扰环境**

```powershell
$env:SLING_PROFILE='bench'
```

![bench 档](docs_assets/img/bench_profile.png)

`guard = False/False, turns = 300`：读写限制解除、**四层权限旁路**
（无人值守）、提示词换成"不许提问、自己决定"。**只在跑 benchmark 时开。**

> 退出码：`completed=0`、`error=1`、`exhausted=3`、`timeout=4`、`interrupted=130`。

---

### 第 9 章 具身智能体 —— 受限的"身体"

sling 的"身体"是文件系统与 shell——所有行动都被边界框住：

**9.1 只能写 sandbox/**

![写限制](docs_assets/img/guard_write.png)

**9.2 改文件前必须读过**

![未读编辑被拒](docs_assets/img/guard_stale.png)

> 状态类拒绝（`need_read`/`stale`/`exists`）会把**当前文件内容**一起返回，
> 不用猜；权限类拒绝只给原因。

**9.3 run_sandbox：容器隔离**

`run_sandbox` 把代码扔进无网络的 docker（Windows 本机不可用，走 WSL2）：

![run_sandbox 限制](docs_assets/img/guard_sandbox.png)

**9.4 子 shell 读不到密钥**

`run_bash` 的子进程环境过滤 `*KEY*`/`*TOKEN*`/`*SECRET*`：

![密钥过滤](docs_assets/img/guard_bash_env.png)

> 行动边界的完整清单（读敏感文件被拒等）在 [TUTORIAL.md 第 7 章](TUTORIAL.md)。

---

### 第 10 章 Agent Infra —— 端点、凭证、容错

**10.1 凭证链**（第 4 章讲过存取，这里讲结构）

```
真实环境变量  >  sling login  >  项目 .env
```

没配 key 时启动直接报错，设计如此不是安装坏：

![无 key 报错](docs_assets/img/err_nokey.png)

**10.2 多端点**

任何 OpenAI 兼容端点四行配置。AMD Radeon Cloud 实测：

![AMD 配置检查](docs_assets/img/amd_wiring.png)

真实请求 + 多轮工具调用：

![AMD 真实请求](docs_assets/img/amd_live.png)

![AMD 多轮工具](docs_assets/img/amd_tools.png)

**10.3 key 错、网断怎么办**

![401 报错](docs_assets/img/err_401.png)

连接类错误自动指数退避（5 次，2s→4s→8s→16s）：

![自动重试](docs_assets/img/err_retry.png)

**10.4 临时换模型**

```powershell
uv run --locked sling --model DeepSeek-V4-Flash --task "只回复两个字：连通。不要调用任何工具。"
```

![--model 临时换模型](docs_assets/img/model_switch.png)

> 旅行助手后面要换模型调优？`--model` 临时切、`/model` 会话内切、
> `.env`/`sling login` 永久切——三档各管一层。

---

## 学完这条路，回头看

| How-Agentic 概念 | sling 对应物 | 本指南章节 |
| --- | --- | --- |
| 智能体循环 | `agent.py` `_run_turn` | 第 1 章 |
| 工具与执行 | 九工具 + 四层权限 | 第 2 章 |
| 上下文 | ctx 条 / `compact_limit` | 第 3 章 |
| 知识与记忆 | 会话库 / AGENTS.md / 凭证 | 第 4 章 |
| 记忆（专题） | 六段摘要压缩 | 第 5 章 |
| 多智能体 | `run_subagent` | 第 6 章 |
| 自进化 | skills 三级查找 | 第 7 章 |
| Agentic RL | bench 档 + 遥测 | 第 8 章 |
| 具身 | sandbox 边界 | 第 9 章 |
| Agent Infra | 凭证链 / 多端点 / 重试 | 第 10 章 |

下一步：把小旅行助手真的写出来——用 `read_file`/`edit_file` 在 `sandbox/`
里落代码，用第 7 章的 skill 把"行程生成"固化下来。
