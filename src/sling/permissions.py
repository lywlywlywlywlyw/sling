"""Static, four-tier permission evaluation before the human is asked.

Borrowed from KamaClaude's permission policy and adapted to sling's tools
(cmd.exe on Windows) and config shape:

    Tier 1  deny patterns        -> reject outright, not bypassable by caches
    Tier 2  dangerous heuristics -> always ASK, allow-patterns cannot skip it
    Tier 3  allow patterns       -> known-safe shapes run without prompting
    Tier 4  the tool's default   -> risky tools ask, the rest run

Evaluation is synchronous and side-effect free: execute_tool consults it
before falling back to the interactive confirm callback.
"""
import fnmatch
import os
import re
from dataclasses import dataclass, field
from typing import Any

# decision values: 'allow' | 'deny' | 'ask'


@dataclass(frozen = True)
class ToolPolicy:
    default: str
    allow_patterns: tuple[str, ...] = ()
    deny_patterns: tuple[str, ...] = ()


# read-only shapes that never need a prompt (cmd.exe oriented)
_BASH_ALLOW = (
    'dir *', 'type *', 'findstr *', 'git status', 'git log*', 'git diff*',
    'git show*', 'git branch*', 'where *', 'echo *', 'python -c *',
    'python --version', 'pip list', 'python -m pytest*',
)
# the same idea for POSIX shells: sling may run under bash/zsh when the
# workspace or the user's shell is Unix-style, so the safe list must not
# assume cmd.exe. Only appended on os.name == 'posix'.
_BASH_ALLOW_POSIX = (
    'ls *', 'cat *', 'head *', 'tail *', 'grep *', 'find *', 'pwd',
    'wc *', 'which *', 'git status', 'git log*', 'git diff*',
    'git show*', 'git branch*', 'echo *', 'python3 -c *',
    'python3 --version', 'python --version', 'pip list', 'python3 -m pytest*',
    'python -m pytest*',
)
# destructive or escape-shaped commands: refuse outright
_BASH_DENY = (
    'del *', 'rmdir *', 'rd *', 'format *', 'diskpart *', 'reg delete *',
    'reg add *', 'shutdown *', 'taskkill /f*', 'powershell -c*remove-item*',
    'remove-item *', 'certutil -del*',
)
# force a prompt even when an allow pattern matched: anything that leaves the
# workspace or mutates beyond the obvious
_BASH_OUTSIDE_CWD = (
    r'(^|[\s"\'])[A-Za-z]:[\\/]',  # Windows drive path, e.g. C:\ or C:/
    r'(^|\s)/[A-Za-z]:',           # POSIX-style /C: drive path
    r'(^|[\s"\'])~',               # tilde home, quoted or not
    r'(^|[\s"\'])\.\.(/|\\|$|[\s"\'])',  # parent traversal, quoted or not
    r'(^|\s|;|&&|\|\|)cd(\s|$)',   # explicit cd
    r'\$\{?HOME\b', r'\$\{?USERPROFILE\b',
    r'%USERPROFILE%|%HOMEPATH%',   # cmd.exe env-var home references
)

DEFAULT_POLICIES: dict[str, ToolPolicy] = {
    'run_bash': ToolPolicy('ask', _BASH_ALLOW, _BASH_DENY),
    # run_sandbox and run_subagent keep asking: they are heavy by nature
    'run_sandbox': ToolPolicy('ask'),
    'run_subagent': ToolPolicy('ask'),
}
if os.name == 'posix':
    DEFAULT_POLICIES['run_bash'] = ToolPolicy('ask',
                                              _BASH_ALLOW + _BASH_ALLOW_POSIX,
                                              _BASH_DENY)
UNKNOWN_TOOL_DEFAULT = 'ask'

_PREVIEW_KEY = {'run_bash': 'command', 'run_sandbox': 'command',
                'write_file': 'file_path', 'edit_file': 'file_path'}
_PREVIEW_MAX = 60

_OUTSIDE_RE = [re.compile(p) for p in _BASH_OUTSIDE_CWD]


def param_preview(name: str, args: Any) -> str:
    """A short human-readable summary of the arguments for approval prompts."""
    key = _PREVIEW_KEY.get(name)
    value = getattr(args, key, None) if key else None
    if value is None:
        value = str(args)
    text = str(value)
    if len(text) > _PREVIEW_MAX:
        text = text[:_PREVIEW_MAX] + '...'
    return f'{key}={text!r}' if key else text


def _matched(patterns: tuple[str, ...], command: str) -> bool:
    lowered = command.lower()
    return any(fnmatch.fnmatch(lowered, p.lower()) for p in patterns)


def evaluate(name: str, args: Any, policy: ToolPolicy | None = None,
             risky: bool = False) -> str:
    """Return 'allow' | 'deny' | 'ask' for a tool call. Never throws: an
    evaluation failure must not crash the run, 'ask' is the safe answer."""
    try:
        if policy is None:
            policy = DEFAULT_POLICIES.get(name)
        if policy is None:
            return 'ask' if risky else 'allow'

        command = str(getattr(args, 'command', '') or '')

        # Tier 1: explicit deny
        if command and _matched(policy.deny_patterns, command):
            return 'deny'

        # Tier 2: outside-workspace heuristics force a prompt, allow lists
        # cannot skip them
        if command and any(r.search(command) for r in _OUTSIDE_RE):
            return 'ask'

        # Tier 3: known-safe shapes
        if command and _matched(policy.allow_patterns, command):
            return 'allow'

        # Tier 4: the tool's default
        if policy.default == 'allow':
            return 'allow'
        return 'ask' if (risky or policy.default == 'ask') else 'allow'
    except Exception:
        return 'ask'
