<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
    <img src="assets/logo-light.svg" alt="Sling" width="420">
  </picture>
  <p>A small, complete coding agent in ~1,700 lines of Python.</p>
</div>

---

## Overview

Sling is a coding agent you can read end to end. One agent loop, nine tools,
one file per subsystem — no framework layers between you and the request.

- **Pydantic tools** — typed inputs, generated JSON Schema, validation before
  execution.
- **Reliable transport** — streaming responses, exponential-backoff retries,
  token-level context compaction.
- **Session memory** — resume a conversation from where you left off.
- **Two entry points** — a plain REPL and a single-file
  [TUI](src/sling/tui.py) with model switching.
- **Any OpenAI-compatible endpoint** — DeepSeek, AMD Radeon Cloud, or anything
  else with four lines of configuration.

## Installation

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+ (uv installs it).

```sh
git clone https://github.com/sling/sling.git
cd sling
uv sync --locked
```

## Quick start

Store your API settings once, then launch:

```sh
sling login                  # prompts for the key (hidden input)
sling status                 # shows which source the key comes from
uv run --locked sling        # REPL
sling-tui                    # TUI
```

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

`SLING_PROVIDER` is `deepseek` (default) or `openai` (any OpenAI-compatible
endpoint). Run `uv run --locked sling --help` for `--task`, `--model`,
`--provider`, and `--ui`.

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

## Documentation

| Document | Contents |
| --- | --- |
| [TUTORIAL.md](TUTORIAL.md) | Scene-by-scene walkthrough with screenshots (Chinese) |
| [QUICKSTART.md](QUICKSTART.md) | Windows setup, verified commands, troubleshooting |

## Development

```sh
uv run --with pytest --locked pytest tests/   # offline test suite
uv run --locked ruff check src         # lint
```

CI runs both on every push.

## License

No license file has been published yet — all rights reserved by default.
