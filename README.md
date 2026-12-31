<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
    <img src="assets/logo-light.svg" alt="Sling" width="420">
  </picture>
  <p>A small, complete coding agent in ~1,700 lines of Python.</p>
  <p>
    <a href="README.zh-CN.md">中文说明</a>
    · <a href="https://lywlywlywlywlyw.github.io/blog/sling-guide/">10-chapter practical guide</a>
    · <a href="#safety-model">Safety model</a>
    · <a href="#writing-a-tool">Write a tool</a>
  </p>
</div>

---

## Overview

Sling is a coding agent you can read end to end. One agent loop, nine tools,
one file per subsystem — no framework layers between you and the request.

It sits between [mini-agent](https://github.com/lywlywlywlywlyw/mini-agent)
(352 lines, the teaching version) and a full harness: real enough to use
daily, small enough to understand completely.

- **Pydantic tools** — typed inputs, generated JSON Schema, validation before
  execution.
- **Reliable transport** — streaming responses, exponential-backoff retries,
  token-level context compaction.
- **Session memory** — resume a conversation from where you left off.
- **Two entry points** — a plain REPL and a single-file
  [TUI](src/sling/tui.py) with model switching.
- **Any OpenAI-compatible endpoint** — DeepSeek, AMD Radeon Cloud, or anything
  else with four lines of configuration.

## Context compaction

Long sessions don't die at the context window. When prompt tokens cross
`compact_limit` (default 64k, configurable), a summarizing sub-agent
compresses the whole history into a fixed six-section handoff — original
goal, completed steps, key constraints and discoveries, current file state,
remaining TODOs, critical data — and the same agent continues from that
summary alone. The design goal: another instance could pick the task up
from the handoff without losing the thread, which is what makes unattended
long tasks viable.

## Installation

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+ (uv installs it).

```sh
git clone https://github.com/lywlywlywlywlyw/sling.git
cd sling
uv sync --locked
```

## Quick start

Store your API settings once, then launch:

```sh
sling login                  # prompts for the key (hidden input)
sling status                 # shows which source the key comes from
uv run --locked sling        # REPL
uv run --locked sling-tui    # TUI
```

> **Why the long command for the TUI?** The scripts are installed inside the
> project's `.venv`, which is not on your `PATH` — so typing `sling-tui`
> directly fails with "not recognized as a cmdlet/program" (PowerShell) or
> "not recognized as an internal or external command" (cmd). `uv run` runs
> the command inside that venv for you, which is why every launch command in
> this README carries the `uv run --locked` prefix. The same applies to the
> REPL: use `uv run --locked sling`, not `sling`.

`sling login` accepts flags for non-interactive setup:

```sh
sling login --key rc-... --provider openai \
            --base-url https://your-endpoint/v1 --model GLM-5.3-Flash
```

Everything is stored in `~/.sling/credentials.json` (outside any project, so
it never ends up in a repository). `sling logout` removes it.

Alternatively, use the environment or a `.env` file at the project root:

```ini
SLING_PROVIDER=openai
SLING_BASE_URL=https://your-endpoint/v1
SLING_MODEL=GLM-5.3-Flash
SLING_API_KEY=your-key
```

Key precedence: real environment variables > `sling login` credentials >
`.env`. `sling status` reports the source currently in effect.

A real REPL session (live GLM call, `/help`, streamed answer with
token accounting):

<p align="center">
  <img src="assets/repl-live.png" alt="sling REPL live session" width="720">
</p>

### Project instructions (AGENTS.md)

Put an `AGENTS.md` file in the directory where you start sling and it is
appended to the system prompt for every session in that workspace:

```markdown
# Project rules

- This project uses cmd.exe, not bash.
- Tests run with: uv run --locked pytest tests/
- Never touch the files in vendor/.
```

Missing file changes nothing; files over ~24k characters are truncated.
The same file is read by other coding agents, so one file serves them all.

### Execution trace

Every tool call (arguments, outcome, tag, duration), every compaction, and
each run result is recorded into the session file's `events` array, so a
session doubles as a replayable trace of what the agent did:

```
/trace          full trace of this session
/trace 20       last 20 events only
```

```
20:04:53 tool_call   read_file: {"file_path": "README.md", "limit": 1}  [12ms]
20:04:54 run_end     outcome=completed, turns=2, calls=1, prompt_total=6454, wall=6.32
```

Failed calls carry their refusal tag (`need_read`, `stale`, `denied`, ...),
so a bad run can be diagnosed after the fact. Events are capped at 500 per
session; `--task` runs additionally emit the one-line `####SLING_RUN####`
summary and `--telemetry-out` JSON for eval scripts.

`SLING_PROVIDER` is `deepseek` (default) or `openai` (any OpenAI-compatible
endpoint). Run `uv run --locked sling --help` for `--task`, `--model`,
`--provider`, and `--ui`.

### Environment variables

All variables below match `src/sling/config.py` and `src/sling/main.py`:

| Variable | What it does | Example |
| --- | --- | --- |
| `SLING_API_KEY` | API key (highest priority, overrides provider key env and stored login) | `sk-...` |
| `SLING_API_KEY_ENV` | Name of the fallback env var to read the API key from | `OPENAI_API_KEY` |
| `SLING_PROVIDER` | Provider backend (`deepseek` or `openai`) | `openai` |
| `SLING_BASE_URL` | Base URL for the provider API (`OPENAI_BASE_URL` is used as fallback for `openai`) | `https://api.openai.com/v1` |
| `SLING_MODEL` | Main model ID (also overrides sub-model unless `SLING_SUB_MODEL` is set) | `GLM-5.3-Flash` |
| `SLING_SUB_MODEL` | Model ID for sub-agents / compaction | `deepseek-v4-flash` |
| `SLING_REASONING_EFFORT` | Reasoning effort sent to OpenAI-compatible models | `medium` |
| `SLING_WORK_SPACE` | Workspace root directory (defaults to current working directory) | `/path/to/repo` |
| `SLING_UI` | Interface language for prompts (`en` or `zh`) | `zh` |
| `SLING_PROFILE` | Set to `bench` to enable unattended benchmark profile overrides | `bench` |
| `SLING_NO_COLOR` | Disable ANSI colors when present (any value) | `1` |
| `NO_COLOR` | Standard opt-out to disable ANSI colors when present (any value) | `1` |
| `FORCE_COLOR` | Force ANSI colors on even when stdout is piped | `1` |
| `SLING_MAX_TOKENS_MAIN` | Override max output tokens for the main agent (positive integer) | `8192` |
| `SLING_MAX_TOKENS_SUB` | Override max output tokens for sub-agents (positive integer) | `4096` |
| `SLING_COMPACT_LIMIT` | Override token threshold that triggers context compaction (positive integer) | `64000` |
| `SLING_SESSIONS_DIR` | Directory where session JSON files are stored | `~/.sling/sessions` |
| `SLING_WALL_BUDGET` | Wall-clock time budget in seconds for the `bench` profile (default `1400.0`) | `600` |
| `SLING_TUI_PYTHON` | Python interpreter used by the TUI to spawn its worker process | `/path/to/python` |

Run a single task with `SLING_MODEL` set:

```sh
SLING_MODEL=GLM-5.3-Flash uv run --locked sling --task "Summarize README.md"
```

### TUI keys

| Key | Action |
| --- | --- |
| `Enter` | Send message |
| `Ctrl+N` / `F2` | New session / session list |
| `Ctrl+M`, `/model` | Switch model |
| `Ctrl+E` | Expand tool details |
| `Ctrl+C` / `Ctrl+Q` | Cancel task / quit |

## Safety model

| Boundary | Behavior |
| --- | --- |
| Reads | Workspace only; `.env`, `*.key`, `.ssh/` are refused |
| Writes | Restricted to `sandbox/` |
| Shell env | `*KEY*`, `*TOKEN*`, `*SECRET*`, `*PASSWORD*`, `*AUTH*` stripped |
| Tool calls | `run_bash`, `run_sandbox`, `run_subagent` require approval in interactive mode |
| Code execution | `run_sandbox` uses a network-disabled, read-only Docker container |

`SLING_PROFILE=bench` removes these limits for unattended evaluation.
On Windows, `run_bash` uses `cmd.exe`; `run_sandbox` needs WSL2.

## Writing a tool

```python
from pydantic import BaseModel, ConfigDict, Field

from sling.agent import SlingAgent
from sling.tool.box import TOOLS, ToolDefinition


class CountWordsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, description="Text to count words in.")


def count_words(args: CountWordsInput) -> str:
    return str(len(args.text.split()))


agent = SlingAgent([*TOOLS, ToolDefinition(
    name="count_words",
    description="Count whitespace-separated words in text.",
    parameters=CountWordsInput,
    function=count_words,
    risky=False,
)])
```

See [Pydantic models](https://docs.pydantic.dev/latest/concepts/models/) for
input-schema details.

## Learn more

The [10-chapter practical guide](https://lywlywlywlywlyw.github.io/blog/sling-guide/)
walks one running example — a mini travel assistant — through every face of
sling: the agent loop, the four permission tiers, context compaction, sessions
and credentials, six-section handover summaries, sub-agents, skills, the bench
profile, sandbox boundaries, and endpoint/credential/retry infrastructure.
Each capability comes with real screenshots. Available in Chinese and English.

## Development

```sh
uv run --with pytest --locked pytest tests/   # offline test suite
uv run --locked ruff check src         # lint
```

CI runs both on every push.

## License

[MIT](LICENSE)
