#!/usr/bin/env python3
"""Scan git-indexed files for sensitive filenames, secrets, and private paths.

Stdlib only. Gates commits in CI before tests run; does not modify git history.
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys

# Legitimate repository files whose names match a sensitive filename rule.
ALLOWED_FILES = frozenset({
    "src/sling/credentials.py",
    "tests/test_credentials.py",
})

# Synthetic usernames allowed in home-path examples and test fixtures.
SYNTHETIC_USERS = frozenset({
    "example",
    "user",
    "username",
    "yourname",
    "your-name",
    "you",
    "placeholder",
    "testuser",
    "dummy",
})

FILENAME_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("jsonl file", re.compile(r"\.jsonl$", re.IGNORECASE)),
    ("sqlite database", re.compile(r"\.sqlite[^/]*$", re.IGNORECASE)),
    ("log file", re.compile(r"\.log$", re.IGNORECASE)),
    ("dotenv file", re.compile(r"(?:^|/)\.env[^/]*$", re.IGNORECASE)),
    ("credentials file", re.compile(r"(?:^|/)[^/]*credentials[^/]*$", re.IGNORECASE)),
    ("private key/certificate file", re.compile(r"\.(?:pem|pfx|key)$", re.IGNORECASE)),
    ("session file", re.compile(r"(?:^|/)sess_[^/]*\.json$", re.IGNORECASE)),
)

# Coarse POSIX ERE passed to `git grep --cached -I -n -E` as a fast pre-filter.
_GREP_PATTERN = "|".join((
    r"sk-[A-Za-z0-9_-]{20,}",
    r"ghp_[A-Za-z0-9]{26,}",
    r"github_pat_[A-Za-z0-9_]{28,}",
    r"AKIA[A-Z0-9]{16}",
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
    r"/(Users|home)/[A-Za-z0-9._-]+/",
    r"[A-Za-z]:\\+Users\\+[A-Za-z0-9._-]+\\+",
))

CONTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "API key (sk-...)",
        re.compile(r"(?<![A-Za-z0-9_-])sk-(?=[a-z_-]{0,200}[A-Z0-9])[A-Za-z0-9_-]{20,}"),
    ),
    (
        "GitHub token (ghp_...)",
        re.compile(r"(?<![A-Za-z0-9_])ghp_[A-Za-z0-9]{26,}"),
    ),
    (
        "GitHub PAT (github_pat_...)",
        re.compile(r"(?<![A-Za-z0-9_])github_pat_[A-Za-z0-9_]{28,}"),
    ),
    (
        "AWS access key (AKIA...)",
        re.compile(r"(?<![A-Za-z0-9])AKIA[A-Z0-9]{16}(?![A-Za-z0-9])"),
    ),
    (
        "private key header",
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    ),
)

HOME_PATH_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "home directory path",
        re.compile(r"(?<![A-Za-z0-9_])/(?:Users|home)/([A-Za-z0-9._-]+)/"),
    ),
    (
        "Windows home directory path",
        re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:\\{1,2}Users\\{1,2}([A-Za-z0-9._-]+)\\{1,2}"),
    ),
)


def _run_git(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def list_indexed_files(cwd: Path | None = None) -> list[str]:
    proc = _run_git(["ls-files", "-z"], cwd=cwd)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "git ls-files failed")
    return [path for path in proc.stdout.split("\0") if path]


def scan_filenames(files: list[str]) -> list[str]:
    findings: list[str] = []
    for path in files:
        if path in ALLOWED_FILES:
            continue
        for label, pattern in FILENAME_PATTERNS:
            if pattern.search(path):
                findings.append(f"{path}: sensitive filename ({label})")
                break
    return findings


def scan_contents(cwd: Path | None = None) -> list[str]:
    proc = _run_git(["grep", "--cached", "-I", "-n", "-E", _GREP_PATTERN], cwd=cwd)
    if proc.returncode == 1 and not proc.stdout:
        return []
    if proc.returncode not in (0, 1):
        raise RuntimeError(proc.stderr.strip() or "git grep failed")

    findings: list[str] = []
    for raw_line in proc.stdout.splitlines():
        parts = raw_line.split(":", 2)
        if len(parts) != 3:
            continue
        path, lineno, text = parts

        for label, pattern in CONTENT_PATTERNS:
            if pattern.search(text):
                findings.append(f"{path}:{lineno}: {label}")

        for label, pattern in HOME_PATH_PATTERNS:
            for match in pattern.finditer(text):
                if match.group(1).lower() not in SYNTHETIC_USERS:
                    findings.append(f"{path}:{lineno}: {label}")
                    break

    return findings


def scan_repo(cwd: Path | None = None) -> tuple[int, list[str]]:
    files = list_indexed_files(cwd=cwd)
    findings = [*scan_filenames(files), *scan_contents(cwd=cwd)]
    return len(files), findings


def main(cwd: Path | None = None) -> int:
    try:
        file_count, findings = scan_repo(cwd=cwd)
    except RuntimeError as exc:
        print(f"check_sensitive: {exc}", file=sys.stderr)
        return 2

    if findings:
        print("check_sensitive: sensitive files or patterns detected:", file=sys.stderr)
        for item in findings:
            print(f"  {item}", file=sys.stderr)
        return 1

    print(f"check_sensitive: checked {file_count} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
