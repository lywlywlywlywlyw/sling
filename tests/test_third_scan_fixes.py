# -*- coding: utf-8 -*-
"""Regression tests for the third deep-scan fix pass (CLI-facing).

Covers: EOF-safe interactive prompts (the continue-previous-session prompt in
agent.py and the permission prompt in box.py used to raise a bare traceback
when stdin was closed), /resume now restoring the execution trace,
/model carrying the CLI color flag over, and the run_bash truncation
notice punctuation. All offline, all mocked.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")
os.environ["SLING_PROVIDER"] = "deepseek"
os.environ["SLING_BASE_URL"] = "https://api.deepseek.com"
os.environ["SLING_MODEL"] = "deepseek-v4-flash"

import builtins  # noqa: E402
import json  # noqa: E402
import types  # noqa: E402

from sling.config import build_config  # noqa: E402

CFG = build_config()


# ---------------------------------------------------------------- EOF safety
def test_load_memory_eof_declines_and_starts_fresh(tmp_path, monkeypatch):
    """A closed stdin at the continue-prompt must decline gracefully, not
    crash with EOFError."""
    from sling.agent import SlingAgent
    from sling.tool.box import TOOLS

    monkeypatch.setattr(builtins, "input", lambda *a, **k: (_ for _ in ()).throw(EOFError()))
    cfg = build_config()
    object.__setattr__(cfg, "work_space", tmp_path)
    agent = SlingAgent(TOOLS, cfg = cfg)
    # pretend a legacy session file exists
    session = tmp_path / "old-session.json"
    session.write_text(json.dumps({"version": 1, "title": "t", "messages": [],
                                   "tokens": 0, "events": []}), encoding = "utf-8")
    monkeypatch.setattr(type(agent), "_fresh_session_path",
                        lambda self, cfg = None: tmp_path / "new-session.json")
    messages = agent._load_memory(cfg = cfg)
    # decline path: fresh system messages kept, no crash
    assert messages == agent.message


def test_load_memory_keyboard_interrupt_declines(tmp_path, monkeypatch):
    """Ctrl+C at the continue-prompt also declines instead of propagating."""
    from sling.agent import SlingAgent
    from sling.tool.box import TOOLS

    def raise_interrupt(*a, **k):
        raise KeyboardInterrupt()
    monkeypatch.setattr(builtins, "input", raise_interrupt)
    cfg = build_config()
    object.__setattr__(cfg, "work_space", tmp_path)
    agent = SlingAgent(TOOLS, cfg = cfg)
    monkeypatch.setattr(type(agent), "_fresh_session_path",
                        lambda self, cfg = None: tmp_path / "new-session.json")
    agent._load_memory(cfg = cfg)  # must not raise


def test_ask_human_eof_denies(monkeypatch):
    """The permission prompt with closed stdin denies quietly, no traceback."""
    from sling.tool.box import _ask_human

    monkeypatch.setattr(builtins, "input", lambda *a, **k: (_ for _ in ()).throw(EOFError()))
    call = types.SimpleNamespace(
        function = types.SimpleNamespace(name = "run_bash", arguments = '{"command": "echo hi"}'))
    assert _ask_human(call, cfg = CFG) is False


def test_ask_human_eof_denies_without_executor(monkeypatch):
    """Same denial on the executor-less call path."""
    from sling.tool.box import _ask_human

    monkeypatch.setattr(builtins, "input", lambda *a, **k: (_ for _ in ()).throw(EOFError()))
    call = types.SimpleNamespace(
        function = types.SimpleNamespace(name = "run_bash", arguments = "not-json"))
    assert _ask_human(call, cfg = CFG, executor = None) is False


# ------------------------------------------------------------------- resume
def test_resume_session_restores_events(tmp_path):
    """/resume must load the session's events, or /trace shows a foreign
    (previous session's) history."""
    from sling.agent import SlingAgent
    from sling.tool.box import TOOLS

    cfg = build_config()
    object.__setattr__(cfg, "work_space", tmp_path)
    agent = SlingAgent(TOOLS, cfg = cfg)
    agent.events = [{"ts": 1.0, "kind": "compact"}]  # stale history from earlier

    store = tmp_path / "s.json"
    store.write_text(json.dumps({
        "version": 1, "title": "t", "tokens": 42,
        "messages": [{"role": "user", "content": "hi"}],
        "events": [{"ts": 2.0, "kind": "tool_call", "tool": "read_file"}],
    }), encoding = "utf-8")
    assert agent._resume_session(store, cfg = cfg) is True
    assert agent.events == [{"ts": 2.0, "kind": "tool_call", "tool": "read_file"}]
    assert agent.last_prompt_tokens == 42


def test_resume_session_without_events_clears_trace(tmp_path):
    """A session file with no events array must not keep the old trace."""
    from sling.agent import SlingAgent
    from sling.tool.box import TOOLS

    cfg = build_config()
    object.__setattr__(cfg, "work_space", tmp_path)
    agent = SlingAgent(TOOLS, cfg = cfg)
    agent.events = [{"ts": 1.0, "kind": "compact"}]

    store = tmp_path / "s.json"
    store.write_text(json.dumps({
        "version": 1, "title": "t", "tokens": 0,
        "messages": [{"role": "user", "content": "hi"}],
    }), encoding = "utf-8")
    agent._resume_session(store, cfg = cfg)
    assert agent.events == []


# ------------------------------------------------------------------- model
def test_switch_model_carries_color_flag(tmp_path, monkeypatch):
    """/model must carry the --color / --no-color instance flag over, or the
    color choice silently reverts after a switch."""
    from sling.agent import SlingAgent
    from sling.tool.box import TOOLS

    cfg = build_config()
    object.__setattr__(cfg, "work_space", tmp_path)
    object.__setattr__(cfg, "color", False)  # user ran sling --no-color
    agent = SlingAgent(TOOLS, cfg = cfg)

    class FakeModels:
        class data:  # noqa: N801
            id = "m1"
    class FakeClient:
        def __init__(self, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        class models:  # noqa: N801
            @staticmethod
            def list():
                return types.SimpleNamespace(data = [])
    import openai
    monkeypatch.setattr(openai, "OpenAI", FakeClient)

    new_cfg = agent._switch_model("deepseek-v4-flash", cfg = cfg)
    assert object.__getattribute__(new_cfg, "color") is False


# -------------------------------------------------------------------- text
def test_bash_truncation_notice_no_double_comma():
    """The run_bash truncation hint had ', ,' in the middle."""
    source = (ROOT / "src" / "sling" / "tool" / "box.py").read_text(encoding="utf-8")
    assert ", , Narrow" not in source
    assert ". Narrow the command" in source


def test_timeout_notice_is_colored():
    """The wall-budget timeout notice now uses the warn color like every
    other runtime notice."""
    source = (ROOT / "src" / "sling" / "agent.py").read_text(encoding="utf-8")
    assert "print(C.warn('[timeout]: agent run out of the time in the task'))" in source
