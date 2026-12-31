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


class _Fn:
    def __init__(self, name, arguments="{}"):
        self.name = name
        self.arguments = arguments


class _Call:
    def __init__(self, name, arguments="{}"):
        self.id = "c1"
        self.function = _Fn(name, arguments)


def _skill_file(tmp, name, body, allowed=None):
    local = tmp / ".sling" / "skills"
    local.mkdir(parents=True, exist_ok=True)
    front = f"---\nname: {name}\ndescription: test\n"
    if allowed is not None:
        front += "allowed_tools:\n" + "".join(f"  - {tool}\n" for tool in allowed)
    front += f"---\n{body}\n"
    (local / f"{name}.md").write_text(front, encoding="utf-8")


def _capture_skill_executor(workspace, monkeypatch, command):
    """Run /skill up to the turn and return the executor the handler built."""
    from dataclasses import replace

    from sling.agent import Result
    from sling.tool.tag import OUTCOME

    tmp, cfg = workspace
    cfg = replace(cfg, session_path=str(tmp / "session.json"))
    monkeypatch.setattr("sling.agent.CONFIG", cfg, raising=False)
    captured = {}

    def fake_run(self, client, executer, cfg=None):
        captured["ex"] = executer
        return Result(OUTCOME.COMPLETED, 0, 0, 0, {}, {}, 0, 0, 0, 0.0)

    monkeypatch.setattr(SlingAgent, "_run_turn", fake_run)
    agent = SlingAgent(TOOLS, cfg=cfg)
    assert agent._handle_slash(command, client=object(), cfg=cfg) is True
    return captured["ex"], cfg


def test_skill_allowed_tools_are_enforced(workspace, monkeypatch):
    """A skill that lists read_file and grep_file must not run anything else,
    and the model must see a one-line whitelist error."""
    tmp, _ = workspace
    _skill_file(tmp, "ro", "BODY $ARGUMENTS", ["read_file", "grep_file"])
    ex, cfg = _capture_skill_executor(workspace, monkeypatch, "/skill ro src")
    blocked = ex.execute_tool(
        _Call("run_bash", '{"command": "pwd"}'), cfg=cfg)
    assert not blocked.ok
    assert blocked.tag == "denied"
    assert blocked.content == "[denied]: skill 'ro' only allows: read_file, grep_file"
    assert "\n" not in blocked.content
    allowed = ex.execute_tool(
        _Call("read_file", '{"file_path": "missing-for-whitelist.txt"}'), cfg=cfg)
    assert allowed.tag != "denied"
    assert "run_bash" not in ex.regis and "write_file" not in ex.regis


def test_empty_allowed_tools_keeps_full_registry(workspace, monkeypatch):
    """No allowed_tools frontmatter (and an empty list) means every tool."""
    tmp, _ = workspace
    _skill_file(tmp, "open", "BODY $ARGUMENTS", None)
    ex, _cfg = _capture_skill_executor(workspace, monkeypatch, "/skill open src")
    assert set(ex.regis) == {t.name for t in TOOLS}

    _skill_file(tmp, "open", "BODY $ARGUMENTS", [])
    ex_empty, _cfg = _capture_skill_executor(workspace, monkeypatch, "/skill open src")
    assert set(ex_empty.regis) == {t.name for t in TOOLS}


def test_unknown_allowed_tool_names_are_ignored(workspace, monkeypatch):
    tmp, _ = workspace
    _skill_file(tmp, "ro", "BODY $ARGUMENTS", ["read_file", "not_a_tool"])
    ex, cfg = _capture_skill_executor(workspace, monkeypatch, "/skill ro src")
    assert set(ex.regis) == {"read_file"}
    blocked = ex.execute_tool(_Call("grep_file", "{}"), cfg=cfg)
    assert blocked.tag == "denied"
    assert "read_file" in blocked.content and "not_a_tool" in blocked.content
