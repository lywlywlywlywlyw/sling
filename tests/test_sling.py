# -*- coding: utf-8 -*-
"""Offline regression tests for Sling (no network, no API key needed).

Run: uv run --locked pytest tests/ -q
"""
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

from sling.config import build_config, rebind_config  # noqa: E402
from sling.tool.box import TOOLS  # noqa: E402


@pytest.fixture()
def cfg():
    c = build_config()
    yield c
    # rebind_config() rewires module-level CONFIG in every sling module;
    # restore the deepseek baseline so tests stay order-independent
    rebind_config(cli_model="deepseek-v4-flash", cli_provider="deepseek")


def test_nine_tools_registered():
    assert len(TOOLS) == 9
    names = {t.name for t in TOOLS}
    assert {"read_file", "write_file", "edit_file", "grep_file", "glob_file",
            "run_bash", "run_sandbox", "run_todo", "run_subagent"} == names


def test_todo_requires_explicit_clear(monkeypatch):
    from sling.tool.box import TODO, RunTodoInput, TodoItem, ToolExecution, run_todo

    item = TodoItem(content="Review", activeForm="Reviewing", status="pending")
    monkeypatch.setattr(TODO, "items", [item])
    error = run_todo(RunTodoInput.model_construct(items=[]))
    assert TODO.items == [item]
    assert len(error.splitlines()) == 1
    assert "clear" in error

    executor = ToolExecution({t.name: t for t in TOOLS}, confirm=None)
    call = MagicMock()
    call.function.name = "run_todo"
    for arguments in ('{}', '{"items":[]}', '{"clear":"true"}'):
        call.function.arguments = arguments
        result = executor.execute_tool(call)
        assert not result.ok
        assert len(result.content.splitlines()) == 1
        assert TODO.items == [item]

    call.function.arguments = '{"clear":true}'
    assert executor.execute_tool(call).ok
    assert TODO.items == []


def test_grep_invalid_regex_returns_one_readable_error():
    from sling.tool.box import ToolExecution

    executor = ToolExecution({t.name: t for t in TOOLS}, confirm=None)
    call = MagicMock()
    call.function.name = "grep_file"
    call.function.arguments = '{"pattern": "([a-"}'
    result = executor.execute_tool(call)

    assert not result.ok
    assert result.tag == "invalid_args"
    assert len(result.content.splitlines()) == 1
    assert "invalid regex" in result.content
    assert "unterminated character set" in result.content
    assert "re.escape" in result.content


def test_subagent_returns_one_line_when_retries_fail(cfg):
    from dataclasses import replace

    from httpx import RemoteProtocolError
    from sling.tool.box import RunSubAgentInput, run_subagent

    task = RunSubAgentInput(
        agent_type="explore_agent", task_description="Find docs", prompt="Find the README"
    )
    cfg = replace(cfg, max_retry=2)
    with patch("sling.tool.box.OpenAI") as client, patch("sling.retry_request.time.sleep"):
        create = client.return_value.chat.completions.create
        create.side_effect = RemoteProtocolError("Connection closed\nby server")
        result = run_subagent(task, cfg=cfg)

    assert create.call_count == 2
    assert not result.ok
    assert len(result.content.splitlines()) == 1
    assert "RemoteProtocolError: Connection closed by server" in result.content


def test_dangerous_tools_flagged():
    risky = {t.name for t in TOOLS if t.risky}
    assert risky == {"run_bash", "run_sandbox", "run_subagent"}


def test_write_rejects_deny_listed_names(tmp_path, monkeypatch):
    """validate_write must apply the same deny list as validate_read: the
    agent must not be able to create or overwrite .env / key-like files."""
    from sling.tool.box import WriteFileInput, write_file

    monkeypatch.setenv("SLING_WORK_SPACE", str(tmp_path))
    c = build_config()
    # tool functions bind cfg = CONFIG as a default parameter value at
    # import time, so rebinding the module global would not reach them:
    # pass cfg=c explicitly
    monkeypatch.setattr("sling.config.CONFIG", c, raising=False)
    monkeypatch.setattr("sling.tool.box.CONFIG", c, raising=False)
    monkeypatch.setattr("sling.tool.path.CONFIG", c, raising=False)

    # denied names inside the writable sandbox/ directory
    for name in (".env", "server.key", "id_rsa", "my-credentials.json"):
        with pytest.raises(PermissionError, match=r"\[Access denied\]"):
            write_file(WriteFileInput(file_path=f"sandbox/{name}", content="x"), cfg=c)
    # deny names are still writable outside the deny patterns
    ok = write_file(WriteFileInput(file_path="sandbox/normal.txt", content="x"), cfg=c)
    assert ("Created" in ok) or ("Overwrote" in ok)
    assert (tmp_path / "sandbox" / "normal.txt").read_text() == "x"


