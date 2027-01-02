# -*- coding: utf-8 -*-
"""Context-window overflow must not kill a run with a raw provider 400
(offline). Covers the readable end state, the one compaction retry, and the
compaction threshold learned from the error.

Run: uv run --locked pytest tests/test_context_limit.py -q
"""
import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")
os.environ["SLING_PROVIDER"] = "deepseek"
os.environ["SLING_BASE_URL"] = "https://api.deepseek.com"
os.environ["SLING_MODEL"] = "deepseek-v4-flash"

from openai import BadRequestError, InternalServerError  # noqa: E402
from openai.types.chat import ChatCompletionMessage  # noqa: E402

import sling  # noqa: E402
from sling.agent import (CONTEXT_LIMIT_LINE, SlingAgent, context_window,  # noqa: E402
                         is_context_limit_error)
from sling.compact import COMPACT  # noqa: E402
from sling.config import build_config  # noqa: E402
from sling.tool.box import TOOLS, ToolExecution  # noqa: E402

# a provider error in the shape DeepSeek/OpenAI send it
DEEPSEEK_400 = (
    "Error code: 400 - {'error': {'message': \"This model's maximum context "
    "length is 128000 tokens. However, you requested 142000 tokens (142000 in "
    "the messages, 0 in the completion). Please reduce the length of the "
    "messages or completion.\", 'type': 'invalid_request_error', 'param': None, "
    "'code': 'invalid_request_error'}}"
)


def _api_error(cls, message, body, status=400):
    request = httpx.Request("POST", "https://api.example.test/v1/chat/completions")
    response = httpx.Response(status, request=request)
    return cls(message, response=response, body=body)


def _context_400():
    return _api_error(
        BadRequestError, DEEPSEEK_400,
        {"error": {"message": DEEPSEEK_400, "type": "invalid_request_error",
                   "param": None, "code": "invalid_request_error"}},
    )


def _reply(text="done"):
    message = ChatCompletionMessage(role="assistant", content=text)
    return SimpleNamespace(usage=None, choices=[SimpleNamespace(message=message)])


@pytest.fixture()
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("SLING_SESSIONS_DIR", str(tmp_path / "sessions"))
    cfg = replace(build_config(), work_space=tmp_path,
                  session_path=tmp_path / "session.json")
    return SlingAgent(TOOLS, cfg=cfg), cfg


@pytest.fixture()
def no_compaction(monkeypatch):
    """Record compaction calls instead of asking a model for the summary."""
    calls = []

    def fake(client, message, session_path=None, cfg=None):
        calls.append(len(message))
        return [message[0], message[-1]]

    monkeypatch.setattr(COMPACT, "compact_content", fake)
    return calls


def test_context_limit_400_ends_with_one_readable_line(agent, monkeypatch, capsys):
    sling_agent, cfg = agent
    sling_agent.message.append({"role": "user", "content": "do the task"})
    # nothing to compact (the recent messages are all of it), so the retry
    # hits the same 400 and the run must end on the readable line
    cfg = replace(cfg, recent_keep=999)
    seen = []

    def always_400(client, cfg=None):
        seen.append(1)
        raise _context_400()

    monkeypatch.setattr(sling_agent, "_request_agent", always_400)

    result = sling_agent._run_turn(
        None, ToolExecution(sling_agent.regis, None, cfg=cfg), cfg=cfg)

    out = capsys.readouterr().out
    assert result.outcome == "context_limit"
    assert result.err == CONTEXT_LIMIT_LINE
    assert "[run failed]" not in out
    assert "invalid_request_error" not in out  # no raw provider body
    assert "142000" not in out and "142000" not in result.err
    assert CONTEXT_LIMIT_LINE in out
    assert len(seen) == 2  # the original request plus the one retry
    # the trace records the outcome, not a generic error
    assert sling_agent.events[-1]["kind"] == "run_end"
    assert sling_agent.events[-1]["outcome"] == "context_limit"


