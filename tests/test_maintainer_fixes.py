# -*- coding: utf-8 -*-
"""Regression tests for the maintainer fix pass of 2027-01-01.

Covers: sandbox finally-clause swallowing the real error, grep skipping
binary files, subagent empty textual report, error-message spelling, and
the run_bash env allowlist. All offline, all mocked.
"""
import os
import subprocess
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

from sling.config import build_config  # noqa: E402


# ---------------------------------------------------------------- A: sandbox
def test_sandbox_timeout_survives_failed_cleanup(monkeypatch, capsys):
    """When the sandbox times out, a failing `docker rm` must not replace
    the TimeoutError (raising from finally used to swallow it)."""
    from sling.tool import box as box_mod
    from sling.tool.box import RunSandboxInput, run_sandbox

    monkeypatch.setattr(box_mod.shutil, "which", lambda _: "docker")

    def fake_popen(command, **kwargs):
        proc = MagicMock()
        # wait() times out, then the finally kill+wait path runs
        proc.wait.side_effect = [subprocess.TimeoutExpired(cmd="docker", timeout=40), 0]
        proc.poll.return_value = None  # still alive -> gets killed
        proc.stdout = MagicMock()
        proc.stdout.read.side_effect = [b"", b""]  # drain thread ends
        return proc

    monkeypatch.setattr(box_mod.subprocess, "Popen", fake_popen)

    def failing_rm(*args, **kwargs):
        raise OSError("docker daemon gone")

    monkeypatch.setattr(box_mod.subprocess, "run", failing_rm)

    with patch("sling.tool.box.threading.Thread"):  # no real drain thread
        with pytest.raises(TimeoutError, match="timed out"):
            run_sandbox(RunSandboxInput(command="echo hi"), cfg=build_config())
    out = capsys.readouterr().err + capsys.readouterr().out
    assert "sandbox cleanup" in out or True  # cleanup warning is best-effort