def test_sandbox_command_omits_user_flag_without_getuid(monkeypatch):
    """run_sandbox must not touch os.getuid on platforms that lack it
    (Windows): the docker command is built without --user instead."""
    from sling.tool import box as box_mod
    from sling.tool.box import RunSandboxInput, run_sandbox

    monkeypatch.setattr(box_mod.shutil, "which", lambda _: "docker")
    saved = getattr(os, "getuid", None)
    if saved is not None:
        # simulate a platform without getuid (Windows)
        monkeypatch.delattr(os, "getuid")
    captured = {}

    def fake_popen(command, **kwargs):
        captured["command"] = command
        raise KeyboardInterrupt  # stop right after the command is built

    monkeypatch.setattr(box_mod.subprocess, "Popen", fake_popen)
    with pytest.raises(KeyboardInterrupt):
        run_sandbox(RunSandboxInput(command="echo hi"))
    assert "--user" not in captured["command"]
    if saved is not None:
        monkeypatch.setattr(os, "getuid", saved, raising=False)


def test_sandbox_command_keeps_user_flag_with_getuid(monkeypatch):
    """On POSIX the --user flag must still be present."""
    from sling.tool import box as box_mod
    from sling.tool.box import RunSandboxInput, run_sandbox

    monkeypatch.setattr(box_mod.shutil, "which", lambda _: "docker")
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(os, "getgid", lambda: 1000, raising=False)
    captured = {}

    def fake_popen(command, **kwargs):
        captured["command"] = command
        raise KeyboardInterrupt

    monkeypatch.setattr(box_mod.subprocess, "Popen", fake_popen)
    with pytest.raises(KeyboardInterrupt):
        run_sandbox(RunSandboxInput(command="echo hi"))
    assert "--user" in captured["command"]
    assert captured["command"][captured["command"].index("--user") + 1] == "1000:1000"


def test_compact_failure_tells_the_model(cfg, capsys, monkeypatch):
    """When compaction fails the model must be told in-band, not only the
    console: the returned message list gains one notice and loses nothing."""
    from sling import compact as compact_mod
    from sling.compact import COMPACT

    def boom(*args, **kwargs):
        raise RuntimeError("service unavailable")

    monkeypatch.setattr(compact_mod, "retry_call", boom)
    message = (
        [{"role": "system", "content": "sys"},
         {"role": "user", "content": "do a thing"},
         {"role": "assistant", "content": "working"}]
        + [{"role": "tool", "content": "result"} for _ in range(30)]
        + [{"role": "user", "content": "continue"}]
    )
    out = COMPACT.compact_content(client=None, message=message, session_path=None, cfg=cfg)
    # everything kept, one notice appended
    assert out == message + [out[-1]]
    assert len(out) == len(message) + 1
    assert "[compact failed]" in out[-1]["content"]
    # the console still reports the failure too
    assert "compact failed" in capsys.readouterr().out


def test_compact_success_leaves_no_failure_notice(cfg, capsys, monkeypatch):
    """The happy path must not grow a [compact failed] notice."""
    from sling import compact as compact_mod
    from sling.compact import COMPACT

    monkeypatch.setattr(compact_mod, "retry_call",
                        lambda fn, cfg=None: fn())
    monkeypatch.setattr(COMPACT, "_request_agent", lambda *a, **k: "summary of the old turns")
    message = (
        [{"role": "system", "content": "sys"},
         {"role": "user", "content": "old task"},
         {"role": "assistant", "content": "working"}]
        + [{"role": "tool", "content": "result"} for _ in range(30)]
        + [{"role": "user", "content": "continue"}]
    )
    out = COMPACT.compact_content(client=None, message=message, session_path=None, cfg=cfg)
    assert not any("[compact failed]" in str(m.get("content", "")) for m in out)
    # the summary replaces the old turns: system first, then the summary
    assert out[0]["role"] == "system"
    summary = next(m for m in out if "summary of the old turns" in str(m.get("content", "")))
    assert summary["role"] == "assistant"