def test_context_limit_compacts_once_and_continues(agent, monkeypatch, capsys,
                                                   no_compaction):
    sling_agent, cfg = agent
    for i in range(4):
        sling_agent.message.append({"role": "user", "content": f"m{i}"})
    replies = iter([_context_400()])

    def first_400_then_done(client, cfg=None):
        try:
            raise next(replies)
        except StopIteration:
            return _reply(), None

    monkeypatch.setattr(sling_agent, "_request_agent", first_400_then_done)

    result = sling_agent._run_turn(
        None, ToolExecution(sling_agent.regis, None, cfg=cfg), cfg=cfg)

    out = capsys.readouterr().out
    assert result.outcome == "completed"
    assert result.err == ""
    assert no_compaction == [5]  # the retry compacted before asking again
    assert sling_agent.model_window == 128000
    assert sling_agent.compact_limit(cfg=cfg) == 102400  # 80% of the window
    assert "128000" in out and "compacting" in out
    assert "context_limit" not in out


def test_context_limit_without_a_named_window_still_recovers(agent, monkeypatch,
                                                            capsys, no_compaction):
    """Most providers do not state the window: compaction is still worth one
    try, and the notice must not claim a threshold it cannot know."""
    sling_agent, cfg = agent
    for i in range(4):
        sling_agent.message.append({"role": "user", "content": f"m{i}"})
    message = "Please reduce the length of the messages."
    error = _api_error(BadRequestError, f"Error code: 400 - {message}",
                       {"error": {"message": message, "code": "context_length_exceeded"}})
    calls = {"n": 0}

    def first_400_then_done(client, cfg=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise error
        return _reply(), None

    monkeypatch.setattr(sling_agent, "_request_agent", first_400_then_done)

    result = sling_agent._run_turn(
        None, ToolExecution(sling_agent.regis, None, cfg=cfg), cfg=cfg)

    out = capsys.readouterr().out
    assert result.outcome == "completed"
    assert sling_agent.model_window is None
    assert "compacting and retrying this turn" in out
    assert "-token window" not in out
    assert len(no_compaction) == 1


def test_ctx_line_reports_the_learned_threshold(agent, monkeypatch, capsys):
    sling_agent, cfg = agent
    sling_agent.model_window = 128000  # compact_limit 300000 is above it
    usage = SimpleNamespace(prompt_tokens=5000, completion_tokens=10)
    message = ChatCompletionMessage(role="assistant", content="ok")
    reply = SimpleNamespace(usage=usage, choices=[SimpleNamespace(message=message)])
    monkeypatch.setattr(sling_agent, "_request_agent",
                        lambda client, cfg=None: (reply, None))

    result = sling_agent._run_turn(
        None, ToolExecution(sling_agent.regis, None, cfg=cfg), cfg=cfg)

    assert result.outcome == "completed"
    assert "[ctx]: 5000 / 102400 tokens" in capsys.readouterr().out


def test_context_limit_twice_still_ends_with_the_readable_line(agent, monkeypatch,
                                                              capsys, no_compaction):
    sling_agent, cfg = agent
    for i in range(4):
        sling_agent.message.append({"role": "user", "content": f"m{i}"})
    seen = []

    def always_400(client, cfg=None):
        seen.append(1)
        raise _context_400()

    monkeypatch.setattr(sling_agent, "_request_agent", always_400)

    result = sling_agent._run_turn(
        None, ToolExecution(sling_agent.regis, None, cfg=cfg), cfg=cfg)

    assert result.outcome == "context_limit"
    assert result.err == CONTEXT_LIMIT_LINE
    assert len(no_compaction) == 1  # one recovery try, not a compaction loop
    assert len(seen) == 2


def test_real_sdk_streaming_400_is_handled(agent, capsys, no_compaction):
    """End to end over a mock transport: the error the real OpenAI SDK raises
    for a streaming 400 is the one this fix recognizes (not just hand-made
    test exceptions)."""
    from openai import OpenAI

    seen = []

    def handler(request):
        seen.append(str(request.url))
        body = {"error": {
            "message": "This model's maximum context length is 128000 tokens. However, "
                       "you requested 142000 tokens (142000 in the messages, 0 in the "
                       "completion). Please reduce the length of the messages or completion.",
            "type": "invalid_request_error", "param": None,
            "code": "invalid_request_error"}}
        return httpx.Response(400, json=body)

    client = OpenAI(api_key="offline-test-key", base_url="https://api.example.test/v1",
                    max_retries=0,
                    http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    sling_agent, cfg = agent
    for i in range(4):
        sling_agent.message.append({"role": "user", "content": f"m{i}"})

    result = sling_agent._run_turn(
        client, ToolExecution(sling_agent.regis, None, cfg=cfg), cfg=cfg)

    out = capsys.readouterr().out
    assert result.outcome == "context_limit"
    assert result.err == CONTEXT_LIMIT_LINE
    assert sling_agent.model_window == 128000  # read from the real SDK error
    assert len(seen) == 2  # the request, then the one retry
    assert "[run failed]" not in out
    assert "invalid_request_error" not in out


def test_recovery_retries_within_the_same_turn(agent, monkeypatch, no_compaction):
    """max_turns_main=1: the recovery retry must not burn the only turn."""
    sling_agent, cfg = agent
    for i in range(4):
        sling_agent.message.append({"role": "user", "content": f"m{i}"})
    cfg = replace(cfg, max_turns_main=1)
    replies = iter([_context_400()])

    def first_400_then_done(client, cfg=None):
        try:
            raise next(replies)
        except StopIteration:
            return _reply(), None

    monkeypatch.setattr(sling_agent, "_request_agent", first_400_then_done)

    result = sling_agent._run_turn(
        None, ToolExecution(sling_agent.regis, None, cfg=cfg), cfg=cfg)

    assert result.outcome == "completed"
    assert result.turns == 1
    assert len(no_compaction) == 1


def test_recovery_compaction_keeps_agents_md_instructions(tmp_path, monkeypatch, capsys):
    """The AGENTS.md block is a second system message: compacting on recovery
    must not summarize it away."""
    monkeypatch.setenv("SLING_SESSIONS_DIR", str(tmp_path / "sessions"))
    (tmp_path / "AGENTS.md").write_text("Always run the linter.", encoding="utf-8")
    cfg = replace(build_config(), work_space=tmp_path,
                  session_path=tmp_path / "session.json", recent_keep=2)
    sling_agent = SlingAgent(TOOLS, cfg=cfg)
    assert [m["role"] for m in sling_agent.message] == ["system", "system"]
    for i in range(4):
        sling_agent.message.append({"role": "user", "content": f"m{i}"})
    monkeypatch.setattr(COMPACT, "_request_agent",
                        lambda client, prompt, cfg=None: "the compact summary")
    replies = iter([_context_400()])

    def first_400_then_done(client, cfg=None):
        try:
            raise next(replies)
        except StopIteration:
            return _reply(), None

    monkeypatch.setattr(sling_agent, "_request_agent", first_400_then_done)

    result = sling_agent._run_turn(
        None, ToolExecution(sling_agent.regis, None, cfg=cfg), cfg=cfg)

    assert result.outcome == "completed"
    system = [m["content"] for m in sling_agent.message if m["role"] == "system"]
    assert len(system) == 2
    assert "Always run the linter." in system[1]
    assert any("the compact summary" in str(m.get("content", ""))
               for m in sling_agent.message)


def test_second_overflow_on_a_later_turn_compacts_again(agent, monkeypatch, no_compaction):
    """Recovery is one compaction per turn: overflowing again on a later turn
    of the same run compacts again instead of ending the run."""
    sling_agent, cfg = agent
    for i in range(4):
        sling_agent.message.append({"role": "user", "content": f"m{i}"})
    call = {"id": "call_1", "type": "function",
            "function": {"name": "glob_file", "arguments": json.dumps({"pattern": "*"})}}
    steps = iter(["400", "tool", "400", "done"])

    def fake_request(client, cfg=None):
        step = next(steps)
        if step == "400":
            raise _context_400()
        if step == "tool":
            message = ChatCompletionMessage(role="assistant", tool_calls=[call])
            return SimpleNamespace(usage=None,
                                   choices=[SimpleNamespace(message=message)]), None
        return _reply(), None

    monkeypatch.setattr(sling_agent, "_request_agent", fake_request)
    tool = replace(sling_agent.regis["glob_file"], function=lambda args: "file list")
    executor = ToolExecution({"glob_file": tool}, None, cfg=cfg)

    result = sling_agent._run_turn(None, executor, cfg=cfg)

    assert result.outcome == "completed"
    assert len(no_compaction) == 2
    assert result.calls == 1


def test_learned_window_triggers_compaction_before_the_request(agent, monkeypatch,
                                                               no_compaction):
    """compact_limit (300000) is above the real 128k window: after the error
    taught us the window, the next turn compacts before asking again."""
    sling_agent, cfg = agent
    sling_agent.model_window = 128000
    sling_agent.last_prompt_tokens = 110000
    order = []

    def fake_compact(client, message, session_path=None, cfg=None):
        order.append("compact")
        return [message[0], message[-1]]

    monkeypatch.setattr(COMPACT, "compact_content", fake_compact)
    monkeypatch.setattr(sling_agent, "_request_agent",
                        lambda client, cfg=None: (order.append("request"), (_reply(), None))[1])

    result = sling_agent._run_turn(
        None, ToolExecution(sling_agent.regis, None, cfg=cfg), cfg=cfg)

    assert result.outcome == "completed"
    assert order == ["compact", "request"]
    assert sling_agent.last_prompt_tokens == 0  # reset once compacted


def test_threshold_is_not_raised_above_the_configured_value(agent):
    sling_agent, cfg = agent
    assert sling_agent.compact_limit(cfg=cfg) == cfg.compact_limit
    sling_agent.model_window = 1_000_000  # bigger window, same threshold
    assert sling_agent.compact_limit(cfg=cfg) == cfg.compact_limit
    sling_agent.model_window = 1000
    assert sling_agent.compact_limit(cfg=cfg) == 800


def test_other_400_keeps_the_generic_error(agent, monkeypatch, capsys):
    sling_agent, cfg = agent
    error = _api_error(
        BadRequestError, "Error code: 400 - {'error': {'message': 'Invalid model: nope'}}",
        {"error": {"message": "Invalid model: nope", "type": "invalid_request_error",
                   "code": "model_not_found"}},
    )
    seen = []

    def bad_model(client, cfg=None):
        seen.append(1)
        raise error

    monkeypatch.setattr(sling_agent, "_request_agent", bad_model)

    result = sling_agent._run_turn(
        None, ToolExecution(sling_agent.regis, None, cfg=cfg), cfg=cfg)

    out = capsys.readouterr().out
    assert result.outcome == "error"
    assert result.err.startswith("BadRequestError:")
    assert "[run failed]" in out
    assert len(seen) == 1  # no compaction retry for a malformed request


def test_only_a_400_counts_as_a_context_limit_error():
    context = _context_400()
    assert is_context_limit_error(context)
    server = _api_error(
        InternalServerError, DEEPSEEK_400,
        {"error": {"message": DEEPSEEK_400}}, status=500,
    )
    assert not is_context_limit_error(server)
    assert not is_context_limit_error(RuntimeError("maximum context length"))


@pytest.mark.parametrize("message, window", [
    ("This model's maximum context length is 128000 tokens. However, your "
     "messages resulted in 142000 tokens.", 128000),
    ("This model's maximum context length is 65536 tokens.", 65536),
    ("Prompt contains 130000 tokens and 0 draft tokens, too large for model "
     "with 128000 maximum context length", 128000),
    ("requested up to 200000, but the model has a context window of 16384", 16384),
    ("Please reduce the length of the messages.", None),
    ("the request exceeds the available context size", None),
])
def test_context_window_read_from_the_error(message, window):
    error = _api_error(BadRequestError, f"Error code: 400 - {message}",
                       {"error": {"message": message}})
    assert context_window(error) == window


def test_switching_model_forgets_the_learned_window(agent, monkeypatch):
    sling_agent, cfg = agent
    sling_agent.model_window = 128000

    class Down:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("endpoint unreachable")

    monkeypatch.setattr("openai.OpenAI", Down)
    monkeypatch.setattr("sling.config.rebind_config",
                        lambda cli_model=None, cli_provider=None: replace(
                            cfg, model_main=cli_model or cfg.model_main))
    sling_agent._switch_model("gpt-4.1", cfg=cfg)

    assert sling_agent.model_window is None


def test_context_limit_has_its_own_exit_code():
    from sling.main import EXIT
    from sling.tool.tag import OUTCOME

    assert OUTCOME.CONTEXT_LIMIT == "context_limit"
    assert EXIT["context_limit"] == 5
    assert EXIT["context_limit"] not in {EXIT["completed"], EXIT["error"]}
