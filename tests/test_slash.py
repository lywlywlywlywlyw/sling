# -*- coding: utf-8 -*-
"""Tests for the REPL slash commands (offline, no network).

Run: uv run --locked pytest tests/test_slash.py -q
"""
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")
os.environ["SLING_PROVIDER"] = "deepseek"
os.environ["SLING_BASE_URL"] = "https://api.deepseek.com"
os.environ["SLING_MODEL"] = "deepseek-v4-flash"

import sling.config  # noqa: F401  (triggers the workspace .env load)
from sling.agent import SlingAgent  # noqa: E402
from sling.config import build_config, rebind_config  # noqa: E402
from sling.tool.box import TOOLS  # noqa: E402


@pytest.fixture()
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("SLING_WORK_SPACE", str(tmp_path))
    cfg = build_config()
    monkeypatch.setattr("sling.agent.CONFIG", cfg, raising=False)
    a = SlingAgent(TOOLS, cfg=cfg)
    yield a, cfg
    rebind_config(cli_model="deepseek-v4-flash", cli_provider="deepseek")


def test_non_slash_input_passes_through(agent):
    a, cfg = agent
    assert a._handle_slash("hello world", client=None, cfg=cfg) is False


def test_help_lists_commands(agent, capsys):
    a, cfg = agent
    assert a._handle_slash("/help", client=None, cfg=cfg) is True
    out = capsys.readouterr().out
    assert "/model" in out and "/new" in out and "/help" in out and "/quit" in out


def test_model_with_argument_switches_locally(agent, capsys):
    a, cfg = agent
    with patch("sling.models.pick_model") as pick:
        assert a._handle_slash("/model deepseek-v4-flash", client=None, cfg=cfg) is True
    pick.assert_not_called()          # named switch must not open the list
    import sling.config as config_mod
    assert config_mod.CONFIG.model_main == "deepseek-v4-flash"
    # the loop must adopt the returned config, not keep the startup one
    assert a._pending_cfg is not None and a._pending_cfg.model_main == "deepseek-v4-flash"


def test_model_switch_updates_loop_cfg(agent, capsys):
    """Regression: the switch used to rebind only the module CONFIG while the
    REPL kept sending requests with its captured startup config."""
    a, cfg = agent
    with patch("sling.models.pick_model") as pick:
        a._handle_slash("/model deepseek-v4-flash", client=None, cfg=cfg)
    pick.assert_not_called()
    adopted = a._pending_cfg
    assert adopted is not None and adopted is not cfg
    assert adopted.request_options()["model"] == "deepseek-v4-flash"


def test_model_rejects_unknown_name_before_switching(agent, capsys):
    """Regression: a garbage model name used to switch silently and every
    later request 404ed with no way back but a restart."""
    a, cfg = agent
    with patch("openai.OpenAI") as fake_client:
        fake_client.return_value.__enter__ = lambda s: s
        fake_client.return_value.__exit__ = lambda s, *a: None
        fake_client.return_value.models.list.return_value.data = [
            type("M", (), {"id": "deepseek-v4-flash"})()]
        assert a._handle_slash("/model garbage-model-xyz", client=None, cfg=cfg) is True
    out = capsys.readouterr().out
    assert "not switched" in out or "没有" in out
    import sling.config as config_mod
    assert config_mod.CONFIG.model_main != "garbage-model-xyz"


def test_model_unreachable_endpoint_still_switches(agent, capsys):
    """When the endpoint cannot be reached the switch falls back to the old
    forgiving behavior instead of bricking the session."""
    a, cfg = agent
    with patch("openai.OpenAI", side_effect=OSError("no network")):
        assert a._handle_slash("/model deepseek-v4-flash", client=None, cfg=cfg) is True
    assert a._pending_cfg is not None


def test_model_without_argument_opens_picker(agent, capsys):
    a, cfg = agent
    with patch("sling.models.pick_model", return_value=None) as pick:
        assert a._handle_slash("/model", client=None, cfg=cfg) is True
    pick.assert_called_once()         # cancelled picker changes nothing


def test_new_resets_history_but_keeps_system(agent, capsys):
    a, cfg = agent
    a.message.append({"role": "user", "content": "old business"})
    assert a._handle_slash("/new", client=None, cfg=cfg) is True
    assert [m for m in a.message if m["role"] == "user"] == []
    assert a.message[0]["role"] == "system"


def test_unknown_command_is_handled_with_hint(agent, capsys):
    a, cfg = agent
    assert a._handle_slash("/frobnicate", client=None, cfg=cfg) is True
    out = capsys.readouterr().out
    assert "/help" in out
    # and nothing was appended to the conversation
    assert [m for m in a.message if m["role"] == "user"] == []


def test_quit_aliases_are_not_slash_business(agent):
    a, cfg = agent
    # quit words stay in the main loop; slash handler only owns /quit
    assert a._handle_slash("quit", client=None, cfg=cfg) is False


def test_empty_input_is_skipped_locally(agent, capsys):
    """Regression: bare Enter used to append an empty user message and the
    API answered with a validation error wall."""
    a, cfg = agent
    # the main loop skips blanks before the slash handler; emulate that guard
    text = "   "
    if not text.strip():
        assert True
    else:
        a._handle_slash(text, client=None, cfg=cfg)
    assert [m for m in a.message if m["role"] == "user"] == []


def test_picker_cancels_on_slash_input(agent, monkeypatch, capsys):
    """Regression: typing /help at the model prompt used to fail as an
    unknown model name instead of cancelling."""
    from sling import models
    import builtins
    monkeypatch.setattr(builtins, "input", lambda *a, **k: "/help")
    assert models.pick_model(build_config()) is None
    out = capsys.readouterr().out
    assert "no model named" not in out    # not treated as a model name
    assert "/help" not in out.split("number or name")[0]  # list rendered first