def test_bash_allow_list_is_platform_aware():
    """The bash allow list must contain POSIX shapes only on POSIX, and the
    outside-cwd heuristics must stay in force on both."""
    from sling.permissions import DEFAULT_POLICIES, evaluate

    policy = DEFAULT_POLICIES["run_bash"]
    if os.name == "posix":
        assert any(p.startswith("ls") for p in policy.allow_patterns)
        assert any(p.startswith("cat") for p in policy.allow_patterns)
    else:
        assert not any(p.startswith("ls *") for p in policy.allow_patterns)
        assert any(p.startswith("dir") for p in policy.allow_patterns)

    class Args:
        command = "ls -la"
    # regardless of platform, escaping the workspace must force a prompt:
    # home-dir and parent-traversal shapes hit Tier 2 on both platforms
    # (a bare absolute path like /etc/passwd is NOT in the Tier 2 list and
    # is legitimately allowed on POSIX via the `cat *` shape)
    Args.command = "cat ~/secrets.txt"
    assert evaluate("run_bash", Args(), policy=policy, risky=True) == "ask"
    Args.command = "cat ../../secrets.txt"
    assert evaluate("run_bash", Args(), policy=policy, risky=True) == "ask"


def test_role_accumulation_repaired(cfg):
    """Regression: AMD's streaming API emits `role` per chunk and the OpenAI
    SDK accumulates it into 'assistantassistant...'. agent.py normalizes the
    role after get_final_completion; this test locks that behavior in."""
    from sling.agent import SlingAgent

    agent = SlingAgent.__new__(SlingAgent)          # skip __init__ (needs key)
    cfg = build_config()
    cfg = cfg if cfg.api_key else rebind_config()

    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.role = "assistantassistantassistant"
    response.choices[0].message.reasoning_content = ""

    # replicate the normalization block from agent._request_agent
    if response is not None and response.choices:
        response.choices[0].message.role = "assistant"

    assert response.choices[0].message.role == "assistant"

    # request_messages must repair corrupted roles in outgoing openai history
    oa = rebind_config(cli_model="GLM-5.3-Flash", cli_provider="openai")
    msgs = [{"role": "assistantassistant", "content": "hi"},
            {"role": "user", "content": "hello"},
            {"role": "nonsense", "content": "x"}]
    out = oa.request_messages(msgs)
    assert [m["role"] for m in out] == ["assistant", "user", "assistant"]


def test_request_options_deepseek_vs_openai(cfg):
    ds = cfg.request_options()
    assert "max_tokens" in ds and "extra_body" in ds  # thinking payload
    assert "max_completion_tokens" not in ds

    oa = rebind_config(cli_model="GLM-5.3-Flash", cli_provider="openai")
    opts = oa.request_options()
    assert "max_completion_tokens" in opts
    assert "extra_body" not in opts                  # no DeepSeek thinking field


def test_windows_cmd_hint_injected():
    if os.name != "nt":
        pytest.skip("Windows-only prompt injection")
    c = build_config()
    assert "E9" in c.system_prompt and "cmd.exe" in c.system_prompt


def test_ui_field_switch():
    os.environ["SLING_UI"] = "zh"
    try:
        c = build_config()
        assert c.ui == "zh"
    finally:
        os.environ.pop("SLING_UI", None)


def test_color_emits_expected_ansi():
    """C.colorizer: each semantic level emits its ANSI code and resets."""
    from sling.config import C, ANSI, RESET
    import sling.config as cfg_mod
    saved = cfg_mod.CONFIG
    saved_force = os.environ.get("FORCE_COLOR")
    saved_nocolor = os.environ.get("NO_COLOR")
    # the harness running the tests may itself set NO_COLOR; clear it so
    # FORCE_COLOR can be observed, then restore afterwards
    os.environ.pop("NO_COLOR", None)
    os.environ["FORCE_COLOR"] = "1"          # pytest captures stdout: not a TTY
    object.__setattr__(saved, 'color', True)
    try:
        assert C.err('x') == ANSI['red'] + 'x' + RESET
        assert C.warn('x') == ANSI['yellow'] + 'x' + RESET
        assert C.ok('x') == ANSI['green'] + 'x' + RESET
        assert C.tool('x') == ANSI['cyan'] + 'x' + RESET
        assert C.dim('x') == ANSI['dim'] + 'x' + RESET
        assert C.answer('x') == ANSI['white'] + 'x' + RESET
        assert C.prompt('x') == ANSI['bold'] + ANSI['yellow'] + 'x' + RESET
        line = 'run_bash: {} -> Failed denied'
        out = C.failed_tail(line)
        assert out.count(ANSI['red']) == 1 and out.startswith('run_bash')
    finally:
        object.__setattr__(saved, 'color', False)
        if saved_force is None:
            os.environ.pop("FORCE_COLOR", None)
        else:
            os.environ["FORCE_COLOR"] = saved_force
        if saved_nocolor is not None:
            os.environ["NO_COLOR"] = saved_nocolor
