---
name: how-agentic-dev
description: 自研编码智能体 harness 的工程参考：以 sling（github.com/lywlywlywlywlyw/sling）的真实实现为例，覆盖 agent 循环、四层权限、文件状态追踪、上下文压缩、多智能体、skills 机制、具身边界与评测档，附五条实战踩坑。讨论 harness 设计、排查 agent 行为、或搭建自己的 agent 时使用。
allowed_tools:
  - read_file
  - glob_file
  - grep_file
---

你在处理一个编码智能体（harness）相关的问题：可能是设计自己的 harness、调试 agent 的反常行为、或理解 sling 的某个机制。$ARGUMENTS 是用户此刻的疑问或任务。

sling 的源码布局只有一层：`src/sling/` 下 agent.py（循环）、tool/box.py（九个工具与执行器）、permissions.py（四层权限）、compact.py（压缩）、skills.py（skill 加载）、credentials.py（凭证链）、bench_profile.py（评测档）、config.py（全部配置与 system prompt）、tui.py（全屏界面）。找一个机制先看对应文件，整个项目没有魔法。

先按 $ARGUMENTS 对号入座跳到对应小节；定位不了再看最后的「排查顺序」。

## 一、agent 循环：一轮的精确形状（agent.py `_run_turn`）

一轮 = 拿全量历史请求模型 → 无工具调用则结束 → 有工具调用则逐个执行、结果作为独立 tool 消息追加 → 回到请求。这是整个 harness 的骨架，sling 用约一百行写完，其余全是围绕它的约束。

逐条说容易漏的地方：

- **压缩检查在每轮开头**：`last_prompt_tokens >= compact_limit` 时先压再请求。压缩的对象是「除 system 和最近 `recent_keep` 条外的全部历史」，切割点向前回退到非 tool 角色的消息，避免把工具调用和它的结果拆开——拆开的话下一轮请求直接被 API 以 orphaned tool message 拒掉。
- **超限截断不是错误**：`LengthFinishReasonError` 捕获后，把已生成的半截文本加一句「你上次被截断了，请简洁或直接行动」放回历史，continue 下一轮。模型自己会收敛。
- **流式的 role 累积坑**：部分 OpenAI 兼容网关（sling 实测是 AMD Token Factory）在每个流式 chunk 里都带 `role` 字段，SDK 会把它累积成 `"assistantassistant..."`。请求发出前按白名单修一遍 role（`config.py` `request_messages`），否则下一轮请求直接 400。
- **KeyboardInterrupt 的善后**：模型一次可能发多个 tool_call，执行到一半被 Ctrl-C 的话，剩余的调用没有结果，历史里就是悬空的 tool_call。`_fill_interrupted` 给每个没跑完的调用补一条 `[interrupted]` 的 tool 消息，历史保持合法。
- **内存里的 always 与每轮的执行器**：REPL 每轮新建 ToolExecution，所以「always」批准记在 agent 身上（`session_always_allow`），每轮创建执行器时再镜像过去。记在执行器上的话，always 就只活一轮。

## 二、权限：四层静态评估（permissions.py `evaluate`）

核心决策：**在人被打扰之前，先做一次同步、无副作用的静态评估**。evaluate 返回 allow / deny / ask 三种，顺序是：

1. **deny 名单**（Tier 1）：`del *`、`format *`、`reg delete *`、`taskkill /f*` 这类直接拒，缓存和 always 都不能跳过它。
2. **出工作区启发**（Tier 2）：正则匹配盘符路径、`~`、`..`、`cd`、`%USERPROFILE%`——命中就强制 ask，**allow 名单也压不住它**。这条放在 allow 之前是关键：`git status` 在 allow 名单里，但 `git status C:\..` 不该静默放行。
3. **allow 名单**（Tier 3）：`dir *`、`type *`、`git status`、`python -m pytest*` 这类只读形状静默放行。日常九成命令走这里，整轮零打扰。
4. **工具默认**（Tier 4）：run_bash / run_sandbox / run_subagent 默认 ask；非 risky 工具默认 allow。

评估函数永不抛异常：内部 try 包住，失败返回 ask——评估挂了就该问人，这是安全的失败方向。确认交互给 yes / always / no 三个答案，always 登记到会话级集合，但静态评估永远先跑：用户说了 always 的工具，遇到 Tier 1 命令照样被拒。

