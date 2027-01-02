# -*- coding: utf-8 -*-
"""--task has nobody to ask, so calls that need approval are refused unless
--approve-all is passed (offline).

Run: uv run --locked pytest tests/test_task_approval.py -q
"""
import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")
os.environ["SLING_PROVIDER"] = "deepseek"
os.environ["SLING_BASE_URL"] = "https://api.deepseek.com"
os.environ["SLING_MODEL"] = "deepseek-v4-flash"

from sling import config, credentials, main as cli  # noqa: E402
from sling.agent import SlingAgent  # noqa: E402

RISKY_CALLS = {
    "run_bash": {"command": "make weirdthing"},
    "run_sandbox": {"command": "python demo.py"},
    "run_subagent": {"task_description": "demo", "prompt": "demo", "agent_type": "explore_agent"},
}
NEEDS_APPROVAL = RISKY_CALLS["run_bash"]
DENY_LISTED = {"command": "shutdown /s"}
KNOWN_SAFE = {"command": "git status"}


@pytest.fixture()
def run_cli(tmp_path, monkeypatch):
    """Run the real command line with one scripted tool call. The tool is
    replaced by a recorder, so nothing is ever executed."""
    def run(arguments, *flags, name="run_bash", **cfg_changes):
        ran, results = [], []

        def one_call(self, client, executer, cfg):
            tool = replace(executer.regis[name],
                           function=lambda args: ran.append(name) or "done")
            executer.regis = {name: tool}
            call = SimpleNamespace(function=SimpleNamespace(
                name=name, arguments=json.dumps(arguments)))
            results.append(executer.execute_tool(call, cfg=cfg))
            return SimpleNamespace(outcome="completed")

        cfg = replace(config.CONFIG, work_space=tmp_path,
                      session_path=tmp_path / "session.json", **cfg_changes)
        monkeypatch.setattr(config, "CONFIG", cfg)
        monkeypatch.setattr(credentials, "apply_credentials", lambda: None)
        monkeypatch.setattr(SlingAgent, "_run_turn", one_call)
        monkeypatch.setattr(SlingAgent, "dump_run", lambda *a, **k: None)
        monkeypatch.setattr(sys, "argv", ["sling", "--task", "demo", *flags])
        with pytest.raises(SystemExit) as exit_info:
            cli.main()
        assert exit_info.value.code == 0
        return results[0], ran
    return run


@pytest.mark.parametrize("name", RISKY_CALLS)
def test_task_refuses_calls_that_need_approval(run_cli, capsys, name):
    result, ran = run_cli(RISKY_CALLS[name], name=name)
    assert ran == []
    assert not result.ok and result.tag == "denied"
    assert len(result.content.splitlines()) == 1
    assert "--approve-all" in result.content
    assert "[--approve-all]" not in capsys.readouterr().out


@pytest.mark.parametrize("name", RISKY_CALLS)
def test_approve_all_runs_them_and_says_so(run_cli, capsys, name):
    result, ran = run_cli(RISKY_CALLS[name], "--approve-all", name=name)
    assert result.ok and ran == [name]
    lines = capsys.readouterr().out.splitlines()
    assert "[sling]: profile" in lines[0]  # telemetry consumers read this line first
    assert sum("[--approve-all]" in line for line in lines) == 1


@pytest.mark.parametrize("flags", [[], ["--approve-all"]])
def test_deny_list_blocks_with_or_without_approve_all(run_cli, flags):
    result, ran = run_cli(DENY_LISTED, *flags)
    assert ran == []
    assert not result.ok and "deny policy" in result.content


def test_known_safe_command_needs_no_flag(run_cli):
    result, ran = run_cli(KNOWN_SAFE)
    assert result.ok and ran == ["run_bash"]


def test_bench_profile_needs_no_flag(run_cli):
    result, ran = run_cli(NEEDS_APPROVAL, permission_mode="unattended")
    assert result.ok and ran == ["run_bash"]


def test_approve_all_without_task_is_an_error(monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_agent", lambda args: pytest.fail("the agent must not start"))
    monkeypatch.setattr(sys, "argv", ["sling", "--approve-all"])
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 2
    assert "only works together with --task" in capsys.readouterr().err
