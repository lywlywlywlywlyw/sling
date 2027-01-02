from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import os
import signal
import sys
import time
import uuid
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
import platform
import re

from rich.text import Text
from textual.app import App, ComposeResult
from textual.message import Message
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual import events
from textual.widgets import Button, Collapsible, Footer, Input, Label, Markdown, OptionList, Static
from textual.widgets.option_list import Option

from sling.session import SAVE_INTERVAL, SaveThrottle
from sling.skills import render_skill
from sling.tool.redact import redact

# Sessions live in the user's home, not the install directory — the package may
# be installed read-only (site-packages) while sessions are personal data.
ROOT = Path(os.environ.get("SLING_WORK_SPACE", Path.cwd())).resolve()
STORE = Path.home() / ".sling" / "sessions"
LOGO = "  ╲ ╱\n   ●\n   │\n     "

IS_WINDOWS = platform.system() == "Windows"

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def is_ctx_line(text: str) -> bool:
    """True for the agent's [ctx]: stats lines, whatever wraps them.

    agent.py prints these via C.dim, so with colors on they arrive wrapped in
    ANSI escapes, and the line always carries a leading newline (the print
    format starts with \n). A bare startswith("[ctx]:") missed every shape.
    """
    return _ANSI_RE.sub("", text).lstrip("\r\n \t").startswith("[ctx]:")


class MarkdownStreamBlock(Static):
    """Live assistant block: plain text while streaming, rendered as Markdown
    once the turn ends (borrowed from KamaClaude's LLMStreamBlock)."""

    DEFAULT_CSS = "MarkdownStreamBlock { padding: 0 2; }"

    def __init__(self, entry: dict, label: str):
        super().__init__("")
        self._entry = entry
        self._label = label
        self._finalized = False

    def refresh_text(self) -> None:
        """Repaint from the entry (streaming: cheap plain text)."""
        if self._finalized:
            return
        self.update(self._plain())

    def _plain(self) -> Text:
        text = Text(f"{self._label}\n", style="#91a6bd")
        text.append(self._entry.get("text", "")[-48000:].rstrip(), style="#d8e2f0")
        return text

    def finalize(self) -> None:
        """Swap the streamed text for rendered Markdown."""
        if self._finalized or not self._entry.get("text", "").strip():
            return
        self._finalized = True
        body = self._entry.get("text", "")[-48000:].rstrip()
        self.update(Text(f"{self._label}\n", style="#91a6bd"))
        self.mount(Markdown(body))

# POSIX-only signal; Windows resolves every termination path to taskkill below.
SIG_KILL = getattr(signal, "SIGKILL", signal.SIGTERM)


def kill_process_tree(pid: int, sig=SIG_KILL) -> None:
    """Terminate an agent worker and its children, portably.

    POSIX uses process groups (the worker is spawned with start_new_session).
    Windows has no process groups; taskkill /T walks the child tree instead.
    """
    with contextlib.suppress(ProcessLookupError, OSError):
        if IS_WINDOWS:
            os.system(f"taskkill /PID {pid} /T /F >nul 2>&1")
        else:
            os.killpg(pid, sig)


def atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def paired_history(messages: list[dict]) -> list[dict]:
    repaired, pending = [], {}
    for message in messages:
        if message.get("role") != "tool" and pending:
            repaired.extend({"role": "tool", "tool_call_id": key, "content":
                             "[interrupted] No result received. Check current files before retrying."}
                            for key in pending)
            pending = {}
        repaired.append(message)
        if message.get("role") == "assistant":
            pending = {call["id"]: True for call in message.get("tool_calls", [])}
        elif message.get("role") == "tool":
            pending.pop(message.get("tool_call_id"), None)
    repaired.extend({"role": "tool", "tool_call_id": key, "content":
                     "[interrupted] No result received. Check current files before retrying."}
                    for key in pending)
    return repaired


def executor_for_turn(regis: dict, confirm, request: dict):
    """Tool executor for one TUI worker turn.

    A non-empty ``allowed_tools`` list (a skill whitelist from the slash
    command) replaces the full registry. Missing or empty keeps every tool.
    """
    from sling.tool import box
    allowed = request.get("allowed_tools") or None
    return box.ToolExecution(
        regis,
        confirm,
        allowed_tools=allowed,
        skill_name=request.get("skill_name") or None,
    )


