# -*- coding: utf-8 -*-
"""Tests for CLI session management: /sessions, /resume, /new (offline).

Run: uv run --locked pytest tests/test_sessions.py -q
"""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")
os.environ["SLING_PROVIDER"] = "deepseek"
os.environ["SLING_BASE_URL"] = "https://api.deepseek.com"
os.environ["SLING_MODEL"] = "deepseek-v4-flash"

import sling.config  # noqa: F401
from sling.agent import SlingAgent  # noqa: E402
from sling.config import build_config, rebind_config  # noqa: E402
from sling.tool.box import TOOLS, ToolExecution, _ask_human  # noqa: E402


def make_session(path: Path, title: str, user_msg: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "version": 1, "demo": False, "title": title, "tokens": 42,
        "messages": [{"role": "user", "content": user_msg}],
        "events": [],
    }, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture()
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("SLING_WORK_SPACE", str(tmp_path))
    monkeypatch.setenv("SLING_SESSIONS_DIR", str(tmp_path / "sessions"))
    cfg = build_config()
    monkeypatch.setattr("sling.agent.CONFIG", cfg, raising=False)
    a = SlingAgent(TOOLS, cfg=cfg)
    yield a, cfg, tmp_path
    rebind_config(cli_model="deepseek-v4-flash", cli_provider="deepseek")


def test_list_sessions_marks_current(agent, capsys):
    a, cfg, tmp = agent
    s1 = make_session(tmp / "sessions" / "aaa.json", "First chat", "hi")
    s2 = make_session(tmp / "sessions" / "bbb.json", "Second chat", "hello")
    a.session_memory = s1
    assert a._handle_slash("/sessions", client=None, cfg=cfg) is True
    out = capsys.readouterr().out
    assert "First chat" in out and "Second chat" in out
    assert "->" in out  # current session is marked


def test_resume_by_number_swaps_history(agent, capsys):
    a, cfg, tmp = agent
    s1 = make_session(tmp / "sessions" / "aaa.json", "First", "old business")
    s2 = make_session(tmp / "sessions" / "bbb.json", "Second", "new business")
    a.session_memory = s1
    a.message = [{"role": "system", "content": "sys"},
                 {"role": "user", "content": "old business"}]
    # resolve the number from the actual mtime order the command will use
    ordered = a._list_sessions(cfg=cfg)
    target = 2 if ordered[1] == s2 else 1
    assert a._handle_slash(f"/resume {target}", client=None, cfg=cfg) is True
    assert a.session_memory == s2
    assert a.message == [{"role": "user", "content": "new business"}]
    assert a.last_prompt_tokens == 42


def test_resume_out_of_range_is_safe(agent, capsys):
    a, cfg, tmp = agent
    make_session(tmp / "sessions" / "aaa.json", "Only", "hi")
    before = a.session_memory
    assert a._handle_slash("/resume 9", client=None, cfg=cfg) is True
    assert a.session_memory == before  # unchanged
    assert "range" in capsys.readouterr().out.lower() or "超出范围" in capsys.readouterr().out


def test_resume_empty_cancels(agent, capsys, monkeypatch):
    a, cfg, tmp = agent
    make_session(tmp / "sessions" / "aaa.json", "Only", "hi")
    before = a.session_memory
    import builtins
    monkeypatch.setattr(builtins, "input", lambda *a, **k: "")
    assert a._handle_slash("/resume", client=None, cfg=cfg) is True
    assert a.session_memory == before


def test_resume_without_sessions_is_safe(agent, capsys):
    a, cfg, tmp = agent
    assert a._handle_slash("/resume 1", client=None, cfg=cfg) is True
    assert "No sessions" in capsys.readouterr().out or "还没有" in capsys.readouterr().out