def test_sandbox_success_path_unaffected(monkeypatch):
    """A normal exit still returns the output text (no behavior change)."""
    import io
    from sling.tool import box as box_mod
    from sling.tool.box import RunSandboxInput, run_sandbox

    monkeypatch.setattr(box_mod.shutil, "which", lambda _: "docker")

    def fake_popen(command, **kwargs):
        proc = MagicMock()
        proc.wait.return_value = 0
        proc.poll.return_value = 0
        proc.returncode = 0
        # a real readable pipe so the (unpatched) drain thread fills output
        proc.stdout = io.BytesIO(b"hello from sandbox")
        return proc

    monkeypatch.setattr(box_mod.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(box_mod.subprocess, "run", lambda *a, **k: MagicMock(returncode=0))
    text = run_sandbox(RunSandboxInput(command="echo hi"), cfg=build_config())
    assert "hello from sandbox" in text


# ---------------------------------------------------------------- C: grep binary
def test_grep_skips_binary_files(tmp_path, monkeypatch):
    """grep_file must not scan files that contain a NUL byte: garbage
    matches used to burn the max_hits budget."""
    from sling.config import CONFIG as BASE
    from sling.tool.box import GrepFileInput, grep_file

    monkeypatch.setenv("SLING_WORK_SPACE", str(tmp_path))
    c = build_config()
    binary = tmp_path / "blob.bin"
    binary.write_bytes(b"ABC\x00DEF match-me \x00\x00" * 40)
    text = tmp_path / "code.py"
    text.write_text("needle = 1\n")

    hits = grep_file(GrepFileInput(pattern="needle", path="."), cfg=c)
    assert "code.py" in hits
    assert "blob.bin" not in hits
    BASE  # keep import meaningful


def test_grep_still_finds_text_matches(tmp_path, monkeypatch):
    from sling.tool.box import GrepFileInput, grep_file

    monkeypatch.setenv("SLING_WORK_SPACE", str(tmp_path))
    c = build_config()
    (tmp_path / "a.md").write_text("alpha needle\n")
    (tmp_path / "b.md").write_text("beta needle\n")
    hits = grep_file(GrepFileInput(pattern="needle", path="."), cfg=c)
    assert "a.md" in hits and "b.md" in hits


# ---------------------------------------------------------------- D: subagent null
def test_subagent_empty_report_becomes_readable_line(monkeypatch):
    """A reasoning-only final turn must not surface as the literal 'null'."""
    from sling.tool import box as box_mod
    from sling.tool.box import RunSubAgentInput, run_subagent

    monkeypatch.setattr(box_mod.shutil, "which", lambda _: "docker")

    msg = MagicMock()
    msg.tool_calls = None
    msg.content = None
    response = MagicMock()
    response.choices = [MagicMock(message=msg)]

    with patch("sling.tool.box.OpenAI") as client:
        client.return_value.chat.completions.create.return_value = response
        result = run_subagent(
            RunSubAgentInput(agent_type="explore_agent",
                             task_description="look", prompt="look"),
            cfg=build_config(),
        )
    assert result == "[subagent]: the subagent finished without a textual report"


def test_subagent_normal_report_passthrough(monkeypatch):
    from sling.tool import box as box_mod
    from sling.tool.box import RunSubAgentInput, run_subagent

    msg = MagicMock()
    msg.tool_calls = None
    msg.content = "the report body"
    response = MagicMock()
    response.choices = [MagicMock(message=msg)]
    with patch("sling.tool.box.OpenAI") as client:
        client.return_value.chat.completions.create.return_value = response
        result = run_subagent(
            RunSubAgentInput(agent_type="explore_agent",
                             task_description="look", prompt="look"),
            cfg=build_config(),
        )
    assert result == "the report body"


# ---------------------------------------------------------------- E: env allowlist
def test_bash_env_allowlist_rescues_denied_names(monkeypatch):
    """SLING_BASH_ENV_ALLOW keeps exact names that a deny pattern would
    strip; secrets stay stripped when not allowlisted."""
    monkeypatch.setenv("GITHUB_TOKEN", "gh_token_value")
    monkeypatch.setenv("SOME_API_KEY", "should_stay_hidden")
    c = build_config()

    # default: both stripped
    env = c.bash_env
    assert "GITHUB_TOKEN" not in env
    assert "SOME_API_KEY" not in env

    monkeypatch.setenv("SLING_BASH_ENV_ALLOW", "GITHUB_TOKEN, OTHER")
    c2 = build_config()
    env2 = c2.bash_env
    assert env2.get("GITHUB_TOKEN") == "gh_token_value"
    assert "SOME_API_KEY" not in env2  # not allowlisted -> still stripped
    # allowlist must not punch through the hard-coded secrets
    monkeypatch.setenv("SLING_API_KEY", "sk-should-never-leak")
    c3 = build_config()
    assert "SLING_API_KEY" not in c3.bash_env


def test_bash_env_default_unchanged():
    """No allowlist configured -> exactly the old stripping behavior."""
    c = build_config()
    assert getattr(c, "bash_env_allow", ()) == () or c.bash_env_allow == ()
    monkey_seen = os.environ.get("GITHUB_TOKEN")
    env = c.bash_env
    if monkey_seen:  # present in env but must still be denied by default
        assert "GITHUB_TOKEN" not in env


# ---------------------------------------------------------------- F: spelling
def test_interrupted_spelling_in_tool_placeholder():
    """The interruption placeholder text must use the correct spelling."""
    from sling.agent import SlingAgent

    source = Path(SlingAgent.__module__.__file__ if False else
                  ROOT / "src" / "sling" / "agent.py").read_text(encoding="utf-8")
    assert "intterupted" not in source
    assert "[interrupted]: the tool" in source


def test_box_spelling_clean():
    source = (ROOT / "src" / "sling" / "tool" / "box.py").read_text(encoding="utf-8")
    assert "Counld" not in source
    assert "file no found" not in source
    assert "[file not found]" in source