def agent_worker() -> None:
    channel = sys.stdout

    def emit(kind: str, **data: object) -> None:
        channel.write(json.dumps({"kind": kind, **data}, ensure_ascii=False) + "\n")
        channel.flush()

    class Output(io.TextIOBase):
        def write(self, text: str) -> int:
            if text and not is_ctx_line(text):
                emit("text", text=text)
            return len(text)

        def flush(self) -> None:
            channel.flush()

    try:
        request = json.loads(sys.stdin.readline())
        demo = request.get("demo", False)
        os.environ["SLING_PROFILE"] = "local"
        os.environ["SLING_WORK_SPACE"] = str(ROOT)
        model = request.get("model")
        if model:
            # fresh worker process each turn: setting the env var before
            # sling.config is imported is enough to switch models
            os.environ["SLING_MODEL"] = model
        if demo:
            os.environ["SLING_API_KEY"] = "offline-demo-not-a-real-key"
        if not demo:
            # the worker is a fresh process: without this, sling-login-only
            # users (no .env, no shell env) crash the worker at config import
            from sling.credentials import apply_credentials
            apply_credentials()
        from openai import OpenAI
        from openai.types.chat import ChatCompletionMessage
        import sling.agent as core
        from sling.config import CONFIG
        from sling.tool import box

        class ConnectedAgent(core.SlingAgent):
            def _save_memory(self, quiet=False, cfg=CONFIG, force=False):
                emit("history", messages=self.message, tokens=self.last_prompt_tokens)

            def _request_agent(self, client, cfg=CONFIG):
                self._save_memory()
                if not demo:
                    result = super()._request_agent(client, cfg=cfg)
                else:
                    count = sum(m["role"] == "user" for m in self.message)
                    prompt = next(m["content"] for m in reversed(self.message) if m["role"] == "user")
                    needs_tool = self.message[-1]["role"] == "user"
                    if "what can sling do" in prompt.lower():
                        needs_tool = False
                        text = ("Nine tools, context compaction, and request retries in a small Python "
                                "agent. Give me a task and follow each step as it streams here.")
                    elif "beginner" in prompt.lower() or "learn agents" in prompt.lower():
                        needs_tool = False
                        text = ("Start with agent.py, then explore tool/box.py, compact.py, and "
                                "retry_request.py. Try the offline demo first; add an API key when "
                                "you are ready to run real tasks.")
                    else:
                        text = ("I’ll list the agent files. You can approve or deny this tool call."
                                if needs_tool else f"Demo complete. This conversation contains {count} user "
                                "message(s). Expand the tool card to inspect its input and result.")
                    for word in text.split(" "):
                        print(word + " ", end="", flush=True)
                        time.sleep(0.045)
                    print()
                    calls = [{"id": uuid.uuid4().hex, "type": "function", "function": {
                        "name": "run_bash", "arguments": json.dumps({"command": "ls src/sling"})}}]
                    message = ChatCompletionMessage(role="assistant", content=text,
                                                    tool_calls=calls if needs_tool else None)
                    usage = SimpleNamespace(prompt_tokens=128 * count, completion_tokens=48)
                    result = (SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage), None)
                response, _ = result
                usage = response.usage if response is not None else self.last_usage
                if usage is not None:
                    emit("usage", prompt=usage.prompt_tokens, completion=usage.completion_tokens)
                return result

        tools = list(box.TOOLS)
        if demo:
            tools = [replace(t, function=lambda inp: "agent.py  compact.py  config.py  retry_request.py  tool/\n[Offline simulation]")
                     if t.name == "run_bash" else t for t in tools]
        agent = ConnectedAgent(tools)
        agent.session_memory = Path(request["session_path"])
        history = request.get("messages", [])
        agent.message = paired_history(history) if history else list(agent.system)
        agent.last_prompt_tokens = request.get("tokens", 0)
        agent.message.append({"role": "user", "content": request["prompt"]})

        def confirm(call, cfg=CONFIG):
            emit("confirm", id=call.id, name=call.function.name, arguments=call.function.arguments)
            reply = json.loads(sys.stdin.readline() or "{}")
            return reply.get("id") == call.id and reply.get("allow") is True

        executor = executor_for_turn(agent.regis, confirm, request)
        original_execute = box.ToolExecution.execute_tool

        def execute(current, call, cfg=CONFIG):
            if current is executor:
                agent._save_memory()
            started = time.monotonic()
            emit("tool_start", id=call.id, name=call.function.name,
                 arguments=call.function.arguments, nested=current is not executor)
            result = original_execute(current, call, cfg=cfg)
            emit("tool_end", id=call.id, ok=result.ok, tag=result.tag, content=redact(result.content),
                 ms=int((time.monotonic() - started) * 1000))
            if current is executor:
                emit("history", messages=[*agent.message, {"role": "tool", "tool_call_id": call.id,
                     "content": core.CLIP.clip(result.content)}], tokens=agent.last_prompt_tokens)
            return result

        box.ToolExecution.execute_tool = execute
        core.log_tool = lambda *args, **kwargs: None
        with contextlib.redirect_stdout(Output()), contextlib.redirect_stderr(Output()):
            with OpenAI(api_key=CONFIG.api_key, base_url=CONFIG.base_url,
                        max_retries=0, timeout=90) as client:
                agent._save_memory()
                result = agent._run_turn(client, executor)
                agent._save_memory()
                emit("done", result=asdict(result))
    except KeyboardInterrupt:
        emit("error", text="Cancelled before the agent finished starting.")
    except Exception as error:
        emit("error", text=f"{type(error).__name__}: {error}")


class InlinePermission(Static):
    """Permission prompt embedded in the message flow (kama's PermissionSelect):
    cursor-navigable choices plus y/a/n/1/2/3 shortcuts. Dismisses itself with
    the decision, so the feed keeps scrolling instead of a modal covering it."""

    can_focus = True
    BORDER_TITLE = "PERMISSION REQUIRED"

    DEFAULT_CSS = """
    InlinePermission {
        height: auto; padding: 0 2; margin: 0 2 1 2;
        border: round #6edbc5; background: #172433;
    }
    InlinePermission:focus { border: heavy #6edbc5; }
    InlinePermission #perm-content {
        height: auto; max-height: 8; background: #10161f; padding: 0 1;
    }
    """

    CHOICES = (("allow", "Allow once", "y"),
               ("always", "Always allow", "a"),
               ("deny", "Deny", "n"))

    class Decided(Message):
        def __init__(self, widget: "InlinePermission", tool_id: str, decision: str):
            self.widget, self.tool_id, self.decision = widget, tool_id, decision
            super().__init__()

    def __init__(self, tool_id: str, name: str, arguments: str):
        super().__init__()
        self.tool_id, self.tool_name, self.arguments = tool_id, name, arguments
        self.cursor = 0

    def compose(self) -> ComposeResult:
        yield Static(self.tool_name, markup=False, classes="perm-name")
        with VerticalScroll(id="perm-content"):
            yield Static(self.arguments, markup=False)
        yield Static("", id="perm-choices")

    def on_mount(self) -> None:
        self.repaint()
        self.focus()

    def repaint(self) -> None:
        lines = []
        for index, (value, label, key) in enumerate(self.CHOICES):
            if index == self.cursor:
                lines.append(f"[bold cyan]❯ {label}[/bold cyan]  [dim]{key}[/dim]")
            else:
                lines.append(f"  {label}  [dim]{key}[/dim]")
        lines.append("[dim]  ↑↓ move · enter confirm · esc denies[/dim]")
        self.query_one("#perm-choices", Static).update("\n".join(lines))

    def decide(self, value: str) -> None:
        self.app.post_message(self.Decided(self, self.tool_id, value))

    def on_key(self, event: events.Key) -> None:
        key = event.key
        if key in ("up", "k"):
            event.stop(); event.prevent_default()
            self.cursor = (self.cursor - 1) % len(self.CHOICES)
            self.repaint()
        elif key in ("down", "j"):
            event.stop(); event.prevent_default()
            self.cursor = (self.cursor + 1) % len(self.CHOICES)
            self.repaint()
        elif key == "enter":
            event.stop(); event.prevent_default()
            self.decide(self.CHOICES[self.cursor][0])
        elif key == "escape":
            event.stop(); event.prevent_default()
            self.decide("deny")
        elif key in ("y", "1"):
            self.decide("allow")
        elif key in ("a", "2"):
            self.decide("always")
        elif key in ("n", "3"):
            self.decide("deny")


BUILTIN_COMMANDS: list[tuple[str, str]] = [
    ("model", "switch the model (Ctrl+M)"),
    ("new", "start a fresh session (Ctrl+N)"),
    ("sessions", "toggle the session sidebar (F2)"),
    ("trace", "show tool calls (optional limit)"),
    ("help", "list commands and skills"),
    ("quit", "save and quit (Ctrl+Q)"),
]


