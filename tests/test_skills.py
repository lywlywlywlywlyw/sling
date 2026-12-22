# -*- coding: utf-8 -*-
"""Tests for the Markdown skills system (offline).

Run: uv run --locked pytest tests/test_skills.py -q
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

import sling.config  # noqa: F401
from sling import skills as sk  # noqa: E402
from sling.agent import SlingAgent  # noqa: E402
from sling.config import build_config, rebind_config  # noqa: E402
from sling.tool.box import TOOLS  # noqa: E402


@pytest.fixture()
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SLING_WORK_SPACE", str(tmp_path))
    cfg = build_config()
    monkeypatch.setattr("sling.agent.CONFIG", cfg, raising=False)
    yield tmp_path, cfg
    rebind_config(cli_model="deepseek-v4-flash", cli_provider="deepseek")


def test_builtin_skills_are_discoverable():
    names = {s.name for s in sk.list_skills()}
    assert {"review", "summarize", "fix"} <= names


def test_resolve_finds_builtin_with_tools():
    s = sk.resolve_skill("review")
    assert s is not None and "read_file" in s.allowed_tools
    assert "$ARGUMENTS" in s.prompt_template


def test_project_local_overrides_builtin(workspace):
    tmp, _ = workspace
    local = tmp / ".sling" / "skills"
    local.mkdir(parents=True)
    (local / "review.md").write_text(
        "---\nname: review\ndescription: local one\n---\nLOCAL BODY $ARGUMENTS",
        encoding="utf-8")
    s = sk.resolve_skill("review")
    assert s is not None and s.prompt_template.startswith("LOCAL BODY")
    assert s.description == "local one"


def test_directory_style_skill_is_found(workspace):
    tmp, _ = workspace
    d = tmp / ".sling" / "skills" / "mytool"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: mytool\ndescription: dir form\n---\nBODY", encoding="utf-8")
    s = sk.resolve_skill("mytool")
    assert s is not None and s.prompt_template == "BODY"


def test_render_replaces_arguments():
    s = sk.resolve_skill("review")
    out = sk.render_skill(s, "src/sling/agent.py")
    assert "$ARGUMENTS" not in out and "src/sling/agent.py" in out


def test_malformed_skill_is_skipped_not_fatal(workspace):
    tmp, _ = workspace
    local = tmp / ".sling" / "skills"
    local.mkdir(parents=True)
    (local / "broken.md").write_text("---\nno close", encoding="utf-8")  # no body
    (local / "empty.md").write_text("", encoding="utf-8")
    names = {s.name for s in sk.list_skills()}
    assert "broken" not in names and "empty" not in names


def test_agent_slash_skill_runs_turn(workspace, capsys):
    """The /skill command routes the rendered prompt through the real turn
    machinery; with no client wired it must fail gracefully, not crash."""
    tmp, cfg = workspace
    a = SlingAgent(TOOLS, cfg=cfg)
    # bare /skill lists
    assert a._handle_slash("/skill", client=None, cfg=cfg) is True
    out = capsys.readouterr().out
    assert "review" in out and "fix" in out
    # unknown name is a local error, not a crash
    assert a._handle_slash("/skill nosuch", client=None, cfg=cfg) is True
    assert "no skill named" in capsys.readouterr().out
