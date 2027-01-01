"""Offline regression test: retry log line must show the limit that applies."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
from openai import RateLimitError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("SLING_API_KEY", "offline-test-key-not-real")

import sling.retry_request as retry_mod  # noqa: E402


def _rate_limit_error():
    request = httpx.Request("POST", "https://api.example.test/v1/chat")
    response = httpx.Response(429, request=request)
    return RateLimitError("rate limited", response=response, body=None)


def test_rate_limit_retry_log_shows_rate_retry_limit(monkeypatch, capsys):
    cfg = SimpleNamespace(
        max_retry=5,
        rate_retry=6,
        retry_base=0.0,
        rate_base=0.0,
        rate_cap=0.0,
    )
    monkeypatch.setattr(retry_mod.time, "sleep", lambda _s: None)

    calls = {"n": 0}

    def always_rate_limited():
        calls["n"] += 1
        raise _rate_limit_error()

    try:
        retry_mod.retry_call(always_rate_limited, cfg=cfg)
    except RateLimitError:
        pass

    out = capsys.readouterr().out
    assert calls["n"] == 6
    assert "1/6 --" in out, out
    assert "/5 --" not in out, out
