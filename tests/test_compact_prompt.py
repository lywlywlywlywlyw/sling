# -*- coding: utf-8 -*-
"""Tests for the six-section compaction prompt (offline).

Run: uv run --locked pytest tests/test_compact_prompt.py -q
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
from sling.compact import CompactContent  # noqa: E402


def test_prompt_has_six_sections():
    c = CompactContent()
    old = [{"role": "user", "content": "hello"}]
    prompt = c._get_user(old)
    for section in ("1. Original Goal", "2. Completed Steps",
                    "3. Key Constraints & Discoveries", "4. Current File State",
                    "5. Remaining TODOs", "6. Critical Data"):
        assert section in prompt


def test_prompt_demands_verbatim_data():
    c = CompactContent()
    prompt = c._get_user([{"role": "user", "content": "x"}])
    assert "verbatim" in prompt
    assert "Be concise" in prompt


def test_prompt_includes_serialized_history():
    c = CompactContent()
    old = [{"role": "user", "content": "the secret phrase is FOOTBALL"}]
    prompt = c._get_user(old)
    assert "the secret phrase is FOOTBALL" in prompt
    assert "[user]" in prompt
