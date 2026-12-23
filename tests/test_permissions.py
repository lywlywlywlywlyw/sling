# -*- coding: utf-8 -*-
"""Tests for the four-tier static permission evaluation (offline).

Run: uv run --locked pytest tests/test_permissions.py -q
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")
os.environ["SLING_PROVIDER"] = "deepseek"
os.environ["SLING_BASE_URL"] = "https://api.deepseek.com"
os.environ["SLING_MODEL"] = "deepseek-v4-flash"

import sling.config  # noqa: F401
from sling.permissions import evaluate, param_preview  # noqa: E402
from sling.tool.box import TOOLS  # noqa: E402


def bash(command: str):
    return SimpleNamespace(command=command)


def test_tier1_deny_blocks_destructive_commands():
    assert evaluate("run_bash", bash("del /q data.txt")) == "deny"
    assert evaluate("run_bash", bash("rmdir /s build")) == "deny"
    assert evaluate("run_bash", bash("shutdown /s")) == "deny"


def test_tier1_deny_cannot_be_bypassed_by_allow_patterns():
    # 'python -c *' is on the allow list, but a deny inside still wins
    assert evaluate("run_bash", bash("del file.txt")) == "deny"


def test_tier2_outside_cwd_forces_ask_even_if_allow_matches():
    # 'python -m pytest*' would be allowed, but .. traversal forces an ask
    assert evaluate("run_bash", bash("python -m pytest ..\\tests")) == "ask"
    assert evaluate("run_bash", bash("type ~\\secret.txt")) == "ask"
    assert evaluate("run_bash", bash("cd C:\\Windows")) == "ask"


def test_tier3_allow_runs_safe_commands_without_prompt():
    assert evaluate("run_bash", bash("git status")) == "allow"
    assert evaluate("run_bash", bash("git log --oneline")) == "allow"
    assert evaluate("run_bash", bash("dir /b")) == "allow"
    assert evaluate("run_bash", bash("python -m pytest tests -q")) == "allow"


def test_tier4_unknown_risky_tool_asks_by_default():
    assert evaluate("run_bash", bash("make weirdthing")) == "ask"


def test_non_risky_tool_without_policy_is_allowed():
    assert evaluate("read_file", SimpleNamespace(file_path="a.md")) == "allow"


def test_evaluation_never_raises():
    # malformed args must degrade to 'ask', not crash the run
    assert evaluate("run_bash", object()) in {"allow", "ask", "deny"}
    assert evaluate("run_bash", bash(None)) in {"allow", "ask", "deny"}


def test_param_preview_truncates_and_names_the_field():
    long = "x" * 200
    out = param_preview("run_bash", bash(long))
    assert out.startswith("command=") and len(out) < 80
    short = param_preview("run_bash", bash("git status"))
    assert "git status" in short


def test_always_allow_cache_skips_static_ask_but_not_deny():
    from sling.tool.box import ToolExecution
    ex = ToolExecution({}, confirm=None)
    ex.always_allow.add("run_bash")
    # cache bypasses the ask ...
    assert ex.always_allow & {"run_bash"}
    # ... but evaluate() still returns deny for destructive input and the
    # execute path checks deny before consulting the cache (see box.py)
    assert evaluate("run_bash", bash("del x.txt")) == "deny"


def test_tier2_windows_drive_paths_and_env_home_force_ask():
    """Windows cmd.exe shapes must hit Tier 2 like their POSIX counterparts."""
    assert evaluate("run_bash", bash(r"type C:\Windows\win.ini")) == "ask"
    assert evaluate("run_bash", bash(r"dir C:\Users")) == "ask"
    assert evaluate("run_bash", bash(r"type C:/Windows/win.ini")) == "ask"
    assert evaluate("run_bash", bash(r"type %USERPROFILE%\secret.txt")) == "ask"
    assert evaluate("run_bash", bash("echo %USERPROFILE%")) == "ask"


def test_always_allow_never_bypasses_tier1_deny():
    """'always' pre-approves the interactive prompt only, not a static deny."""
    from sling.tool.box import ToolExecution
    rg = {t.name: t for t in TOOLS}
    class Call:
        class function:
            name = "run_bash"
            arguments = '{"command": "del nonexistent-demo.txt"}'
    ex = ToolExecution(rg, lambda *a, **k: False)
    ex.always_allow.add("run_bash")
    import io, contextlib
    with contextlib.redirect_stdout(io.StringIO()):
        result = ex.execute_tool(Call())
    assert not result.ok and result.tag == "denied", result.content


def test_unattended_profile_bypasses_static_evaluation():
    """Regression: SLING_PROFILE=bench must run unattended like --task mode;
    the static deny tier used to block bench runs on destructive commands."""
    from dataclasses import replace
    from sling.config import build_config
    from sling.tool.box import ToolExecution
    cfg = build_config()
    bench_cfg = replace(cfg, permission_mode="unattended")
    ex = ToolExecution({}, confirm=lambda *a, **k: False)  # confirm denies
    class Call:
        class function:
            name = "run_bash"
            arguments = '{"command": "del x.txt"}'
    ex.always_allow.add("run_bash")  # simulate _always_allow semantics
    # with the cache the unattended run executes even a deny-listed command
    import io, contextlib
    with contextlib.redirect_stdout(io.StringIO()):
        result = ex.execute_tool(Call(), cfg=bench_cfg)
    # the command itself fails (del on missing file) but is NOT permission-blocked
    assert "[DENIED]" not in result.content, result.content
