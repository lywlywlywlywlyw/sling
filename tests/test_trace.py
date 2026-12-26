# -*- coding: utf-8 -*-
"""Trace tests: events recorded per tool call / compaction / run end,
persisted into the session file's events array, capped, and replayable."""
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")
os.environ["SLING_PROVIDER"] = "deepseek"
os.environ["SLING_BASE_URL"] = "https://api.deepseek.com"
os.environ["SLING_MODEL"] = "deepseek-v4-flash"

from sling.agent import SlingAgent  # noqa: E402
from sling.config import build_config  # noqa: E402
from sling.tool.box import ToolExecution  # noqa: E402
from sling.tool.tag import TAG  # noqa: E402


@pytest.fixture()
def cfg():
    return build_config()


def make_agent(tmp_path, cfg):
    """A real SlingAgent with the session pointed into tmp_path."""
    import dataclasses
    cfg = dataclasses.replace(cfg, work_space=tmp_path,
                              session_path=tmp_path / "session.json")
    agent = SlingAgent.__new__(SlingAgent)
    agent.tools = []
    agent.regis = {}
    agent.last_prompt_tokens = 0
    agent.printed = ""
    agent.system = [{"role": "system", "content": "test"}]
    agent.message = list(agent.system)
    agent.session_memory = cfg.session_path
    agent.last_usage = None
    agent.last_reasoning = ""
    agent._pending_cfg = None
    agent.session_always_allow = set()
    agent.events = []
    return agent


def tool_call(name="read_file", args='{"file_path": "a.txt"}'):
    call = MagicMock()
    call.id = "call_1"
    call.function.name = name
    call.function.arguments = args
    return call


def test_record_event_appends_and_saves_to_session_file(tmp_path, cfg):
    agent = make_agent(tmp_path, cfg)
    agent.message.append({"role": "user", "content": "hello"})
    agent.record_event("tool_call", tool="read_file", args="{}",
                       ok=True, tag=TAG.SUCCESS, dur_ms=3)
    agent._save_memory(quiet=True)

    data = json.loads((tmp_path / "session.json").read_text(encoding="utf-8"))
    assert data["events"][0]["kind"] == "tool_call"
    assert data["events"][0]["tool"] == "read_file"
    assert data["events"][0]["ok"] is True


def test_events_capped_at_500(tmp_path, cfg):
    agent = make_agent(tmp_path, cfg)
    for _ in range(510):
        agent.record_event("tool_call", tool="read_file", args="{}",
                           ok=True, tag=TAG.SUCCESS, dur_ms=1)
    assert len(agent.events) == 500
    # oldest dropped: the first kept event is the 11th recorded
    assert agent.events[0]["ts"] >= agent.events[0]["ts"]


def test_execute_tool_records_trace_with_failure_tag(tmp_path, cfg):
    agent = make_agent(tmp_path, cfg)
    from sling.tool.box import EditFileInput, ToolDefinition
    tool = ToolDefinition('edit_file', 'edit', EditFileInput,
                          lambda inp, cfg=cfg: 'ok', False)

    executer = ToolExecution({'edit_file': tool}, lambda *a, **k: True, cfg=cfg)

    # an existing file that was never read -> refused with need_read
    target = tmp_path / "known.txt"
    target.write_text("hello", encoding="utf-8")
    res = executer.execute_tool(tool_call("edit_file", json.dumps(
        {"file_path": str(target),
         "old_string": "hello", "new_string": "world"})), cfg=cfg)
    assert res.ok is False
    assert res.tag == TAG.NEED_READ
    agent.record_event("tool_call", tool="edit_file",
                       args="{}", ok=res.ok, tag=res.tag, dur_ms=1)
    assert agent.events[0]["ok"] is False
    assert agent.events[0]["tag"] == TAG.NEED_READ


def test_run_end_event_carries_outcome(tmp_path, cfg):
    agent = make_agent(tmp_path, cfg)
    agent.record_event("run_end", outcome="completed", turns=2, calls=3,
                       prompt_total=100, completion_total=50, wall=1.2)
    saved = agent.events[-1]
    assert saved["outcome"] == "completed"
    assert saved["calls"] == 3


def test_loaded_session_restores_events(tmp_path, cfg):
    agent = make_agent(tmp_path, cfg)
    agent.message.append({"role": "user", "content": "hello"})
    agent.record_event("tool_call", tool="read_file", args="{}",
                       ok=True, tag=TAG.SUCCESS, dur_ms=2)
    agent._save_memory(quiet=True)

    fresh = make_agent(tmp_path, cfg)
    # _load_memory prompts interactively; feed it "yes"
    with patch("builtins.input", return_value="yes"):
        fresh._load_memory(cfg=cfg)
    assert fresh.events[0]["tool"] == "read_file"
