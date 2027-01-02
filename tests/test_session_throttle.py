# -*- coding: utf-8 -*-
"""Regression tests for issue #49 PR1: throttled session saves.

Old behavior: _save_memory rewrote the whole session file on every tool
call, so a 200-call session wrote ~1.6 GB to keep a 16 MB file.  These
tests assert write-count / byte bounds (not wall-clock), version: 1
round-trip compatibility, and forced flushes.  They fail on the old code:
there was no throttle, no force parameter, and every save wrote.
"""
import json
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

import sling.agent as agent_mod  # noqa: E402
from sling.agent import SlingAgent  # noqa: E402
from sling.config import build_config, rebind_config  # noqa: E402
from sling.session import SaveThrottle  # noqa: E402
from sling.tool.box import TOOLS  # noqa: E402


@pytest.fixture()
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("SLING_WORK_SPACE", str(tmp_path))
    monkeypatch.setenv("SLING_SESSIONS_DIR", str(tmp_path / "sessions"))
    cfg = build_config()
    monkeypatch.setattr("sling.agent.CONFIG", cfg, raising=False)
    a = SlingAgent(TOOLS, cfg=cfg)
    a.session_memory = tmp_path / "sessions" / "x.json"
    yield a, cfg, tmp_path
    rebind_config(cli_model="deepseek-v4-flash", cli_provider="deepseek")


@pytest.fixture()
def counted_writes(monkeypatch):
    writes = {"count": 0, "bytes": 0}
    real = agent_mod._atomic_write

    def counting(path, data):
        writes["count"] += 1
        writes["bytes"] += len(data.encode("utf-8"))
        real(path, data)

    monkeypatch.setattr(agent_mod, "_atomic_write", counting)
    return writes


def test_throttle_policy_with_fake_clock():
    now = [100.0]
    throttle = SaveThrottle(interval=2.0, clock=lambda: now[0])
    assert not throttle.due()               # clean: never writes
    throttle.mark_dirty()
    assert throttle.due()                   # first write is immediate
    throttle.saved()
    throttle.mark_dirty()
    assert not throttle.due()               # inside the interval
    assert throttle.due(force=True)         # flush always writes
    now[0] += 2.0
    assert throttle.due()                   # interval elapsed
    throttle.saved()
    throttle.reset()
    throttle.mark_dirty()
    assert throttle.due()                   # new session: immediate again


def test_long_session_writes_are_bounded(agent, counted_writes):
    """200 tool calls x 80k results: old code wrote 200 times / ~1.6 GB."""
    a, cfg, tmp = agent
    # fixed clock: the exact write-count assertions must not depend on
    # how fast the machine runs the loop
    now = [1000.0]
    a._save_throttle = SaveThrottle(interval=2.0, clock=lambda: now[0])
    a.message.append({"role": "user", "content": "long task"})
    for i in range(200):
        a.message.append({"role": "tool", "tool_call_id": f"c{i}",
                          "content": "x" * 80_000})
        a._save_memory(quiet=True)
    # first save materializes the file; the rest are throttled away
    assert counted_writes["count"] == 1
    assert counted_writes["bytes"] < 1_000_000
    # turn-end flush persists everything, still version: 1
    a._save_memory(quiet=True, force=True)
    assert counted_writes["count"] == 2
    data = json.loads(a.session_memory.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert len(data["messages"]) == len(a.message)
    assert data["messages"][-1]["content"] == "x" * 80_000


def test_force_flush_and_interval(agent, counted_writes, monkeypatch):
    a, cfg, tmp = agent
    now = [1000.0]
    a._save_throttle = SaveThrottle(interval=2.0, clock=lambda: now[0])
    a.message.append({"role": "user", "content": "hi"})
    a._save_memory(quiet=True)
    assert counted_writes["count"] == 1
    a.message.append({"role": "assistant", "content": "hello"})
    a._save_memory(quiet=True)              # throttled: not on disk yet
    assert counted_writes["count"] == 1
    data = json.loads(a.session_memory.read_text(encoding="utf-8"))
    assert data["messages"][-1]["content"] == "hi"
    now[0] += 2.0
    a._save_memory(quiet=True)              # interval elapsed: writes
    assert counted_writes["count"] == 2
    a.message.append({"role": "user", "content": "again"})
    a._save_memory(quiet=True, force=True)  # exit/turn-end flush
    assert counted_writes["count"] == 3
    data = json.loads(a.session_memory.read_text(encoding="utf-8"))
    assert data["messages"][-1]["content"] == "again"


def test_version1_round_trip_both_directions(agent, tmp_path):
    """A version: 1 file written by the old code loads and re-saves
    unchanged in shape; unknown fields survive the round trip."""
    a, cfg, tmp = agent
    old = {
        "version": 1, "demo": False, "title": "Old chat", "tokens": 42,
        "messages": [{"role": "user", "content": "precious"}],
        "events": [{"ts": 1.0, "kind": "run_end"}],
        "future_field": {"kept": True},
    }
    a.session_memory.parent.mkdir(parents=True, exist_ok=True)
    a.session_memory.write_text(json.dumps(old, ensure_ascii=False),
                                encoding="utf-8")
    a.message = list(old["messages"])
    a.events = list(old["events"])
    a.message.append({"role": "assistant", "content": "reply"})
    a._save_memory(quiet=True, force=True)
    data = json.loads(a.session_memory.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert data["future_field"] == {"kept": True}
    assert data["title"] == "Old chat"
    assert [m["content"] for m in data["messages"]] == ["precious", "reply"]


def test_tui_tick_is_throttled_explicit_save_flushes(tmp_path, monkeypatch):
    import sling.tui as tui_mod

    writes = {"count": 0, "bytes": 0}
    real = tui_mod.atomic_json

    def counting(path, value):
        writes["count"] += 1
        writes["bytes"] += len(json.dumps(value, ensure_ascii=False).encode())
        real(path, value)

    monkeypatch.setattr(tui_mod, "atomic_json", counting)
    app = tui_mod.SlingApp.__new__(tui_mod.SlingApp)
    app.session_path = tmp_path / "s.json"
    app.session = {"version": 1, "demo": False, "title": "t",
                   "messages": [{"role": "user", "content": "hi"}],
                   "tokens": 0, "events": []}
    app._save_throttle = SaveThrottle(interval=3600.0)  # never due by time
    app.dirty = True
    app.save_session()                      # explicit: flush (first write)
    assert writes["count"] == 1
    for i in range(50):                     # burst of history updates
        app.session["messages"].append(
            {"role": "tool", "tool_call_id": str(i), "content": "y" * 80_000})
        app.dirty = True
        app._save_session_tick()            # periodic poll: throttled
    assert writes["count"] == 1
    app.save_session()                      # turn-end flush
    assert writes["count"] == 2
    data = json.loads(app.session_path.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert len(data["messages"]) == 51