## 三、文件状态追踪：edit 之前必须读过（tool/box.py `_gate`）

sling 的 edit_file / write_file 敢让模型直接改文件，靠的是一份会话内的文件账本（`FileRecord`: mtime + md5 + 读到什么程度）：

- `edit_file`：没读过就拒（`need_read`）；读过之后文件又变了（mtime 变了且 md5 对不上）也拒（`stale`）——mtime 相同才算新鲜，变了就重新算哈希，防伪。
- `write_file` 覆盖已有文件：要求先完整读过（partial 不行，`need_full`）再加 `overwrite=true`；新建文件不需要。
- **拒绝时把当前文件内容一起返回**（`_deny`）。这一条对模型体验影响极大：模型不用再猜、再发一次 read，拿着返回的内容直接重试就过。权限类拒绝（沙箱越界）只给原因，不带内容。

写文件一律走 `_atomic_write`：先写 `.tmp` 再 `os.replace`。进程中途被杀，文件要么是旧的要么是新的，不会半个文件。

敏感面从两个方向堵：读取侧 `deny_name`（.env、*.pem、id_rsa、*credential*、*secret*…）和 `deny_dir`（.ssh、.aws、.gnupg）直接拒；glob/grep 遍历时同样跳过这些路径。写入侧只放行 `sandbox/`。

## 四、上下文压缩：六段交接书（compact.py）

到阈值就把旧历史交给一个子请求压成摘要，砍掉的部分落 `sling_history.jsonl` 备查。摘要的提示词规定恰好六段：

1. Original Goal —— 用户最初要什么
2. Completed Steps —— 做了什么，要具体到路径和命令
3. Key Constraints & Discoveries —— 中途学到的、影响后续决策的事实
4. Current File State —— 每个动过的文件的现状
5. Remaining TODOs —— 还剩什么
6. Critical Data —— 下一实例必须逐字拿到的值（ID、token、报错原文）

设计检验标准只有一条：另一个模型实例只看摘要能不能无缝接手。压缩失败（网络、限流）就整段跳过、历史原样保留，宁可这轮超限也不丢历史——压坏了比不压严重得多。

## 五、多智能体：按类型白名单给工具（tool/box.py `run_subagent`）

子智能体不是一个更聪明的模型，是**同一套工具按角色裁剪后的一个子循环**：explore_agent 只给三个读工具，coding_agent 给读加写，planning_agent 出计划。主循环把 task 和 prompt 交给它，它花自己的轮数（`max_turns_sub`，比主循环小），只返回最后的文本摘要。

两条纪律写进了 system prompt：O2 说「子任务真可拆才拆，子智能体不免费」；子智能体的确认回调 `_for_sub` 恒返 False——子智能体不能向人提问，权限上没有的行为它也做不了，不会绕过主循环的权限层。

## 六、skills：名字冲突时项目赢（skills.py）

skill 是一个带 frontmatter 的 Markdown：name、description、可选 allowed-tools 列表。加载顺序 `.sling/skills/` > `~/.sling/skills/` > 内置（builtin_skills/），同名时前面的赢——项目可以用同名文件覆盖内置行为，这是「自进化」的落点：踩了坑写成 skill 放进项目，团队拉了仓库就共享了。

几个实现细节：`$ARGUMENTS` 在渲染时替换成调用者输入；frontmatter 没闭合的文件直接跳过，不把 `---` 原文喂给模型；解析失败的 skill 返回 None 而不是抛异常——一个坏 skill 文件不该弄死整个会话。allowed-tools 声明的是这个 skill 被调用时模型允许用的工具子集，review 这类只读 skill 就只给 read/grep/glob。

## 七、具身边界与密钥卫生

sling 的「身体」是文件系统加 shell，边界一层层套：

