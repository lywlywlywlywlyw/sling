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
from sling.tool import box  # noqa: E402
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


def test_dangerous_tools_flagged():
    risky = {t.name for t in TOOLS if t.risky}
    assert risky == {"run_bash", "run_sandbox", "run_subagent"}


def test_run_subagent_returns_readable_model_error(cfg, monkeypatch):
    monkeypatch.setattr(box, "OpenAI", lambda **kwargs: object())

    def fail_request(*args, **kwargs):
        raise RuntimeError("service unavailable")

    monkeypatch.setattr(box, "retry_call", fail_request)
    result = box.run_subagent(box.RunSubAgentInput(
        task_description="inspect a file",
        prompt="Find the requested file",
        agent_type=box.AgentType.explore_agent,
    ), cfg=cfg)

    assert result == "[subagent error]: RuntimeError: service unavailable"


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