def test_new_creates_file_in_shared_store(agent, capsys):
    a, cfg, tmp = agent
    a.message.append({"role": "user", "content": "name me"})
    assert a._handle_slash("/new", client=None, cfg=cfg) is True
    store = tmp / "sessions"
    files = list(store.glob("*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert data["version"] == 1


def test_new_does_not_materialize_until_real_save(agent, capsys):
    """Regression: /new used to write an empty session file immediately, so
    abandoning it (via /resume or quit) left junk in the shared store."""
    a, cfg, tmp = agent
    make_session(tmp / "sessions" / "old.json", "Old", "kept")
    assert a._handle_slash("/new", client=None, cfg=cfg) is True
    assert a.session_memory not in (tmp / "sessions" / "old.json",)
    # no real user message yet -> nothing on disk for the fresh session
    fresh = a.session_memory
    assert not fresh.exists()
    # quitting without talking leaves the store untouched
    a._save_memory(quiet=True)
    assert not fresh.exists()
    assert [p.name for p in (tmp / "sessions").glob("*.json")] == ["old.json"]
    # a real message materializes it
    a.message.append({"role": "user", "content": "now I exist"})
    a._save_memory(quiet=True)
    assert fresh.exists()


@pytest.mark.parametrize("command", ["/new", "/resume 1"])
def test_always_grant_ends_with_the_session(agent, monkeypatch, command):
    """Regression: "always" means this session, but the grant used to survive
    /new and /resume."""
    a, cfg, tmp = agent
    make_session(tmp / "sessions" / "old.json", "Old", "hi")
    executor = ToolExecution(a.regis, _ask_human, cfg=cfg)
    executor.session_always_allow = a.session_always_allow
    call = SimpleNamespace(function=SimpleNamespace(name="run_bash", arguments="{}"))
    monkeypatch.setattr("builtins.input", lambda *_: "always")
    assert _ask_human(call, cfg=cfg, executor=executor) is True
    assert a.session_always_allow == {"run_bash"}
    assert a._handle_slash(command, client=None, cfg=cfg) is True
    assert a.session_always_allow == set()


def test_save_writes_store_format_tui_can_read(agent, tmp_path):
    a, cfg, tmp = agent
    a.session_memory = tmp / "sessions" / "x.json"
    a.message = [{"role": "system", "content": "s"},
                 {"role": "user", "content": "what is tussius"}]
    a._save_memory(quiet=True)
    data = json.loads((tmp / "sessions" / "x.json").read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert data["title"].startswith("what is tussius")
    assert data["messages"][-1]["content"] == "what is tussius"


def test_legacy_sling_json_is_migrated(agent, capsys):
    a, cfg, tmp = agent
    legacy = tmp / "sling.json"
    legacy.write_text(json.dumps([
        {"role": "system", "content": "s"},
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好！"},
    ], ensure_ascii=False), encoding="utf-8")
    # fresh agent performs the migration in __init__
    b = SlingAgent(TOOLS, cfg=cfg)
    assert not legacy.exists()
    assert b.session_memory.parent.name == "sessions"
    data = json.loads(b.session_memory.read_text(encoding="utf-8"))
    assert data["version"] == 1 and data["messages"][1]["content"] == "你好"
    assert "你好" in data["title"]


def test_declined_memory_gets_a_fresh_file(agent, capsys, monkeypatch):
    """Regression: answering 'no' to the continue prompt used to keep writing
    to the old session file, overwriting the kept conversation."""
    a, cfg, tmp = agent
    old = make_session(tmp / "sessions" / "old.json", "Kept chat", "precious")
    a.session_memory = old
    import builtins
    monkeypatch.setattr(builtins, "input", lambda *a, **k: "no")
    a._load_memory(cfg=cfg)
    assert a.session_memory != old, "must start a fresh file, not the kept one"
    a.message.append({"role": "user", "content": "brand new talk"})
    a._save_memory(quiet=True)
    kept = json.loads(old.read_text(encoding="utf-8"))
    assert kept["messages"] == [{"role": "user", "content": "precious"}]
    fresh = json.loads(a.session_memory.read_text(encoding="utf-8"))
    assert fresh["messages"][-1]["content"] == "brand new talk"