class SlashCompleteWidget(Static):
    """Popup above the prompt while the user types a slash command:
    live-filtered candidates with keyboard navigation (from KamaClaude)."""

    can_focus = False

    DEFAULT_CSS = """
    SlashCompleteWidget {
        height: auto;
        max-height: 12;
        margin: 0 2;
        padding: 0 1;
        background: #172433;
        border: round #40566d;
    }
    """

    class Selected(Message):
        def __init__(self, name: str):
            self.name = name
            super().__init__()

    def __init__(self, items: list[tuple[str, str]]):
        super().__init__("")
        self._all_items = items
        self._filtered: list[tuple[str, str]] = list(items)
        self._cursor = 0

    def set_query(self, query: str) -> None:
        q = query.lower()
        self._filtered = [(n, d) for n, d in self._all_items if not q or q in n.lower()]
        self._cursor = min(self._cursor, max(0, len(self._filtered) - 1))
        if self.is_attached:
            self._redraw()

    def move_up(self) -> None:
        if self._filtered:
            self._cursor = (self._cursor - 1) % len(self._filtered)
            self._redraw()

    def move_down(self) -> None:
        if self._filtered:
            self._cursor = (self._cursor + 1) % len(self._filtered)
            self._redraw()

    def select_current(self) -> None:
        if self._filtered:
            self.post_message(self.Selected(self._filtered[self._cursor][0]))

    def has_selection(self) -> bool:
        return bool(self._filtered)

    def on_mount(self) -> None:
        self._redraw()

    def _redraw(self) -> None:
        if not self._filtered:
            self.update("[dim]  no matching commands or skills[/dim]")
            return
        lines: list[str] = []
        for index, (name, desc) in enumerate(self._filtered):
            desc_part = f"  [dim]{desc}[/dim]" if desc else ""
            if index == self._cursor:
                lines.append(f"  [bold cyan]❯ /{name}[/bold cyan]{desc_part}")
            else:
                lines.append(f"    [cyan]/{name}[/cyan]{desc_part}")
        lines.append("[dim]  ↑↓ navigate · tab select · enter send · esc dismiss[/dim]")
        self.update("\n".join(lines))


class ToolConfirmation(ModalScreen[bool]):
    BINDINGS = [("escape", "deny", "Deny")]

    def __init__(self, name: str, arguments: str):
        super().__init__()
        self.tool_name, self.arguments = name, arguments

    def compose(self) -> ComposeResult:
        with Vertical(id="approval"):
            yield Label("PERMISSION REQUIRED", id="approval-heading")
            yield Static(self.tool_name, id="approval-tool", markup=False)
            with VerticalScroll(id="approval-content"):
                yield Static(self.arguments, markup=False)
            yield Static("Allow this tool call once?", id="approval-hint")
            with Horizontal(id="approval-buttons"):
                yield Button("Deny · Esc", id="deny")
                yield Button("Allow once", variant="primary", id="allow")

    def on_mount(self) -> None:
        self.query_one("#deny", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "allow")

    def action_deny(self) -> None:
        self.dismiss(False)


