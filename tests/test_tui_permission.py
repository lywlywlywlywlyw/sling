# -*- coding: utf-8 -*-
"""TUI tests for the inline permission card (offline, pilot-driven).

Run: uv run --locked pytest tests/test_tui_permission.py -q
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")
os.environ["SLING_PROVIDER"] = "deepseek"
os.environ["SLING_BASE_URL"] = "https://api.deepseek.com"
os.environ["SLING_MODEL"] = "deepseek-v4-flash"

import sling.config  # noqa: F401,E402
from sling.tui import InlinePermission, SlingApp  # noqa: E402

pytest.importorskip("textual")


class FakeStdin:
    def __init__(self):
        self.buf = b""

    def write(self, data):
        self.buf += data

    def is_closing(self):
        return False

    async def drain(self):
        pass


class FakeProc:
    def __init__(self):
        self.stdin = FakeStdin()


def _run(coro):
    async def runner():
        app = SlingApp(sessions_dir=Path(tempfile.gettempdir()) / "sling-tui-perm-tests")
        async with app.run_test(size=(120, 40)) as pilot:
            await coro(app, pilot)
    asyncio.run(runner())


def test_inline_card_is_mounted_inside_the_feed():
    async def body(app, pilot):
        card = InlinePermission("tid", "run_bash", '{"command": "python x.py"}')
        app.mount_inline(card, lambda e: None)
        await pilot.pause(0.2)
        feed = app.query_one("#feed")
        assert card in feed.children
    _run(body)


def test_inline_card_renders_choice_list():
    async def body(app, pilot):
        card = InlinePermission("tid", "run_bash", '{"command": "python x.py"}')
        app.mount_inline(card, lambda e: None)
        await pilot.pause(0.2)
        visual = str(card.query_one("#perm-choices")._Static__visual)
        assert "Allow once" in visual
        assert "Always allow" in visual
        assert "Deny" in visual
    _run(body)


def test_allow_decision_reaches_worker_stdin():
    async def body(app, pilot):
        app.proc = FakeProc()
        task = asyncio.create_task(app.handle_event(
            {"kind": "confirm", "id": "c1", "name": "run_bash", "arguments": "{}"}))
        await pilot.pause(0.2)
        card = next(iter(app.query(InlinePermission)), None)
        assert card is not None
        card.decide("allow")
        await pilot.pause(0.2)
        assert task.done()
        assert b'"allow": true' in app.proc.stdin.buf
    _run(body)


def test_always_decision_records_session_allowlist():
    async def body(app, pilot):
        app.proc = FakeProc()
        task = asyncio.create_task(app.handle_event(
            {"kind": "confirm", "id": "c1", "name": "run_bash", "arguments": "{}"}))
        await pilot.pause(0.2)
        card = next(iter(app.query(InlinePermission)), None)
        assert card is not None
        card.decide("always")
        await pilot.pause(0.2)
        assert task.done()
        assert "run_bash" in app.always_allowed
        assert b'"allow": true' in app.proc.stdin.buf
    _run(body)


def test_deny_decision_reaches_worker_as_false():
    async def body(app, pilot):
        app.proc = FakeProc()
        task = asyncio.create_task(app.handle_event(
            {"kind": "confirm", "id": "c1", "name": "run_bash", "arguments": "{}"}))
        await pilot.pause(0.2)
        card = next(iter(app.query(InlinePermission)), None)
        card.decide("deny")
        await pilot.pause(0.2)
        assert task.done()
        assert b'"allow": false' in app.proc.stdin.buf
        assert "run_bash" not in app.always_allowed
    _run(body)


def test_second_confirm_for_always_allowed_tool_skips_card():
    async def body(app, pilot):
        app.proc = FakeProc()
        app.always_allowed.add("run_bash")
        task = asyncio.create_task(app.handle_event(
            {"kind": "confirm", "id": "c2", "name": "run_bash", "arguments": "{}"}))
        await pilot.pause(0.2)
        assert not list(app.query(InlinePermission))
        assert task.done()
        assert b'"allow": true' in app.proc.stdin.buf
    _run(body)


@pytest.mark.parametrize("switch", ["new", "load"])
def test_always_allow_ends_with_the_session(switch):
    """Regression: an "always" grant used to survive a session switch, so the
    next session ran the tool without showing the card."""
    async def body(app, pilot):
        app.proc = FakeProc()
        confirm = {"kind": "confirm", "id": "c1", "name": "run_bash", "arguments": "{}"}
        previous = app.session_path
        await app.action_new_session()
        task = asyncio.create_task(app.handle_event(confirm))
        await pilot.pause(0.2)
        app.query_one(InlinePermission).decide("always")
        await pilot.pause(0.2)
        assert task.done()
        assert "run_bash" in app.always_allowed

        if switch == "new":
            await app.action_new_session()
        else:
            await app.load_session(previous)
            assert app.session_path == previous

        task = asyncio.create_task(app.handle_event(confirm))
        await pilot.pause(0.2)
        cards = list(app.query(InlinePermission))
        assert cards, "the new session must ask again"
        cards[0].decide("deny")
        await pilot.pause(0.2)
        assert task.done()
    _run(body)
