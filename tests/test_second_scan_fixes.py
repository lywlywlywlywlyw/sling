# -*- coding: utf-8 -*-
"""Regression tests for the second deep-scan fix pass.

Covers: agent/box spelling, the TUI worker's [ctx]: line filter (the bare
startswith never matched the leading newline / ANSI-wrapped shapes), and the
Tier-2 outside-cwd heuristics missing quoted tilde / quoted parent-traversal
shapes. All offline, all mocked.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")
os.environ["SLING_PROVIDER"] = "deepseek"
os.environ["SLING_BASE_URL"] = "https://api.deepseek.com"
os.environ["SLING_MODEL"] = "deepseek-v4-flash"

from sling.config import build_config  # noqa: E402


# ---------------------------------------------------------------- spelling
def test_agent_done_line_spelling():
    """The exhausted-turns notice must spell 'agent' correctly."""
    source = (ROOT / "src" / "sling" / "agent.py").read_text(encoding="utf-8")
    assert "agnet" not in source
    assert "the agent run out of the turn" in source


def test_box_incomplete_spelling():
    """The subagent exhausted-turns notice must spell 'incomplete'."""
    source = (ROOT / "src" / "sling" / "tool" / "box.py").read_text(encoding="utf-8")
    assert "incompleted" not in source
    assert "the task is incomplete" in source


# ---------------------------------------------------------------- ctx filter
def test_ctx_filter_matches_leading_newline():
    """agent.py prints '\\n[ctx]: ...' — the old startswith check never
    matched because of the leading newline, so ctx lines leaked into the
    TUI chat flow."""
    from sling.tui import is_ctx_line
    assert is_ctx_line("\n[ctx]: 1234 / 100000 tokens, out 456")


def test_ctx_filter_matches_ansi_wrapped_shape():
    """With colors on C.dim wraps the line in ANSI escapes; the filter must
    still recognize it after stripping them."""
    from sling.tui import is_ctx_line
    wrapped = "\n\033[90m[ctx]: 1234 / 100000 tokens, out 456\033[0m"
    assert is_ctx_line(wrapped)


def test_ctx_filter_passes_normal_text_through():
    """Assistant text and unrelated lines must not be swallowed."""
    from sling.tui import is_ctx_line
    assert not is_ctx_line("hello world")
    assert not is_ctx_line("")
    # a mention of [ctx]: mid-text is content, not a stats line
    assert not is_ctx_line("the [ctx]: line prints token usage")
    # bare [ctx]: with no wrapping still matches (the old behavior, kept)
    assert is_ctx_line("[ctx]: 1 / 100000 tokens, out 2")


def test_worker_output_write_filters_ctx_line():
    """The worker's Output class drops ctx lines and emits everything else.

    Output is defined inside agent_worker; reaching it without running the
    worker means re-creating the write logic against the same helper. To
    guarantee drift-free parity, this test parses the actual class body from
    tui.py and asserts it delegates to is_ctx_line.
    """
    source = (ROOT / "src" / "sling" / "tui.py").read_text(encoding="utf-8")
    assert "not is_ctx_line(text)" in source, \
        "Output.write must filter via is_ctx_line (drift guard)"
    # and the helper itself decides, per the unit tests above
    import sling.tui as tui_mod
    assert tui_mod.is_ctx_line("\n[ctx]: 1 / 2 tokens, out 3") is True
    assert tui_mod.is_ctx_line("assistant words") is False


# ------------------------------------------------------- Tier-2 quoted shapes
def _evaluate_bash(command):
    from sling.permissions import evaluate

    class Args:
        pass
    args = Args()
    args.command = command
    return evaluate("run_bash", args, risky=True)


def test_tier2_quoted_tilde_forces_ask():
    """A quoted tilde path slipped past the old (^|\\s)~ pattern and fell
    through to the allow list without a prompt."""
    assert _evaluate_bash("type '~/secret.txt'") == "ask"
    assert _evaluate_bash('type "~/secret.txt"') == "ask"
    # unquoted and bare shapes stay covered
    assert _evaluate_bash("type ~/secret.txt") == "ask"
    assert _evaluate_bash("echo ~") == "ask"


def test_tier2_quoted_parent_traversal_forces_ask():
    """cd ".." slipped past the old (^|\\s).. pattern; quoted quoting is now
    part of the boundary set."""
    assert _evaluate_bash('cd ".."') == "ask"
    assert _evaluate_bash("cd '..'") == "ask"
    # unquoted shapes stay covered
    assert _evaluate_bash("cd ..") == "ask"
    assert _evaluate_bash("cat ../../secrets.txt") == "ask"
    assert _evaluate_bash("cat '..\\secrets.txt'") == "ask"


def test_tier2_quoted_shapes_do_not_block_safe_commands():
    """The widened boundary must not start matching ordinary words or
    filenames that merely contain a tilde or double dot mid-token."""
    assert _evaluate_bash("echo hello world") == "allow"
    assert _evaluate_bash("git log") == "allow"
    assert _evaluate_bash("python -m pytest tests/") == "allow"
    assert _evaluate_bash("dir notes.txt") == "allow"
    assert _evaluate_bash("type file~backup.txt") == "allow"
    assert _evaluate_bash("dir src..backup") == "allow"
