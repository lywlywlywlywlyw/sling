# -*- coding: utf-8 -*-
"""Tests for `sling login` credential storage (offline, no network).

Run: uv run --locked pytest tests/test_credentials.py -q
"""
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")
os.environ["SLING_PROVIDER"] = "deepseek"
os.environ["SLING_BASE_URL"] = "https://api.deepseek.com"
os.environ["SLING_MODEL"] = "deepseek-v4-flash"

from sling import credentials as cred  # noqa: E402


@pytest.fixture()
def store(tmp_path, monkeypatch):
    """Redirect the credentials file into a temp dir and clear key env vars.

    Importing sling.config first matters: its module-level load_dotenv() reads
    the workspace .env (the developer's real key) into os.environ; clearing
    the variables afterwards is the only way to test the fallback order."""
    import sling.config  # noqa: F401  (triggers the workspace .env load)
    monkeypatch.setattr(cred, "CREDENTIALS_DIR", tmp_path)
    monkeypatch.setattr(cred, "CREDENTIALS_PATH", tmp_path / "credentials.json")
    saved = {name: os.environ.get(name) for name in
             ("SLING_API_KEY", "DEEPSEEK_API_KEY", "SLING_BASE_URL", "SLING_MODEL",
              "SLING_SUB_MODEL", "SLING_PROVIDER", "SLING_REASONING_EFFORT")}
    for name in saved:
        os.environ.pop(name, None)
    yield tmp_path / "credentials.json"
    for name, value in saved.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


class Args:
    """Minimal namespace matching the `sling login` argparse subparser."""
    command = "login"
    key = None
    base_url = None
    model = None
    sub_model = None
    provider = None
    reasoning_effort = None


def test_save_load_roundtrip(store):
    cred.save_credentials({"api_key": "sk-abc123", "model": "GLM-5.3-Flash"})
    data = cred.load_credentials()
    assert data == {"api_key": "sk-abc123", "model": "GLM-5.3-Flash"}
    text = store.read_text(encoding="utf-8")
    assert json.loads(text)["api_key"] == "sk-abc123"


def test_load_missing_or_corrupt_returns_empty(store):
    assert cred.load_credentials() == {}
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text("not json{", encoding="utf-8")
    assert cred.load_credentials() == {}


def test_mask_hides_most_of_the_key():
    assert cred.mask(None) == "not set"
    assert cred.mask("sk-abc123456789") == "sk-abc...6789"
    assert "sk-abc123456789" not in cred.mask("sk-abc123456789")


def test_apply_credentials_fills_missing_env(store):
    cred.save_credentials({"api_key": "sk-login-key", "model": "m-login",
                           "base_url": "https://login.example/v1"})
    cred.apply_credentials()
    assert os.environ["SLING_API_KEY"] == "sk-login-key"
    assert os.environ["SLING_MODEL"] == "m-login"
    assert os.environ["SLING_BASE_URL"] == "https://login.example/v1"


def test_apply_credentials_never_overrides_real_env(store):
    os.environ["SLING_API_KEY"] = "sk-env-wins"
    os.environ["SLING_MODEL"] = "m-env"
    cred.save_credentials({"api_key": "sk-login-key", "model": "m-login"})
    cred.apply_credentials()
    assert os.environ["SLING_API_KEY"] == "sk-env-wins"
    assert os.environ["SLING_MODEL"] == "m-env"


def test_apply_credentials_noop_when_env_key_present(store):
    os.environ["DEEPSEEK_API_KEY"] = "sk-deepseek-env"
    cred.save_credentials({"api_key": "sk-login-key"})
    cred.apply_credentials()
    assert "SLING_API_KEY" not in os.environ  # left for the env key to win


def test_apply_credentials_noop_without_stored_key(store):
    cred.apply_credentials()
    assert "SLING_API_KEY" not in os.environ


def test_config_api_key_prefers_env_then_credentials_then_key_env(store):
    from sling.config import build_config

    # credentials only
    cred.save_credentials({"api_key": "sk-login"})
    cfg = build_config()
    assert cfg.api_key == "sk-login"

    # a real environment variable outranks the credentials file
    os.environ["SLING_API_KEY"] = "sk-env"
    cfg = build_config()
    assert cfg.api_key == "sk-env"
    os.environ.pop("SLING_API_KEY", None)

    # DEEPSEEK_API_KEY (api_key_env) still works as the last fallback
    os.environ["DEEPSEEK_API_KEY"] = "sk-deepseek"
    cfg = build_config()
    assert cfg.api_key == "sk-deepseek"
    os.environ.pop("DEEPSEEK_API_KEY", None)


