# -*- coding: utf-8 -*-
"""Headless TUI tests: slash-completion popup and slash-command routing.

These drive SlingApp through textual's run_test pilot — no network needed
(command routing is local; the agent turn itself is only started for plain
text, and these tests never submit plain text).

Run: uv run --locked pytest tests/test_tui_slash.py -q
"""
import asyncio
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")
os.environ["SLING_PROVIDER"] = "deepseek"
os.environ["SLING_BASE_URL"] = "https://api.deepseek.com"
os.environ["SLING_MODEL"] = "deepseek-v4-flash"

os.environ.setdefault("SLING_WORK_SPACE", str(ROOT))

import sling.config  # noqa: F401,E402  (triggers the workspace .env load)
from sling.tui import PromptInput, SlingApp, SlashCompleteWidget  # noqa: E402

pytest.importorskip("textual")


def _run(coro, sessions_dir=None):
    """Run a coroutine that drives SlingApp headlessly through the pilot."""
    async def runner():
        app = SlingApp(sessions_dir=sessions_dir or Path(__import__("tempfile").gettempdir()) / "sling-tui-tests")
        async with app.run_test(size=(120, 40)) as pilot:
            await coro(app, pilot)
    return asyncio.run(runner())


def _prompt(app) -> PromptInput:
    return app.query_one("#prompt", PromptInput)


async def _mount_popup(app, pilot, text: str = "/") -> SlashCompleteWidget:
    prompt = _prompt(app)
    prompt.value = text
    await pilot.pause(0.2)
    return app.query_one(SlashCompleteWidget)


def test_popup_mounts_on_slash():
    async def body(app, pilot):
        popup = await _mount_popup(app, pilot)
        assert popup.has_selection()
    _run(body)


def test_popup_filters_candidates():
    async def body(app, pilot):
        popup = await _mount_popup(app, pilot, "/rev")
        names = [n for n, _ in popup._filtered]
        assert "review" in names
        assert "model" not in names
    _run(body)


def test_popup_empty_state_on_no_match():
    async def body(app, pilot):
        popup = await _mount_popup(app, pilot, "/zzz")
        assert not popup.has_selection()
    _run(body)


def test_popup_keyboard_navigation_and_tab_fill():
    async def body(app, pilot):
        prompt = _prompt(app)
        await _mount_popup(app, pilot)
        await pilot.press("down", "up", "tab")
        await pilot.pause(0.3)
        # the first candidate after the round-trip is 'model'
        assert prompt.value == "/model "
        # the popup must not re-mount from the fill's Changed event
        assert not list(app.query(SlashCompleteWidget))
    _run(body)


def test_popup_escape_dismisses():
    async def body(app, pilot):
        await _mount_popup(app, pilot)
        await pilot.press("escape")
        await pilot.pause(0.2)
        assert not list(app.query(SlashCompleteWidget))
    _run(body)


def test_no_popup_for_plain_text():
    async def body(app, pilot):
        prompt = _prompt(app)
        prompt.value = "hello world"
        await pilot.pause(0.2)
        assert not list(app.query(SlashCompleteWidget))
    _run(body)


def test_popup_closes_once_arguments_are_typed():
    async def body(app, pilot):
        prompt = _prompt(app)
        prompt.value = "/review src"
        await pilot.pause(0.2)
        assert not list(app.query(SlashCompleteWidget))
    _run(body)


def test_slash_items_include_builtin_commands_and_skills(tmp_path):
    app = SlingApp(sessions_dir=tmp_path / "sessions")
    items = dict(app.slash_items())
    for command in ("model", "new", "sessions", "help", "quit"):
        assert command in items
    # builtin skills from the packaged directory are listed too
    assert "review" in items and "summarize" in items


def test_popup_first_candidate_is_model():
    popup = SlashCompleteWidget(SlingApp(sessions_dir=Path(__import__("tempfile").gettempdir())
                                         / "sling-tui-tests").slash_items())
    popup.set_query("")
    assert popup._filtered[0][0] == "model"


def test_submit_routes_slash_command_without_api_call():
    """/help must be handled locally: no worker, no busy state."""
    async def body(app, pilot):
        prompt = _prompt(app)
        prompt.value = "/help"
        await pilot.press("enter")
        await pilot.pause(0.3)
        assert not app.busy
        notices = [e["text"] for e in app.session["events"] if e["kind"] == "notice"]
        assert any("Commands:" in n for n in notices)
    _run(body)


def test_unknown_command_shows_notice_and_stays_idle():
    async def body(app, pilot):
        prompt = _prompt(app)
        prompt.value = "/boguscmd"
        await pilot.press("enter")
        await pilot.pause(0.3)
        assert not app.busy
        notices = [e["text"] for e in app.session["events"] if e["kind"] == "notice"]
        assert any("Unknown command or skill" in n for n in notices)
    _run(body)