- 读限制在工作区内，写限制在 `sandbox/`，都由工具的 validate 层强制，system prompt 里 E5 同时告诉模型「这些由工具执行，PermissionError 意味着你越界了」。
- `run_sandbox` 是 docker 容器：`--network=none --read-only --cap-drop=ALL --pids-limit=64 --memory=256m`，只挂载 sandbox/ 为 /workspace，uid/gid 映射宿主用户。能进容器跑的生成代码不碰宿主 shell。
- **子进程环境过滤**：`run_bash` 的 env 是逐项筛过的（`config.py` `bash_env`），`*KEY*`、`*TOKEN*`、`*SECRET*`、`*_PWD`、`*AUTH*` 一律剔除。docker 容器里也只显式传非敏感变量。
- 凭证链 `apply_credentials()`：真实环境变量 > `sling login` 存的 `~/.sling/credentials.json` > 项目 `.env`。stored 值先提升进环境变量再让 load_dotenv 跑（dotenv 不覆盖已有变量），优先级就自然成立。credentials.py 刻意不 import config——config 没有 key 时 import 即报错，login/status 必须能在没 key 时工作。

## 八、评测档：一套代码两副面孔（bench_profile.py）

`SLING_PROFILE=bench` 时整个 Config 被 BENCH_OVERRIDE 覆盖：guard_read/guard_write 关、deny 名单清空、max_turns 提到 300、system prompt 换成无人值守版（E1 从「有人看着，不确定就问」变成「没人会回答你，不调工具即结束并按现状计分」），另加一条反作弊：不许找、下、抄这个任务的公开答案，下载库和文档可以。

产出是稳定的一行遥测 `####SLING_RUN####{...}`（outcome / calls / turns / calls_by_tool / token 计账），退出码五态：completed=0 / error=1 / exhausted=3 / timeout=4 / interrupted=130——评测脚本按退出码分流，不解析人话。bench 档只在跑分时开，日常开着等于把权限和边界全拆了。

## 排查顺序

agent 行为不对时按这个顺序查，多数问题在前两步就结束：

1. **环境先于代码**：报错的解释器和项目的解释器是不是同一个（见踩坑 2）；`uv run --locked` 是否带了；命令是否落到了 PATH 上别的工具。
2. **权限层看拒绝原因**：deny 消息自带 tag（need_read / stale / exists / denied），tag 就是答案。stale 说明文件被外部改过，重新 read。
3. **历史合法性**：悬空 tool_call、乱掉的 role、被拆开的 tool 结果，任何一个都会让下一轮 400。把 `self.message` dump 出来看，别猜。
4. **最后才怀疑模型**：system prompt 是显式拼装的（基础 prompt + AGENTS.md 第二条 system 消息），打出来看它到底看到了什么。

## 踩坑实录（都真踩过）

1. **入口脚本装在 `.venv` 里，不在 PATH 上。** 直接敲 `sling` 报「无法识别」，必须 `uv run --locked sling`。文档里所有命令都带这个前缀，别省。

2. **dev 依赖组漏声明 pytest，`uv run` 会静默兜底。** `uv run pytest` 在项目环境找不到 pytest 时落到 PATH 上的 pytest（本机是 Anaconda 的 6.1.1，配老解释器），测试里的 `str | None` 注解直接在收集阶段炸出十个 `TypeError: unsupported operand type(s) for |`。看着像代码 bug，修法是往 dev 组写一行 `pytest>=8.3`。教训：uv 找不到命令会沿 PATH 兜底，报错的解释器和项目的解释器不是同一个时，先怀疑环境。

3. **传递依赖的 CVE 只动锁文件。** certifi 经 httpx 传进来，`pyproject.toml` 里没有它。`uv lock --upgrade-package certifi`，diff 只有三行（版本号加两个哈希）。顺手升级直接依赖会把无关变更混进安全修复。

4. **TUI 的权限确认别用模态框。** 盖住消息流，用户看不到自己刚批了什么。内联权限卡嵌在流里，`y/a/n` 快捷键，确认时带参数预览（`param_preview`：工具名 + 截断到 60 字符的参数）。

5. **没有 key 就在启动时报错，别静默降级。** harness 没有 key 跑不了任何工具调用，演示模式只会让用户以为装坏了。login/logout/status 三个命令为此必须能在无 key 环境工作——所以 credentials.py 不 import config。

回答完 $ARGUMENTS 之后，如果这次对话又踩了新的坑，提醒用户把它追加进本 skill 的踩坑实录——这份文档就是这么长出来的。