def test_login_cmd_saves_key_and_settings(store, capsys):
    args = Args()
    args.key = "sk-new-key"
    args.base_url = "https://api.example.com/v1"
    args.provider = "openai"
    args.model = "GLM-5.3-Flash"
    with patch("builtins.input", side_effect=AssertionError("input not expected with flags")):
        code = cred.login_cmd(args)
    assert code == 0
    data = cred.load_credentials()
    assert data["api_key"] == "sk-new-key"
    assert data["base_url"] == "https://api.example.com/v1"
    assert data["provider"] == "openai"
    assert data["model"] == "GLM-5.3-Flash"
    out = capsys.readouterr().out
    assert "sk-new-key" not in out          # the key must never be echoed
    assert cred.mask("sk-new-key") in out


def test_login_cmd_keeps_stored_value_on_empty_input(store, capsys):
    cred.save_credentials({"api_key": "sk-old", "model": "m-old"})
    args = Args()
    with patch("builtins.input", return_value=""), \
         patch("getpass.getpass", return_value=""):
        code = cred.login_cmd(args)
    assert code == 0
    data = cred.load_credentials()
    assert data["api_key"] == "sk-old"       # kept, not wiped
    assert data["model"] == "m-old"


def test_login_cmd_reads_hidden_key_prompt(store, capsys):
    args = Args()
    # stdin is not a TTY under pytest, so the hidden prompt is skipped and the
    # run fails; patching isatty re-enables the getpass path
    with patch("getpass.getpass", return_value="sk-typed"), \
         patch("builtins.input", return_value=""), \
         patch("sys.stdin.isatty", return_value=True):
        code = cred.login_cmd(args)
    assert code == 0
    assert cred.load_credentials()["api_key"] == "sk-typed"


def test_login_cmd_rejects_bad_provider(store):
    args = Args()
    args.key = "sk-x"
    args.provider = "azure"
    with patch("builtins.input", return_value=""):
        code = cred.login_cmd(args)
    assert code == 2
    assert cred.load_credentials() == {}     # nothing half-saved


def test_login_cmd_fails_without_key(store, capsys):
    args = Args()
    with patch("getpass.getpass", return_value=""), \
         patch("builtins.input", return_value=""), \
         patch("sys.stdin.isatty", return_value=True):
        code = cred.login_cmd(args)
    assert code == 1
    assert not store.exists()


def test_logout_removes_file(store, capsys):
    cred.save_credentials({"api_key": "sk-x"})
    assert store.exists()
    assert cred.logout_cmd() == 0
    assert not store.exists()
    assert cred.logout_cmd() == 0            # idempotent when already gone


def test_status_reports_login_as_source(store, capsys):
    cred.save_credentials({"api_key": "sk-login-key", "model": "m"})
    assert cred.status_cmd() == 0
    out = capsys.readouterr().out
    assert "credentials.json" in out and "present" in out
    assert cred.mask("sk-login-key") in out
    assert "sk-login-key" not in out.replace(cred.mask("sk-login-key"), "")


def test_status_reports_environment_as_source(store, capsys):
    os.environ["SLING_API_KEY"] = "sk-env-key"
    cred.save_credentials({"api_key": "sk-login-key"})
    assert cred.status_cmd() == 0
    out = capsys.readouterr().out
    assert "environment" in out


def test_status_reports_env_file_as_source(store, tmp_path, capsys, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("DEEPSEEK_API_KEY=sk-dotenv\n", encoding="utf-8")
    monkeypatch.setattr("dotenv.find_dotenv", lambda usecwd=True: str(env_file))
    # a usable key source is reported with exit code 0
    assert cred.status_cmd() == 0
    out = capsys.readouterr().out
    assert ".env" in out and "sk-dotenv" not in out


def test_status_fails_when_no_key_anywhere(store, capsys, monkeypatch):
    monkeypatch.setattr("dotenv.find_dotenv", lambda usecwd=True: "")
    assert cred.status_cmd() == 1
    out = capsys.readouterr().out
    assert "none" in out


def test_main_routes_login_without_config_import(store, monkeypatch, capsys):
    """`sling login` must work even when no key is configured anywhere —
    it cannot crash on the config-module import-time check."""
    from sling import main as main_mod
    monkeypatch.setattr(sys, "argv", ["sling", "login", "--key", "sk-router"])
    with pytest.raises(SystemExit) as excinfo:
        main_mod.main()
    assert excinfo.value.code == 0
    assert cred.load_credentials()["api_key"] == "sk-router"

    monkeypatch.setattr(sys, "argv", ["sling", "logout"])
    with pytest.raises(SystemExit) as excinfo:
        main_mod.main()
    assert excinfo.value.code == 0
    assert cred.load_credentials() == {}