class ModelPicker(ModalScreen[str]):
    """Slash-command model list: /model opens this, Esc cancels."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, models: list[str], current: str | None):
        super().__init__()
        self.models, self.current = models, current

    def compose(self) -> ComposeResult:
        with Vertical(id="model-picker"):
            yield Label("SELECT MODEL", id="model-heading")
            if self.models:
                yield OptionList(*[Option(m, id=m) for m in self.models], id="model-list")
            else:
                yield Static("Could not fetch the model list. Check the network,\n"
                             "or set SLING_MODEL and restart.", id="model-error",
                             markup=False)
            yield Static("Enter to select · Esc to cancel", id="model-hint")

    def on_mount(self) -> None:
        if not self.models:
            return
        lst = self.query_one("#model-list", OptionList)
        for index, m in enumerate(self.models):
            if m == self.current:
                lst.highlighted = index
                break

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option.id:
            self.dismiss(str(event.option.id))

    def action_cancel(self) -> None:
        self.dismiss(None)


class ConfirmDelete(ModalScreen[bool]):
    """Confirmation dialog for deleting a session."""

    BINDINGS = [("escape", "cancel", "Cancel"), ("delete", "confirm", "Delete")]

    def __init__(self, title: str):
        super().__init__()
        self.session_title = title

    def compose(self) -> ComposeResult:
        with Vertical(id="approval"):
            yield Label("DELETE SESSION", id="approval-heading")
            yield Static(self.session_title, id="approval-tool", markup=False)
            yield Static("The conversation file will be removed permanently.", id="approval-hint")
            with Horizontal(id="approval-buttons"):
                yield Button("Cancel · Esc", id="deny")
                yield Button("Delete", variant="error", id="allow")

    def on_mount(self) -> None:
        self.query_one("#deny", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "allow")

    def action_confirm(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class SessionList(OptionList):
    """Sidebar session list; Delete deletes the highlighted session."""

    BINDINGS = [Binding("delete", "delete_session", "Delete")]

    def action_delete_session(self) -> None:
        # The delete flow (guard, confirm dialog, disk) lives on the App so it
        # can touch sessions/workers; the widget only forwards the keystroke.
        self.app.action_delete_session()


class PromptInput(Input):
    """Single-line prompt that routes keys to the slash-completion popup when
    one is open; Enter then picks the highlighted candidate instead of
    submitting (adapted from KamaClaude's ChatTextArea for sling's Input)."""

    def on_key(self, event: events.Key) -> None:
        self.app._selection_fill_guard = None
        try:
            popup = self.app.query_one(SlashCompleteWidget)
        except Exception:
            return
        if event.key == "up":
            event.stop(); event.prevent_default()
            popup.move_up()
        elif event.key == "down":
            event.stop(); event.prevent_default()
            popup.move_down()
        elif event.key == "tab":
            event.stop(); event.prevent_default()
            popup.select_current()
        elif event.key == "escape":
            event.stop(); event.prevent_default()
            self.app.dismiss_slash_popup()


class SlingApp(App):
    TITLE = "sling"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("ctrl+n", "new_session", "New"), Binding("f2", "sessions", "Sessions"),
        Binding("ctrl+m", "model_picker", "Model"),
        Binding("ctrl+e", "details", "Tool details", priority=True),
        Binding("ctrl+c", "stop", "Cancel", priority=True),
        Binding("ctrl+q", "quit_cleanly", "Quit", priority=True),
    ]
    CSS = """
    Screen { background: #10161f; color: #d8e2f0; }
    #masthead { height: 6; padding: 0 2; background: #151e2b; border-bottom: solid #29364a; }
    #logo { width: 1fr; height: 4; margin-top: 1; }
    #mode { width: 20; height: 4; content-align: right middle; color: #95a7bd; }
    #body { height: 1fr; }
    #sidebar { width: 26; background: #121b27; border-right: solid #29364a; padding: 1; }
    #sidebar Label { color: #6edbc5; text-style: bold; margin-bottom: 1; }
    #sessions { background: transparent; border: none; height: 1fr; }
    #sessions > .option-list--option-highlighted { background: #263a4c; color: #edfaf7; }
    #main { width: 1fr; }
    #feed { height: 1fr; padding: 1 2; scrollbar-color: #40566d; }
    .message { height: auto; padding: 1 2; margin-bottom: 1; border-left: thick #40566d; }
    .user { background: #1a2938; border-left: thick #6edbc5; }
    .assistant { background: #151e2b; }
    .notice { height: auto; color: #9aacc2; margin: 0 0 1 1; }
    .welcome { height: auto; margin: 2 1; color: #a7b8ce; }
    .tool { height: auto; background: #14232d; margin-bottom: 1; border: round #2c4854; }
    .tool Contents { padding: 0 1 1 1; }
    .tool Static { height: auto; }
    #composer { height: auto; padding: 1 2; background: #151e2b; }
    #prompt { width: 1fr; border: tall #40566d; background: #10161f; }
    #prompt:focus { border: tall #6edbc5; }
    SlashCompleteWidget { margin: 0 2 -1 2; }
    #send, #stop { min-width: 8; width: 9; margin-left: 1; }
    Button { background: #233448; border: none; }
    Button.-primary { background: #285e55; color: #edfaf7; }
    #status { height: 1; padding: 0 2; color: #a7b8ce; background: #1a2635; }
    Footer { background: #121b27; }
    ToolConfirmation { align: center middle; background: #000000 65%; }
    #approval { width: 76; max-width: 95%; height: auto; max-height: 90%;
        padding: 1 2; background: #172433; border: round #6edbc5; }
    #approval-heading { color: #6edbc5; text-style: bold; margin-bottom: 1; }
    #approval-tool { color: #f3d69b; height: auto; margin-bottom: 1; }
    #approval-content { height: auto; max-height: 12; background: #10161f; padding: 1; }
    #approval-hint { height: auto; margin-top: 1; }
    #approval-buttons { height: 3; align-horizontal: right; margin-top: 1; }
    #approval-buttons Button { margin-left: 1; }
    ModelPicker { align: center middle; background: #000000 65%; }
    #model-picker { width: 60; max-width: 90%; height: auto; max-height: 80%;
        padding: 1 2; background: #172433; border: round #6edbc5; }
    #model-heading { color: #6edbc5; text-style: bold; margin-bottom: 1; }
    #model-list { height: 16; background: #10161f; }
    #model-list > .option-list--option-highlighted { background: #263a4c; color: #edfaf7; }
    #model-error { color: #f3d69b; height: auto; margin-bottom: 1; }
    #model-hint { color: #9aacc2; margin-top: 1; }
    """

    def __init__(self, *, demo: bool = False, sessions_dir: Path = STORE):
        super().__init__()
        self.demo, self.sessions_dir = demo, sessions_dir
        self.session: dict = {}
        self.session_path: Path | None = None
        self.paths: dict[str, Path] = {}
        self.proc: asyncio.subprocess.Process | None = None
        self.runner: asyncio.Task | None = None
        self.busy = self.cancelling = self.expanded = False
        self._save_throttle = SaveThrottle()
        self.live_entry: dict | None = None
        self.live_widget: Static | None = None
        self.cards: dict[str, tuple[Collapsible, Static, dict]] = {}
        self.started = 0.0
        self.phase = "READY"
        self.prompt_tokens = self.output_tokens = self.calls = 0
        self.model: str | None = None
        self.model_list: list[str] = []
        self.model_fetch_error: str | None = None
        # tools the user allowed for the whole session (inline 'always')
        self.always_allowed: set[str] = set()
        # guards against the selection fill's Changed event remounting the
        # popup right after the Selected handler removed it
        self._selection_fill_guard: str | None = None

    @property
    def dirty(self) -> bool:
        return self._save_throttle.dirty

    @dirty.setter
    def dirty(self, value: bool) -> None:
        if value:
            self._save_throttle.mark_dirty()
        else:
            self._save_throttle.dirty = False

    # ---- slash completion ---------------------------------------------

    def slash_items(self) -> list[tuple[str, str]]:
        """Candidates for the slash popup: builtin commands + skills."""
        items = list(BUILTIN_COMMANDS)
        try:
            from sling.skills import list_skills
            for skill in list_skills():
                desc = skill.description.splitlines()[0] if skill.description else ""
                if len(desc) > 56:
                    desc = desc[:53] + "..."
                items.append((skill.name, desc))
        except Exception:
            pass
        return items

    def on_input_changed(self, event: Input.Changed) -> None:
        """Show/update/remove the completion popup as the prompt text changes.
        The selection fill sets '/name ' (trailing space), which lands in this
        handler right after on_slash_complete_widget_selected removed the
        popup — the space guard below keeps it from remounting."""
        if event.input.id != "prompt":
            return
        text = event.value.strip()
        if text.startswith("/") and " " not in text and not self.busy:
            query = text[1:]
            if self._selection_fill_guard and event.value == self._selection_fill_guard:
                return
            try:
                popup = self.query_one(SlashCompleteWidget)
                popup.set_query(query)
            except Exception:
                popup = SlashCompleteWidget(self.slash_items())
                popup.set_query(query)
                self.query_one("#main").mount(popup, before="#composer")
                popup.set_query(query)
        else:
            # no slash typed, space present (selection fill or arguments),
            # or a turn is running: the popup does not belong
            self.dismiss_slash_popup()

    def dismiss_slash_popup(self) -> None:
        try:
            self.query_one(SlashCompleteWidget).remove()
        except Exception:
            pass

    def on_slash_complete_widget_selected(self, event: SlashCompleteWidget.Selected) -> None:
        """A candidate was picked: fill the input for confirmation (typing a
        space plus arguments then runs it, Enter runs it as-is)."""
        event.stop()
        name = event.name
        self.dismiss_slash_popup()
        prompt = self.query_one("#prompt", PromptInput)
        self._selection_fill_guard = f"/{name} "
        prompt.value = self._selection_fill_guard
        prompt.cursor_position = len(prompt.value)
        prompt.focus()

    def mount_inline(self, widget: Static, callback) -> None:
        """Mount a widget at the end of the feed and route its decision
        message to the callback (used by InlinePermission)."""
        widget._callback = callback
        feed = self.query_one("#feed", VerticalScroll)
        # mount INTO the feed: mounting on the App puts it on the screen root,
        # where it floats over the composer and status bar instead of scrolling
        # with the messages
        feed.mount(widget)
        feed.scroll_end(animate=False)

    def on_inline_permission_decided(self, event: InlinePermission.Decided) -> None:
        event.stop()
        callback = getattr(event.widget, "_callback", None)
        if callback is not None:
            callback(event)

    def compose(self) -> ComposeResult:
        lines = LOGO.splitlines()
        brand = Text()
        for index, line in enumerate(lines):
            brand.append(line, style="bold #6edbc5")
            brand.append(["   sling", "   SMALL CORE. REAL WORK.",
                          "   A workspace for thinking and building.", ""][index],
                         style="bold #e5edf7" if index == 0 else "#91a6bd")
            if index != 3:
                brand.append("\n")
        with Horizontal(id="masthead"):
            yield Static(brand, id="logo")
            yield Static("OFFLINE DEMO\nno API calls" if self.demo else "LOCAL AGENT\ntool approvals on",
                         id="mode")
        with Horizontal(id="body"):
            with Vertical(id="sidebar"):
                yield Label("SESSIONS")
                yield SessionList(id="sessions")
            with Vertical(id="main"):
                yield VerticalScroll(id="feed")
                with Horizontal(id="composer"):
                    yield PromptInput(placeholder="What would you like to build?",
                                      id="prompt")
                    yield Button("Send", id="send", variant="primary")
                    yield Button("Stop", id="stop", disabled=True)
        yield Static("", id="status")
        yield Footer()

    async def on_mount(self) -> None:
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.refresh_sessions()
        self.default_model = os.environ.get("SLING_MODEL")
        self.model = self.default_model
        self.update_mode()
        self.run_worker(self.fetch_models(), exclusive=True)
        if self.paths:
            await self.load_session(next(iter(self.paths.values())))
        else:
            await self.action_new_session()
        self.set_interval(0.1, self.refresh_live)
        self.set_interval(SAVE_INTERVAL / 4, self._save_session_tick)
        self.fit_layout(self.size.width)
        self.query_one("#prompt", Input).focus()

    def on_resize(self, event) -> None:
        if self.is_mounted:
            self.fit_layout(event.size.width)

    def fit_layout(self, width: int) -> None:
        self.query_one("#sidebar").display = width >= 85
        self.query_one("#mode").display = width >= 75

    async def fetch_models(self) -> None:
        """Pull the live model list from the configured endpoint."""
        try:
            from openai import OpenAI
            from sling.config import CONFIG
        except Exception as error:
            self.model_list = []
            self.model_fetch_error = f"import: {type(error).__name__}: {error}"
            self.update_mode()
            return
        def fetch() -> list[str]:
            with OpenAI(api_key=CONFIG.api_key, base_url=CONFIG.base_url,
                        max_retries=0, timeout=15) as client:
                return sorted(m.id for m in client.models.list().data)
        try:
            self.model_list = await asyncio.get_running_loop().run_in_executor(None, fetch)
            self.model_fetch_error = None
        except Exception as error:
            self.model_list = []
            self.model_fetch_error = f"{type(error).__name__}: {error}"
        self.update_mode()

    def update_mode(self) -> None:
        label = ("OFFLINE DEMO\nno API calls" if self.demo
                 else f"LOCAL AGENT\n{self.model or 'default model'}\ntool approvals on")
        try:
            self.query_one("#mode", Static).update(label)
        except Exception:
            pass

    async def action_model_picker(self) -> None:
        if self.busy:
            self.notify("Cancel the running task before switching models.")
            return
        def on_choice(choice: str | None) -> None:
            if choice:
                self.model = choice
                self.update_mode()
                self.notify(f"Model set to {choice} (applies from the next message).",
                            title="Model switched", severity="information")
        self.push_screen(ModelPicker(self.model_list, self.model), on_choice)

    def _save_session_tick(self) -> None:
        # periodic poll: same throttle policy as the REPL, so a burst of
        # history updates writes at most once per interval
        self.save_session(force=False)

    def save_session(self, force: bool = True) -> None:
        # explicit calls are turn-end / switch / exit flushes and always
        # write; the periodic tick and history updates are throttled
        if self.session_path and self._save_throttle.due(force=force):
            try:
                atomic_json(self.session_path, redact(self.session))
                self._save_throttle.saved()
            except OSError as error:
                self.notify(str(error), title="Session could not be saved", severity="error")

    def refresh_sessions(self) -> None:
        self.paths = {}
        options = []
        for path in sorted(self.sessions_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if (data.get("version") != 1 or bool(data.get("demo")) != self.demo
                        or not isinstance(data.get("messages"), list)
                        or not isinstance(data.get("events"), list)):
                    continue
                self.paths[path.stem] = path
                options.append(Option(Text(data.get("title", "Untitled")[:42]), id=path.stem))
            except (OSError, ValueError, AttributeError):
                continue
        widget = self.query_one("#sessions", OptionList)
        widget.clear_options().add_options(options)
        if self.session_path and self.session_path.stem in self.paths:
            widget.highlighted = list(self.paths).index(self.session_path.stem)

    async def action_new_session(self) -> None:
        if self.busy:
            self.notify("Cancel the running task before changing sessions.")
            return
        self.save_session()
        self.session_path = self.sessions_dir / f"{uuid.uuid4().hex[:12]}.json"
        self.session = {"version": 1, "demo": self.demo, "title": "New conversation",
                        "messages": [], "tokens": 0, "events": []}
        self.always_allowed.clear()
        self._save_throttle.reset()
        self.dirty = True
        self.save_session()
        self.refresh_sessions()
        await self.render_session()

    async def load_session(self, path: Path) -> None:
        if self.busy:
            return
        self.save_session()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data.get("messages"), list) or not isinstance(data.get("events"), list):
                raise ValueError("Invalid session structure")
        except (OSError, ValueError) as error:
            self.notify(str(error), severity="error")
            return
        # files saved by older versions can still hold keys
        self.session_path, self.session = path, redact(data)
        self._save_throttle.reset()
        self.always_allowed.clear()
        self.session["messages"] = paired_history(self.session["messages"])
        self.dirty = self.session != data
        await self.render_session()

    def action_delete_session(self) -> None:
        """Delete the highlighted session from the sidebar (Delete key)."""
        if self.busy:
            self.notify("Cancel the running task before deleting sessions.")
            return
        panel = self.query_one("#sidebar")
        if not panel.display:
            return
        widget = self.query_one("#sessions", OptionList)
        if not widget.options:
            self.notify("No sessions to delete.")
            return
        index = widget.highlighted
        if index is None:
            # Nothing highlighted yet: treat as "the top (most recent) session".
            index = 0
            widget.highlighted = 0
        stem = list(self.paths)[index] if index < len(self.paths) else None
        if stem is None:
            return
        path = self.paths[stem]

        def on_confirm(confirmed: bool | None) -> None:
            if not confirmed:
                return
            try:
                path.unlink(missing_ok=True)
            except OSError as error:
                self.notify(str(error), title="Delete failed", severity="error")
                return
            if self.session_path and self.session_path.resolve() == path.resolve():
                # Deleted the open session: move to the most recent one, or a fresh blank.
                self.session_path, self.session, self.dirty = None, None, False
                remaining = sorted(self.sessions_dir.glob("*.json"),
                                   key=lambda p: p.stat().st_mtime, reverse=True)
                if remaining:
                    self.run_worker(self.load_session(remaining[0]), exclusive=True)
                else:
                    self.run_worker(self.action_new_session(), exclusive=True)
            self.refresh_sessions()
            self.notify(f"Session deleted: {path.stem}")

        dialog_title = stem
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            dialog_title = data.get("title") or stem
        except (OSError, ValueError):
            pass
        self.push_screen(ConfirmDelete(str(dialog_title)), on_confirm)

    async def render_session(self) -> None:
        feed = self.query_one("#feed", VerticalScroll)
        await feed.remove_children()
        self.live_entry = self.live_widget = None
        self.cards.clear()
        self.phase, self.prompt_tokens, self.output_tokens, self.calls = "READY", 0, 0, 0
        if not self.session["events"]:
            await feed.mount(Static("Start with one clear task.\n\n"
                "Read a codebase · investigate a failure · build something small\n\n"
                "Enter to send. Ctrl+N for a new conversation. "
                "Ctrl+M or /model to switch models.\n"
                "Tool calls can be expanded; sensitive tools ask before running.", classes="welcome"))
        for entry in self.session["events"]:
            await self.mount_entry(entry)
        self.refresh_live()
        feed.anchor()

    async def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if not self.busy and event.option.id in self.paths:
            await self.load_session(self.paths[event.option.id])

    async def mount_entry(self, entry: dict) -> Static | None:
        feed = self.query_one("#feed", VerticalScroll)
        if entry["kind"] == "tool":
            detail = Static(self.tool_detail(entry), markup=False)
            status = entry.get("status", "INTERRUPTED")
            card = Collapsible(detail, title=f"{status} · {entry['name']}",
                               collapsed=not self.expanded, classes="tool")
            await feed.mount(card)
            self.cards[entry["id"]] = (card, detail, entry)
            return None
        if entry["kind"] == "assistant":
            widget = MarkdownStreamBlock(entry, "ASSISTANT")
            await feed.mount(widget)
            widget.finalize()   # history entries are complete: render at once
            return widget
        widget = Static(self.message_text(entry), markup=False,
                        classes="notice" if entry["kind"] == "notice" else f"message {entry['kind']}")
        await feed.mount(widget)
        return widget

    @staticmethod
    def message_text(entry: dict) -> Text:
        label = "YOU" if entry["kind"] == "user" else "ASSISTANT"
        text = Text("" if entry["kind"] == "notice" else label + "\n", style="#91a6bd")
        text.append(entry.get("text", "")[-48000:].rstrip(), style="#d8e2f0")
        return text

    @staticmethod
    def tool_title(entry: dict) -> Text:
        """Card title: status colored, plus duration and a short arg preview
        (borrowed from KamaClaude's ToolCallBlock summary line)."""
        status = entry.get("status", "INTERRUPTED")
        if status == "OK":
            status_part = Text("done", style="green")
        elif status == "RUNNING":
            status_part = Text("running", style="yellow")
        else:
            status_part = Text(status.lower(), style="red")
        title = Text(f"{status_part} · {entry['name']}")
        try:
            args = json.loads(entry.get("arguments", "{}"))
            preview = args.get("command") or args.get("file_path") or args.get("pattern") or ""
        except ValueError:
            preview = ""
        preview = " ".join(str(preview).split())
        if preview:
            title.append(f"  {preview[:48]}", style="#91a6bd")
        ms = entry.get("ms")
        if ms is not None:
            title.append(f"  {ms}ms", style="#6a7a8c")
        return title

    @staticmethod
    def tool_detail(entry: dict) -> str:
        return ("ARGUMENTS\n" + entry.get("arguments", "") + "\n\nRESULT\n" +
                entry.get("content", "Waiting for the tool…"))[:24000]

    async def append_entry(self, kind: str, **data) -> Static | None:
        entry = {"kind": kind, **data}
        self.session["events"].append(entry)
        self.dirty = True
        return await self.mount_entry(entry)

    def refresh_live(self) -> None:
        if self.live_widget and self.live_entry:
            if isinstance(self.live_widget, MarkdownStreamBlock):
                self.live_widget.refresh_text()
            else:
                self.live_widget.update(self.message_text(self.live_entry))
        elapsed = f" · {time.monotonic() - self.started:.0f}s" if self.busy else ""
        try:
            status = self.query_one("#status", Static)
        except Exception:
            return  # app already torn down (headless tests, quit mid-turn)
        status.update(
            f"{self.phase}{elapsed}  │  ctx {self.ctx_bar()}  ·  out {self.output_tokens:,}"
            f"  ·  tools {self.calls}  │  {self.session.get('title', '')[:36]}")

    def ctx_bar(self) -> Text:
        """Context usage as a colored 20-cell bar (kama's _render_ctx_bar):
        dim under 70%, yellow under 85%, bold red approaching the limit."""
        limit = 64000
        try:
            from sling.config import CONFIG
            limit = CONFIG.compact_limit
        except Exception:
            pass
        pct = min(self.prompt_tokens / max(limit, 1), 1.0)
        filled = int(pct * 20)
        bar = "█" * filled + "░" * (20 - filled)
        if pct >= 0.85:
            style = "bold red"
        elif pct >= 0.70:
            style = "yellow"
        else:
            style = "#6a7a8c"
        return Text(f"{pct * 100:.0f}% {bar}", style=style)

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        await self.submit_prompt()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "send":
            await self.submit_prompt()
        elif event.button.id == "stop":
            await self.action_stop()

    async def submit_prompt(self) -> None:
        prompt = self.query_one("#prompt", PromptInput)
        text = prompt.value.strip()
        if self.busy or not text:
            return
        if text.startswith("/"):
            self.dismiss_slash_popup()
            await self.run_slash_command(text, prompt)
            return
        prompt.value = ""
        self.busy, self.cancelling, self.started = True, False, time.monotonic()
        self.phase, self.output_tokens, self.calls = "STARTING", 0, 0
        self.live_entry = self.live_widget = None
        self.query_one("#send", Button).disabled = True
        self.query_one("#stop", Button).disabled = False
        self.query_one("#sessions", OptionList).disabled = True
        if not self.session["messages"]:
            self.session["title"] = redact(getattr(self, "_pending_title", None) or text)[:64]
            self._pending_title = None
        if not self.session["events"]:
            await self.query_one("#feed", VerticalScroll).remove_children()
        await self.append_entry("user", text=text)
        self.save_session()
        self.refresh_sessions()
        self.query_one("#feed", VerticalScroll).anchor()
        self._turn_allowed_tools = getattr(self, "_pending_allowed_tools", None)
        self._turn_skill_name = getattr(self, "_pending_skill_name", None)
        self._pending_allowed_tools = None
        self._pending_skill_name = None
        self.runner = asyncio.create_task(self.run_agent(text))

    async def run_slash_command(self, text: str, prompt: PromptInput) -> None:
        """Local slash commands; /skill <name> runs a skill as the next turn."""
        parts = text[1:].split(maxsplit=1)
        name, arguments = (parts[0].lower() if parts else ""), (parts[1] if len(parts) > 1 else "")
        if name in ("model", "m"):
            prompt.value = ""
            await self.action_model_picker()
        elif name == "new":
            prompt.value = ""
            await self.action_new_session()
        elif name == "sessions":
            prompt.value = ""
            self.action_sessions()
        elif name == "quit":
            prompt.value = ""
            await self.action_quit_cleanly()
        elif name == "trace":
            prompt.value = ""
            tools = [entry for entry in self.session["events"] if entry["kind"] == "tool"]
            if arguments.isdecimal() and len(arguments) <= 18 and int(arguments) > 0:
                tools = tools[-int(arguments):]
            rows = []
            for entry in tools:
                status = entry.get("status", "INTERRUPTED")
                if status not in ("OK", "RUNNING", "INTERRUPTED"):
                    status = f"Failed ({status})"
                ms = entry.get("ms")
                duration = f"  {ms}ms" if ms is not None else ""
                rows.append(f"{entry['name']} · {status}{duration}")
            await self.append_entry("notice", text="\n".join(rows) or
                                    "No events recorded in this session yet.")
        elif name == "help":
            prompt.value = ""
            await self.append_entry("notice", text=(
                "Commands: /model /new /sessions /trace [n] /help /quit\n"
                "/resume: select a session with F2 · /skill: use /<skill-name> [arguments]"))
        elif name:
            # everything else is treated as a skill; unknown names fall through
            # to the agent turn, which surfaces a proper "not found" notice
            from sling.skills import resolve_skill
            skill = resolve_skill(name)
            if skill is None:
                prompt.value = ""
                await self.append_entry("notice", text=(
                    f"Unknown command or skill: /{name}. Try /help."))
                return
            prompt.value = ""
            await self.submit_prompt_text(
                render_skill(skill, arguments),
                title=f"/{name} {arguments}".strip(),
                allowed_tools=list(skill.allowed_tools),
                skill_name=skill.name,
            )
        else:
            prompt.value = ""

    async def submit_prompt_text(self, prompt_text: str, title: str | None = None,
                                 allowed_tools: list[str] | None = None,
                                 skill_name: str | None = None) -> None:
        """Submit a synthetic prompt through the normal turn path (used by
        /skill runs so the rendered skill template goes to the worker).
        `title` overrides the auto-title, which would otherwise leak the
        skill template's first 64 chars into the session list.
        `allowed_tools` is that skill's whitelist; empty keeps full access."""
        self._pending_title = title
        self._pending_allowed_tools = allowed_tools
        self._pending_skill_name = skill_name
        prompt = self.query_one("#prompt", PromptInput)
        prompt.value = prompt_text
        await self.submit_prompt()

    async def handle_event(self, event: dict) -> None:
        kind = event.get("kind")
        if kind == "text":
            if not self.live_entry:
                if not event["text"].strip():
                    return
                self.live_widget = await self.append_entry("assistant", text="")
                self.live_entry = self.session["events"][-1]
            self.live_entry["text"] += event["text"]
            self.dirty = True
        elif kind == "history":
            self.session.update(messages=event["messages"], tokens=event.get("tokens", 0))
            self.dirty = True
            # per-tool-call update: throttled like the periodic tick;
            # turn completion / switch / quit still force-flush
            self.save_session(force=False)
        elif kind == "usage":
            self.prompt_tokens = event["prompt"]
            self.output_tokens += event["completion"]
        elif kind == "tool_start":
            self.refresh_live()
            self.live_entry = self.live_widget = None
            self.calls += 1
            self.phase = "TOOL RUNNING"
            await self.append_entry("tool", id=event["id"], name=event["name"],
                                    arguments=event["arguments"], status="RUNNING")
            # refresh the just-mounted card title to the colored "running" form
            last_id = event["id"]
            if last_id in self.cards:
                self.cards[last_id][0].title = self.tool_title(self.cards[last_id][2])
        elif kind == "tool_end" and event["id"] in self.cards:
            card, detail, entry = self.cards[event["id"]]
            entry.update(content=event["content"], status="OK" if event["ok"] else event["tag"].upper())
            entry["ms"] = event.get("ms")
            card.title = self.tool_title(entry)
            detail.update(self.tool_detail(entry))
            self.dirty, self.phase = True, "THINKING"
        elif kind == "confirm":
            self.phase = "AWAITING APPROVAL"
            approved = False
            decision = "deny"
            if not self.cancelling:
                # skip the prompt entirely when the user already allowed this
                # tool for the whole session (the inline 'always' choice)
                if event["name"] in self.always_allowed:
                    decision = "allow"
                else:
                    answer = asyncio.get_running_loop().create_future()
                    prompt = InlinePermission(event["id"], event["name"], event["arguments"])

                    def on_decided(decided: InlinePermission.Decided) -> None:
                        if not answer.done():
                            # resolve with the decision string ('allow' /
                            # 'always' / 'deny'), not the message object: the
                            # caller below compares it against those literals
                            answer.set_result(decided.decision)

                    self.mount_inline(prompt, on_decided)
                    decision = await answer
                    prompt.remove()
                approved = decision in ("allow", "always")
                if decision == "always":
                    self.always_allowed.add(event["name"])
            if self.proc and self.proc.stdin and not self.proc.stdin.is_closing():
                self.proc.stdin.write((json.dumps({"id": event["id"],
                                      "allow": bool(approved and not self.cancelling)}) + "\n").encode())
                await self.proc.stdin.drain()
            self.phase = "THINKING"
        elif kind == "done":
            result = event["result"]
            self.phase = result["outcome"].upper()
            # the streamed assistant text is complete: render it as Markdown
            if isinstance(self.live_widget, MarkdownStreamBlock):
                self.live_widget.finalize()
                self.live_widget = None
            if result.get("err"):
                await self.append_entry("notice", text=result["err"])
        elif kind == "error":
            self.phase = "ERROR"
            await self.append_entry("notice", text=event["text"])

    async def run_agent(self, prompt: str) -> None:
        try:
            # SLING_TUI_PYTHON lets embedders pin the worker interpreter (the
            # ephemeral `uv run --script` env has no sling installed)
            worker_python = os.environ.get("SLING_TUI_PYTHON") or sys.executable
            self.proc = await asyncio.create_subprocess_exec(
                worker_python, "-u", "-m", "sling.tui", "--worker",
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, cwd=ROOT, start_new_session=True,
                limit=64 * 1024 * 1024)
            payload = {"prompt": prompt, "messages": self.session["messages"],
                       "tokens": self.session.get("tokens", 0), "demo": self.demo,
                       "session_path": str(self.session_path)}
            allowed_tools = getattr(self, "_turn_allowed_tools", None)
            skill_name = getattr(self, "_turn_skill_name", None)
            self._turn_allowed_tools = None
            self._turn_skill_name = None
            if allowed_tools:
                payload["allowed_tools"] = list(allowed_tools)
            if skill_name:
                payload["skill_name"] = skill_name
            if self.model:
                payload["model"] = self.model
            self.proc.stdin.write((json.dumps(payload) + "\n").encode())
            await self.proc.stdin.drain()
            self.phase = "THINKING"
            if self.cancelling:
                kill_process_tree(self.proc.pid, signal.SIGINT)
            async for line in self.proc.stdout:
                if not self.is_mounted:
                    break
                try:
                    event = json.loads(line)
                except ValueError:
                    if self.is_mounted:
                        await self.append_entry("notice", text=line.decode(errors="replace").strip())
                else:
                    await self.handle_event(event)
            code = await self.proc.wait()
            if code and not self.cancelling:
                self.phase = "ERROR"
                await self.append_entry("notice", text=f"Agent process exited with code {code}.")
        except Exception as error:
            self.phase = "ERROR"
            if self.is_mounted:
                await self.append_entry("notice", text=f"{type(error).__name__}: {error}")
                # keep the message loop alive so the finally-block can still run
                await asyncio.sleep(0)
        finally:
            if self.proc and self.proc.returncode is None:
                kill_process_tree(self.proc.pid)
                await self.proc.wait()
            self.refresh_live()
            if self.cancelling:
                self.phase = "CANCELLED"
                if self.is_mounted:
                    await self.append_entry("notice", text="Task cancelled. Completed file changes remain.")
            for card, detail, entry in self.cards.values():
                if entry.get("status") == "RUNNING":
                    entry.update(status="INTERRUPTED", content="No final tool result was received.")
                    card.title = f"INTERRUPTED · {entry['name']}"
                    detail.update(self.tool_detail(entry))
            self.session["messages"] = paired_history(self.session["messages"])
            self.busy, self.proc, self.dirty = False, None, True
            if not self.is_mounted:
                # app torn down while the turn ran (headless tests, quit
                # mid-turn): the widgets below no longer exist
                self.save_session()
                return
            self.query_one("#send", Button).disabled = False
            self.query_one("#stop", Button).disabled = True
            self.query_one("#sessions", OptionList).disabled = False
            self.save_session()
            self.refresh_sessions()
            self.refresh_live()
            self.query_one("#prompt", Input).focus()

    async def action_stop(self) -> None:
        if not self.busy or self.cancelling:
            return
        self.cancelling, self.phase = True, "CANCELLING"
        with contextlib.suppress(Exception):
            if isinstance(self.screen, ToolConfirmation):
                self.screen.dismiss(False)
        proc = self.proc
        if not proc:
            return
        if IS_WINDOWS:
            kill_process_tree(proc.pid)
            await asyncio.wait_for(proc.wait(), timeout=6)
        else:
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, sig)
                try:
                    await asyncio.wait_for(proc.wait(), timeout=6 if sig == signal.SIGINT else 0.7)
                    break
                except asyncio.TimeoutError:
                    continue
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)

    def action_sessions(self) -> None:
        panel = self.query_one("#sidebar")
        panel.display = not panel.display
        if panel.display:
            self.query_one("#sessions", OptionList).focus()

    def action_details(self) -> None:
        self.expanded = not self.expanded
        for card, _, _ in self.cards.values():
            card.collapsed = not self.expanded

    async def action_quit_cleanly(self) -> None:
        await self.action_stop()
        if self.runner and not self.runner.done():
            await self.runner
        self.save_session()
        self.exit()

    async def on_unmount(self) -> None:
        await self.action_stop()
        if self.runner and not self.runner.done():
            with contextlib.suppress(Exception):
                await self.runner
        self.save_session()


def main() -> None:
    parser = argparse.ArgumentParser(description="sling TUI — a workspace for thinking and building.")
    parser.add_argument("--demo", action="store_true", help="Try the interface without an API key or model calls")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        agent_worker()
    else:
        from dotenv import load_dotenv
        from sling.credentials import apply_credentials
        # sling login credentials first, so they sit above the project .env
        # (load_dotenv never overrides variables that are already set)
        apply_credentials()
        # Workspace .env first (project-specific keys), then the package's own
        # env resolution (find_dotenv in sling.config) as fallback.
        load_dotenv(ROOT / ".env")
        SlingApp(demo=args.demo).run()


if __name__ == "__main__":
    main()
