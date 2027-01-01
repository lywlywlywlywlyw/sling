<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
    <img src="assets/logo-light.svg" alt="Sling" width="420">
  </picture>
  <p>一个用约 3000 行 Python 写成的小型完整编码智能体（另有终端界面）。</p>
  <p>
    <a href="https://lywlywlywlywlyw.github.io/blog/sling-guide/">10 章实战指南</a>
    · <a href="#安全模型">安全模型</a>
    · <a href="#写一个工具">写一个工具</a>
    · <a href="CONTRIBUTING.md">贡献指南</a>
    · English README below
  </p>
</div>

---

## 概览

Sling 是一个你能从头读到尾的编码智能体。一个 agent 循环，九个工具，一个子系统一个文件——你和请求之间没有任何框架层。

它处在 [mini-agent](https://github.com/lywlywlywlywlyw/mini-agent)
（352 行教学版）和完整 harness 之间：真实到可以日常使用，小到可以完全读懂。

- **Pydantic 工具**——类型化输入，自动生成 JSON Schema，执行前先验证。
- **可靠的传输层**——流式响应、指数退避重试、token 级上下文压缩。
- **会话记忆**——对话可以从中断的地方接着聊。
- **两个入口**——一个纯 REPL 和一个单文件 [TUI](src/sling/tui.py)，支持切换模型。
- **任何 OpenAI 兼容端点**——DeepSeek、AMD Radeon Cloud，或其他任何端点，四行配置。

## 上下文压缩

长会话不会死在上下文窗口上。当 prompt token 越过 `compact_limit`（默认 64k，可配置）时，一个总结子代理会把整段历史压成固定六段的交接摘要——原始目标、已完成步骤、关键约束与发现、当前文件状态、剩余待办、关键数据——然后同一个 agent 只凭这份摘要继续干活。设计目标很明确：换个实例只看交接书也能无缝接手，无人值守的长任务因此才跑得通。

## 安装

需要 [uv](https://docs.astral.sh/uv/) 和 Python 3.12+（uv 会自动装）。

```sh
git clone https://github.com/lywlywlywlywlyw/sling.git
cd sling
uv sync --locked
```

## 快速开始

先存一次 API 配置，然后启动：

```sh
sling login                  # 提示输入 key（隐藏输入）
sling status                 # 显示 key 当前从哪来
uv run --locked sling        # REPL
uv run --locked sling-tui    # TUI
```

> **为什么 TUI 要用长命令？** 这些脚本装在项目的 `.venv` 里，`.venv` 不在
> `PATH` 上——直接敲 `sling-tui` 会报「无法将 sling-tui 项识别为
> cmdlet、函数、脚本文件或可运行程序的名字」（PowerShell）或「不是内部或
> 外部命令」（cmd）。`uv run` 会替你进入这个 venv 再执行命令，所以本
> README 里所有启动命令都带 `uv run --locked` 前缀。REPL 同理，用
> `uv run --locked sling`，不要直接敲 `sling`。

`sling login` 支持非交互参数：

```sh
sling login --key rc-... --provider openai \
            --base-url https://your-endpoint/v1 --model GLM-5.3-Flash
```

所有内容存在 `~/.sling/credentials.json`（在项目之外，永远不会进仓库）。`sling logout` 删除。

也可以用环境变量或项目根目录的 `.env`：

```ini
SLING_PROVIDER=openai
SLING_BASE_URL=https://your-endpoint/v1
SLING_MODEL=GLM-5.3-Flash
SLING_API_KEY=your-key
```

key 优先级：真实环境变量 > `sling login` 凭证 > `.env`。`sling status` 显示当前生效的来源。

### 环境变量

sling 读取的全部环境变量（来自 `src/sling/config.py`），也可以写在项目根目录的
`.env` 文件里：

| 变量 | 作用 | 示例 |
| --- | --- | --- |
| `SLING_WORK_SPACE` | 工作区目录（默认：当前目录） | `/path/to/project` |
| `SLING_PROVIDER` | `deepseek`（默认）或 `openai`（任何 OpenAI 兼容端点）；`--provider` 可覆盖 | `openai` |
| `SLING_MODEL` | 主模型，未单独设置时子代理也用它；`--model` 可覆盖 | `GLM-5.3-Flash` |
| `SLING_SUB_MODEL` | 子代理模型（须与主模型同一 provider） | `deepseek-v4-flash` |
| `SLING_API_KEY` | API key；优先于下面的 provider key | `sk-...` |
| `SLING_API_KEY_ENV` | 存放 provider key 的变量名（默认按 provider 为 `DEEPSEEK_API_KEY` 或 `OPENAI_API_KEY`） | `MY_PROVIDER_KEY` |
| `DEEPSEEK_API_KEY` / `OPENAI_API_KEY` | provider 的 API key，`SLING_API_KEY` 未设置时使用 | `sk-...` |
| `SLING_BASE_URL` | API 端点 base URL | `https://your-endpoint/v1` |
| `OPENAI_BASE_URL` | `openai` provider 的端点，`SLING_BASE_URL` 未设置时使用 | `https://api.openai.com/v1` |
| `SLING_REASONING_EFFORT` | 推理强度（`openai` provider） | `medium` |
| `SLING_UI` | 界面语言，`en`（默认）或 `zh`；`--ui` 可覆盖 | `zh` |
| `SLING_PROFILE` | 设为 `bench` 启用无人值守评测档（见安全模型） | `bench` |
| `SLING_MAX_TOKENS_MAIN` | 主 agent 最大输出 token 数（正整数） | `100000` |
| `SLING_MAX_TOKENS_SUB` | 子代理最大输出 token 数（正整数） | `50000` |
| `SLING_COMPACT_LIMIT` | 触发上下文压缩的 prompt token 阈值（正整数） | `64000` |
| `SLING_NO_COLOR` / `NO_COLOR` | 关闭 ANSI 颜色（任意值）；等同于 `--no-color` | `1` |
| `FORCE_COLOR` | 即使输出被管道也强制 ANSI 颜色；等同于 `--color` | `1` |

例如，不进 REPL、换一个模型跑单个任务：

```sh
SLING_MODEL=GLM-5.3-Flash uv run --locked sling --task "summarize this repo"
```

一次真实的 REPL 会话（真实调用 GLM，`/help`、流式回答、token 计账都在）：

<p align="center">
  <img src="assets/repl-live.png" alt="sling REPL 实跑会话" width="720">
</p>

### 项目指令（AGENTS.md）

在启动 sling 的目录放一个 `AGENTS.md`，它会被追加到该工作区每个会话的系统提示词：

```markdown
# 项目规则

- 本项目用 cmd.exe，不用 bash。
- 测试命令：uv run --locked pytest tests/
- 不要碰 vendor/ 里的文件。
```

没有这个文件就什么都不变；超过约 24k 字符会被截断。
其他编码智能体也读同一个文件，一份文件大家通用。

### 执行轨迹（trace）

每次工具调用（参数、成败、拒绝 tag、耗时）、每次压缩、每轮运行结果都会记录
进会话文件的 `events` 数组——会话文件本身就是一份可回放的轨迹：

```
/trace          查看本会话完整轨迹
/trace 20       只看最近 20 条
```

```
20:04:53 tool_call   read_file: {"file_path": "README.md", "limit": 1}  [12ms]
20:04:54 run_end     outcome=completed, turns=2, calls=1, prompt_total=6454, wall=6.32
```

失败的调用带拒绝 tag（`need_read`、`stale`、`denied`……），跑砸了可以事后定位。
每会话事件上限 500 条；`--task` 模式另有 `####SLING_RUN####` 单行摘要和
`--telemetry-out` JSON，供评测脚本使用。

`SLING_PROVIDER` 是 `deepseek`（默认）或 `openai`（任何 OpenAI 兼容端点）。
运行 `uv run --locked sling --help` 查看 `--task`、`--model`、`--provider` 和 `--ui`。

### TUI 快捷键

| 按键 | 动作 |
| --- | --- |
| `Enter` | 发送消息 |
| `Ctrl+N` / `F2` | 新会话 / 会话列表 |
| `Ctrl+M`、`/model` | 切换模型 |
| `Ctrl+E` | 展开工具详情 |
| `Ctrl+C` / `Ctrl+Q` | 取消任务 / 退出 |

## 安全模型

| 边界 | 行为 |
| --- | --- |
| 读 | 仅限工作区；`.env`、`*.key`、`.ssh/` 直接拒绝 |
| 写 | 只能写 `sandbox/` |
| shell 环境 | 剥离 `*KEY*`、`*TOKEN*`、`*SECRET*`、`*PASSWORD*`、`*AUTH*` |
| 工具调用 | `run_bash`、`run_sandbox`、`run_subagent` 在交互模式下需要审批；`--task` 模式会拒绝需要审批的调用，除非加上 `--approve-all` |
| 代码执行 | `run_sandbox` 用禁网只读的 Docker 容器 |

`SLING_PROFILE=bench` 会解除这些限制，用于无人值守评测。
Windows 上 `run_bash` 用 `cmd.exe`；`run_sandbox` 需要 WSL2。

### 升级 `--task` 脚本

- **以前：** `--task` 会静默批准所有需要审批的调用。
- **现在：** `--task` 会拒绝这些调用。内置允许名单里的命令（如 `git status`）
  仍会直接运行；无论加不加这个参数，拒绝名单都会拦截。

如果脚本依赖旧行为，加上这个参数即可：

```diff
-sling --task "build the project"
+sling --task "build the project" --approve-all
```

调用被拒绝不会改变退出码：模型会读到拒绝原因，仍可能以 `0` 结束。
被拒绝的次数记在 `####SLING_RUN####` 摘要里 `failed_by_tag` 的 `denied` 下。

## 写一个工具

```python
from pydantic import BaseModel, ConfigDict, Field

from sling.agent import SlingAgent
from sling.tool.box import TOOLS, ToolDefinition


class CountWordsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, description="要数词的文本。")


def count_words(args: CountWordsInput) -> str:
    return str(len(args.text.split()))


agent = SlingAgent([*TOOLS, ToolDefinition(
    name="count_words",
    description="数一下文本里用空白分隔的词数。",
    parameters=CountWordsInput,
    function=count_words,
    risky=False,
)])
```

输入 schema 细节见 [Pydantic 模型文档](https://docs.pydantic.dev/latest/concepts/models/)。

## 了解更多

[10 章实战指南](https://lywlywlywlywlyw.github.io/blog/sling-guide/)用一个贯穿案例——一个小旅行助手——把 sling 的每一面走了一遍：agent 循环、四层权限、上下文压缩、会话与凭证、六段交接书摘要、子智能体、skills、bench 档、sandbox 边界，以及端点/凭证/重试的基础设施。每个能力都配真实截图。有中文和英文两个版本。

## 开发

```sh
uv run --with pytest --locked pytest tests/   # 离线测试套件
uv run --locked ruff check src         # lint
```

CI 在每次 push 时运行以上两项。

## 许可证

[MIT](LICENSE)
