# -*- coding: utf-8 -*-
"""Tests for AGENTS.md project-instruction injection (offline).

Run: uv run --locked pytest tests/test_agents_md.py -q
"""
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

import sling.config  # noqa: F401  (triggers the workspace .env load)
from sling.agent import AGENTS_FILE, AGENTS_MAX_CHARS, load_agents_file  # noqa: E402
from sling.config import build_config, rebind_config  # noqa: E402


@pytest.fixture()
def workspace(tmp_path, monkeypatch):
    """Point the config at an empty temp workspace."""
    monkeypatch.setenv("SLING_WORK_SPACE", str(tmp_path))
    cfg = build_config()
    monkeypatch.setattr("sling.agent.CONFIG", cfg, raising=False)
    yield tmp_path, cfg
    rebind_config(cli_model="deepseek-v4-flash", cli_provider="deepseek")


def test_missing_file_returns_empty(workspace):
    _, cfg = workspace
    assert load_agents_file(cfg) == ""


def test_present_file_is_wrapped_with_header(workspace):
    tmp, cfg = workspace
    (tmp / AGENTS_FILE).write_text("Always answer in Chinese.", encoding="utf-8")
    out = load_agents_file(cfg)
    assert "Always answer in Chinese." in out
    assert AGENTS_FILE in out          # header names the file
    assert "precedence" in out         # and states the override rule


def test_blank_file_returns_empty(workspace):
    tmp, cfg = workspace
    (tmp / AGENTS_FILE).write_text("   \n\n  ", encoding="utf-8")
    assert load_agents_file(cfg) == ""


def test_oversized_file_is_truncated(workspace):
    tmp, cfg = workspace
    (tmp / AGENTS_FILE).write_text("x" * (AGENTS_MAX_CHARS + 500), encoding="utf-8")
    out = load_agents_file(cfg)
    assert "...[truncated]" in out
    assert len(out) < AGENTS_MAX_CHARS + 600


def test_agent_injects_second_system_message(workspace):
    from sling.agent import SlingAgent
    from sling.tool.box import TOOLS
    tmp, cfg = workspace
    (tmp / AGENTS_FILE).write_text("Use uv, never pip.", encoding="utf-8")
    agent = SlingAgent(TOOLS, cfg=cfg)
    assert len(agent.system) == 2
    assert agent.system[0]["content"] == cfg.system_prompt   # base prompt intact
    assert "Use uv, never pip." in agent.system[1]["content"]
    assert agent.message == agent.system                     # history starts from it


def test_agent_without_file_has_single_system_message(workspace):
    from sling.agent import SlingAgent
    from sling.tool.box import TOOLS
    _, cfg = workspace
    agent = SlingAgent(TOOLS, cfg=cfg)
    assert len(agent.system) == 1
    assert agent.system[0]["content"] == cfg.system_prompt


def test_unreadable_file_returns_empty(workspace, monkeypatch):
    _, cfg = workspace
    path = cfg.work_space / AGENTS_FILE
    path.write_text("secret", encoding="utf-8")

    def boom(*args, **kwargs):
        raise OSError("denied")

    monkeypatch.setattr(Path, "read_text", boom)
    assert load_agents_file(cfg) == ""