def test_skill_run_forwards_allowed_tools_to_the_worker():
    """The TUI skill turn must hand the skill whitelist to the worker."""
    async def body(app, pilot):
        seen = {}

        async def fake_agent(self, _prompt_text):
            seen["allowed_tools"] = getattr(self, "_turn_allowed_tools", None)
            seen["skill_name"] = getattr(self, "_turn_skill_name", None)

        import sling.tui as tui_mod
        monkey_run = tui_mod.SlingApp.run_agent
        tui_mod.SlingApp.run_agent = fake_agent
        try:
            prompt = _prompt(app)
            prompt.value = "/review README.md"
            await pilot.press("enter")
            await pilot.pause(0.3)
            assert seen["skill_name"] == "review"
            assert seen["allowed_tools"] == ["read_file", "glob_file", "grep_file"]
        finally:
            tui_mod.SlingApp.run_agent = monkey_run
    _run(body)


def test_tui_worker_executor_enforces_skill_whitelist():
    """The worker builds its ToolExecution from the skill payload."""
    from sling.tool.box import TOOLS
    from sling.tui import executor_for_turn

    regis = {t.name: t for t in TOOLS}
    restricted = executor_for_turn(regis, lambda *a, **k: True, {
        "allowed_tools": ["read_file", "grep_file"],
        "skill_name": "review",
    })
    assert set(restricted.regis) == {"read_file", "grep_file"}
    blocked = restricted.execute_tool(type("C", (), {
        "function": type("F", (), {"name": "run_bash", "arguments": "{}"})()
    })())
    assert not blocked.ok
    assert blocked.content == "[denied]: skill 'review' only allows: read_file, grep_file"

    full = executor_for_turn(regis, lambda *a, **k: True, {})
    assert set(full.regis) == set(regis)
    empty = executor_for_turn(regis, lambda *a, **k: True, {"allowed_tools": []})
    assert set(empty.regis) == set(regis)


def test_skill_run_titles_session_with_invocation_not_template():
    """Regression: running /review used to leak the skill template's first 64
    chars into the session title; it must record '/review <args>' instead."""
    async def body(app, pilot):
        prompt = _prompt(app)
        prompt.value = "/review README.md"
        # block the real worker: the turn starts, titles, we assert, then stop
        async def fake_agent(self, _prompt_text):
            app.runner = asyncio.get_running_loop().create_task(asyncio.sleep(30))
        import sling.tui as tui_mod
        monkey_run = tui_mod.SlingApp.run_agent
        tui_mod.SlingApp.run_agent = fake_agent
        try:
            await pilot.press("enter")
            await pilot.pause(0.3)
            assert app.busy
            assert app.session["title"] == "/review README.md"
        finally:
            tui_mod.SlingApp.run_agent = monkey_run
            if app.runner:
                app.runner.cancel()
    _run(body)


def test_trace_replays_recent_tools(tmp_path):
    async def body(app, pilot):
        prompt = _prompt(app)
        await app.run_slash_command("/trace", prompt)
        assert "No events" in app.session["events"][-1]["text"]
        for i in range(6):
            await app.handle_event(dict(kind="tool_start", id=str(i), name=f"tool{i}", arguments="{}"))
            await app.handle_event(dict(kind="tool_end", id=str(i), ok=i != 5,
                                        tag="error", content="", ms=i))
        await app.run_slash_command("/trace 5", prompt)
        rows = app.session["events"][-1]["text"].splitlines()
        assert len(rows) == 5
        assert "tool1" in rows[0] and "OK" in rows[0] and "1ms" in rows[0]
        assert "tool5" in rows[-1] and "Failed" in rows[-1] and "5ms" in rows[-1]
        assert not app.busy
    _run(body, tmp_path)


def test_help_matches_repl(tmp_path, monkeypatch, capsys):
    import re
    from sling.agent import SlingAgent
    from sling.config import build_config
    from sling.tool.box import TOOLS

    monkeypatch.setenv("SLING_WORK_SPACE", str(tmp_path))
    cfg = build_config()
    SlingAgent(TOOLS, cfg=cfg)._handle_slash("/help", client=None, cfg=cfg)
    commands = set(re.findall(r"(?<!\w)/[a-z]+", capsys.readouterr().out))

    async def body(app, pilot):
        await app.run_slash_command("/help", _prompt(app))
        notice = app.session["events"][-1]["text"]
        assert set(re.findall(r"(?<!\w)/[a-z]+", notice)) == commands
    _run(body)
