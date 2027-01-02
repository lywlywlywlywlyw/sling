# -*- coding: utf-8 -*-
"""Tests for scripts/check_sensitive.py (offline).

Every secret-like token and path below is constructed at runtime so this test
file itself does not trip the scanner.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_sensitive.py"

_SPEC = importlib.util.spec_from_file_location("check_sensitive", SCRIPT)
assert _SPEC and _SPEC.loader
check_sensitive = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check_sensitive)


def _init_repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    return tmp_path


def _stage_file(repo: Path, relpath: str, content: str | bytes = "hello\n") -> None:
    target = repo / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", relpath], cwd=repo, check=True)


def test_current_repo_passes_cleanly():
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "checked " in proc.stdout
    assert " files" in proc.stdout


def test_clean_repo_exits_zero_with_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    repo = _init_repo(tmp_path)
    _stage_file(repo, "README.md", "# clean\n")
    _stage_file(repo, "src/app.py", "print('ok')\n")

    rc = check_sensitive.main(cwd=repo)
    out = capsys.readouterr()

    assert rc == 0
    assert out.out.strip() == "check_sensitive: checked 2 files"
    assert out.err == ""


@pytest.mark.parametrize(
    "filename",
    [
        "trace.jsonl",
        "data/cache.sqlite",
        "data/cache.sqlite3",
        "debug.log",
        ".env",
        ".env.local",
        "config/credentials.json",
        "certs/server.pem",
        "certs/client.pfx",
        "certs/private.key",
        "sess_20260101_abcd.json",
    ],
)
def test_sensitive_filenames_are_flagged(tmp_path: Path, filename: str):
    repo = _init_repo(tmp_path)
    _stage_file(repo, filename, "placeholder\n")

    _, findings = check_sensitive.scan_repo(cwd=repo)

    assert len(findings) == 1
    assert findings[0].startswith(f"{filename}: sensitive filename")


def test_allowlisted_repo_files_are_not_flagged(tmp_path: Path):
    repo = _init_repo(tmp_path)
    _stage_file(repo, "src/sling/credentials.py", "# module\n")
    _stage_file(repo, "tests/test_credentials.py", "# tests\n")

    _, findings = check_sensitive.scan_repo(cwd=repo)

    assert findings == []


@pytest.mark.parametrize(
    "secret",
    [
        "sk-" + "AbCdEf1234567890abcd",
        "sk-" + "proj-Ab12_Cd34_Ef56_Gh78",
        "gh" + "p_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3",
        "github" + "_pat_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4",
        "AKIA" + "IOSFODNN7EXAMPLE",
        "-----" + "BEGIN RSA PRIVATE KEY-----",
        "-----" + "BEGIN PRIVATE KEY-----",
        "/" + "Users" + "/jdoe/projects/sling",
        "/" + "home" + "/jdoe/projects/sling",
        "HOME=" + "/" + "home" + "/jdoe",
        "HOME=" + "C:" + "\\Users" + "\\jdoe",
        "/" + "home" + "/张三/project",
        "C:" + "\\Users" + "\\Jane Doe\\project",
        "C:" + "\\users" + "\\jdoe\\project",
        "C:" + "\\Users" + "\\jdoe\\projects\\sling",
        "C:" + "\\\\Users" + "\\\\jdoe\\\\projects",
    ],
)
def test_sensitive_content_patterns_are_flagged(tmp_path: Path, secret: str):
    repo = _init_repo(tmp_path)
    _stage_file(repo, "fixture.txt", f"line 1\nvalue = {secret}\nline 3\n")

    _, findings = check_sensitive.scan_repo(cwd=repo)

    assert len(findings) == 1
    assert findings[0].startswith("fixture.txt:2:")


def test_color_grep_always_does_not_hide_findings(tmp_path: Path):
    repo = _init_repo(tmp_path)
    subprocess.run(["git", "config", "color.grep", "always"], cwd=repo, check=True)
    token = "sk-" + "test1234567890abcdef"
    _stage_file(repo, "fixture.txt", f"API_KEY={token}\n")

    _, findings = check_sensitive.scan_repo(cwd=repo)

    assert len(findings) == 1
    assert findings[0].startswith("fixture.txt:1:")


def test_filename_preserves_line_number(tmp_path: Path):
    repo = _init_repo(tmp_path)
    token = "sk-" + "test1234567890abcdef"
    _stage_file(repo, "notes_v1.txt", f"header\nAPI_KEY={token}\n")

    _, findings = check_sensitive.scan_repo(cwd=repo)

    assert len(findings) == 1
    assert findings[0].startswith("notes_v1.txt:2:")


@pytest.mark.skipif(os.name == "nt", reason="Windows forbids ':' in filenames")
def test_filename_with_colon_preserves_line_number(tmp_path: Path):
    repo = _init_repo(tmp_path)
    token = "sk-" + "test1234567890abcdef"
    _stage_file(repo, "notes:v1.txt", f"header\nAPI_KEY={token}\n")

    _, findings = check_sensitive.scan_repo(cwd=repo)

    assert len(findings) == 1
    assert findings[0].startswith("notes:v1.txt:2:")


@pytest.mark.parametrize("sep", ["\u2028", "\r"])
def test_unicode_line_separator_and_cr_preserve_record_boundary(tmp_path: Path, sep: str):
    repo = _init_repo(tmp_path)
    token = "sk-" + "test1234567890abcdef"
    payload = f"value={sep}{token}\n".encode("utf-8")
    _stage_file(repo, "fixture.txt", payload)

    _, findings = check_sensitive.scan_repo(cwd=repo)

    assert len(findings) == 1
    assert findings[0].startswith("fixture.txt:1:")


def test_binary_classified_files_are_still_scanned(tmp_path: Path):
    repo = _init_repo(tmp_path)
    token = "sk-" + "test1234567890abcdef"
    _stage_file(repo, "nul_blob.txt", b"prefix\x00" + f"API_KEY={token}\n".encode("utf-8"))
    _stage_file(repo, ".gitattributes", "marked_bin.txt binary\n")
    _stage_file(repo, "marked_bin.txt", f"API_KEY={token}\n")

    _, findings = check_sensitive.scan_repo(cwd=repo)

    assert any(item.startswith("nul_blob.txt:1:") for item in findings)
    assert any(item.startswith("marked_bin.txt:1:") for item in findings)


def test_removing_sensitive_fixture_makes_check_pass(tmp_path: Path):
    repo = _init_repo(tmp_path)
    token = "sk-" + "test1234567890abcdef"
    _stage_file(repo, "fixture.txt", f"API_KEY={token}\n")

    assert check_sensitive.main(cwd=repo) == 1

    subprocess.run(["git", "rm", "-q", "-f", "fixture.txt"], cwd=repo, check=True)
    _stage_file(repo, "clean.txt", "API_KEY=not-a-real-key\n")

    assert check_sensitive.main(cwd=repo) == 0


@pytest.mark.parametrize(
    "benign",
    [
        "task-management-v2-for-the-whole-team",
        "class=sk-loading-spinner-container-wide",
        "/" + "Users" + "/example/project",
        "/" + "Users" + "/username/project",
        "/" + "home" + "/user/project",
        "See " + "/" + "home" + "/user.",
        "/" + "home" + "/$USER/project",
        "/" + "home" + "/${USER}/project",
        "C:" + "\\Users" + "\\%USERNAME%\\project",
        "C:" + "\\Users" + "\\yourname\\project",
        "C:" + "\\Users" + "\\你\\.sling\\credentials.json",
        "-----" + "BEGIN CERTIFICATE-----",
    ],
)
def test_benign_text_and_synthetic_paths_do_not_trip_scanner(tmp_path: Path, benign: str):
    repo = _init_repo(tmp_path)
    _stage_file(repo, "notes.txt", f"{benign}\n")

    _, findings = check_sensitive.scan_repo(cwd=repo)

    assert findings == []
