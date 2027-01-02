# -*- coding: utf-8 -*-
"""Secrets in tool output must not reach the model context or a session file
(offline). Every key below is made up.

Run: uv run --locked pytest tests/test_redact.py -q
"""
import asyncio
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

from openai.types.chat import ChatCompletionMessage  # noqa: E402

from sling.agent import SlingAgent  # noqa: E402
from sling.compact import CompactContent  # noqa: E402
from sling.config import build_config  # noqa: E402
from sling.tool.block import CLIP  # noqa: E402
from sling.tool.box import (TOOLS, EditFileInput, RunBashInput, ToolExecution,  # noqa: E402
                            WriteFileInput, edit_file, run_bash, write_file)
from sling.tool.redact import MASK  # noqa: E402
from sling.tui import SlingApp  # noqa: E402

KEY = "sk-test1234567890abcdef"
# joined here so secret scanners do not flag this file
FAKE_SECRETS = {
    "sk": KEY,
    "sk-letters": "sk-" + "AbCdEfGhIj" * 3,
    "sk-project": "sk-" + "proj-Ab1_" * 5,
    "github": "gh" + "p_" + "a1B2" * 9,
    "github-fine-grained": "github" + "_pat_" + "a1B2" * 9,
    "aws": "AKIA" + "IOSFODNN7EXAMPLE",
}
BEGIN, END = ("-----" + edge + " RSA PRIVATE KEY-----" for edge in ("BEGIN", "END"))
PEM = [BEGIN, "MIIEfakefakefakefake1234", "fakefakefakefakefake5678", END]


@pytest.fixture()
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("SLING_SESSIONS_DIR", str(tmp_path / "sessions"))
    cfg = replace(build_config(), work_space=tmp_path, session_path=tmp_path / "session.json")
    return SlingAgent(TOOLS, cfg=cfg), cfg


@pytest.mark.parametrize("secret", FAKE_SECRETS.values(), ids=FAKE_SECRETS)
def test_only_the_secret_is_replaced(secret):
    assert CLIP.clip(f"a\nKEY={secret} # mine\nb") == "a\nKEY=[redacted] # mine\nb"


@pytest.mark.parametrize("name, secret", [
    ("Authorization: Bearer ", "abc.DEF-123456789012345"),
    ("aws_secret_access_key = ", "fakeFAKE/+" * 4),
    ('"SecretAccessKey": "', "fakeFAKE/+" * 4),
])
def test_name_in_front_stays_readable(name, secret):
    assert CLIP.clip(f'{name}{secret}"') == f'{name}[redacted]"'


@pytest.mark.parametrize("text", [
    "task sketch skip risk",
    "task-management-v2-for-the-whole-team",
    "class=sk-loading-spinner-container-wide",
    "Bearer authentication is required here",
    "commit 8412f2db64454ef42a7869d26aab7f45a43fb7a5",
    "-----BEGIN CERTIFICATE-----\nMIIEfakefakefakefake1234\n-----END CERTIFICATE-----",
])
def test_ordinary_text_is_untouched(text):
    assert CLIP.clip(text) == text


def test_private_key_keeps_line_count_and_line_numbers():
    numbered = [f"{n:>6}\t{line}" for n, line in enumerate(["before", *PEM, "after"], 1)]
    assert CLIP.clip("\n".join(numbered)).split("\n") == [
        "     1\tbefore", "     2\t[redacted]", "     3\t[redacted]",
        "     4\t[redacted]", "     5\t[redacted]", "     6\tafter"]


def test_private_key_with_old_mac_line_ends():
    assert CLIP.clip("\r".join(PEM)) == "\r".join(["[redacted]"] * 4)


def test_private_key_without_an_end_stops_at_normal_text():
    text = "\n".join([*PEM[:3], "normal words after it"])
    assert CLIP.clip(text) == "[redacted]\n[redacted]\n[redacted]\nnormal words after it"


@pytest.mark.parametrize("secret", ["\n".join(PEM), "\n".join(PEM[:2]), KEY],
                         ids=["pem", "pem-cut", "key-on-its-own-line"])
def test_tool_arguments_stay_valid_json(secret):
    masked = CLIP.clip(json.dumps({"content": f"x\n{secret}", "path": "a.txt"}))
    assert json.loads(masked) == {"content": "x\n[redacted]", "path": "a.txt"}


def test_cuts_never_leave_half_a_key(agent):
    _, cfg = agent
    assert "sk-test" not in CLIP.clip("x" * 30 + " " + KEY, cfg=replace(cfg, clip_limit=40))
    command = RunBashInput(command=f"echo {'x' * 30} {KEY}")
    assert "sk-test" not in run_bash(command, cfg=replace(cfg, bash_limit=40))


def test_turn_masks_context_and_session_file(agent, monkeypatch):
    sling, cfg = agent
    # the trace cuts arguments at 200 characters: put the key across that cut
    arguments = json.dumps({"pattern": "x" * 170 + " " + KEY})
    call = {"id": "call_1", "type": "function",
            "function": {"name": "glob_file", "arguments": arguments}}
    replies = [ChatCompletionMessage(role="assistant", tool_calls=[call]),
               ChatCompletionMessage(role="assistant", content="done")]
    monkeypatch.setattr(sling, "_request_agent", lambda client, cfg: (
        SimpleNamespace(usage=None, choices=[SimpleNamespace(message=replies.pop(0))]), None))
    tool = replace(sling.regis["glob_file"], function=lambda args: f"API_KEY={KEY}")
    sling.message.append({"role": "user", "content": "x" * 50 + " " + KEY})

    result = sling._run_turn(None, ToolExecution({"glob_file": tool}, None, cfg=cfg), cfg=cfg)

    assert result.outcome == "completed"
    output = next(m for m in sling.message if m["role"] == "tool")
    assert output["content"] == "API_KEY=[redacted]"
    saved = cfg.session_path.read_text(encoding="utf-8")
    assert "sk-test" not in saved  # messages, title and trace
    assert json.loads(saved)["messages"][-2]["content"] == "API_KEY=[redacted]"


def test_compaction_masks_prompt_history_and_summary(agent, monkeypatch):
    _, cfg = agent
    compact, prompts = CompactContent(), []
    monkeypatch.setattr(compact, "_request_agent",
                        lambda client, prompt, cfg: prompts.append(prompt) or f"used {KEY}")
    messages = [{"role": "system", "content": "s"},
                {"role": "user", "content": f"key {KEY}"},
                {"role": "assistant", "content": "ok"},
                {"role": "user", "content": "next"}]
    result = compact.compact_content(None, messages, cfg.session_path,
                                     cfg=replace(cfg, recent_keep=1))
    history = cfg.session_path.with_name("sling_history.jsonl").read_text(encoding="utf-8")
    assert "[redacted]" in prompts[0] and "[redacted]" in history
    assert "used [redacted]" in result[1]["content"]
    assert KEY not in prompts[0] + history + json.dumps(result)


def test_migrated_legacy_session_is_masked(tmp_path, monkeypatch):
    monkeypatch.setenv("SLING_SESSIONS_DIR", str(tmp_path / "sessions"))
    (tmp_path / "sling.json").write_text(
        json.dumps([{"role": "user", "content": f"key {KEY}"}]), encoding="utf-8")
    sling = SlingAgent(TOOLS, cfg=replace(build_config(), work_space=tmp_path, session_path=None))
    saved = sling.session_memory.read_text(encoding="utf-8")
    assert "[redacted]" in saved and "sk-test" not in saved


@pytest.fixture()
def no_network(monkeypatch):
    """The TUI asks the endpoint for its model list when it starts."""
    async def no_models(self):
        return
    monkeypatch.setattr(SlingApp, "fetch_models", no_models)


def old_session(path):
    """A file saved before masking existed."""
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({
        "version": 1, "demo": False, "title": "Old", "tokens": 0, "events": [],
        "messages": [{"role": "user", "content": f"key {KEY}"}]}), encoding="utf-8")
    return path


@pytest.mark.parametrize("how", ["resume", "startup"])
def test_old_sessions_are_masked_when_loaded(agent, tmp_path, monkeypatch, how):
    sling, cfg = agent
    path = old_session(tmp_path / "sessions" / "old.json")
    if how == "resume":
        sling._resume_session(path, cfg=cfg)
    else:
        sling.session_memory = path
        monkeypatch.setattr("builtins.input", lambda *_: "yes")
        sling._load_memory(cfg=cfg)
    assert sling.message == [{"role": "user", "content": "key [redacted]"}]


def test_tui_masks_old_sessions_when_loaded(tmp_path, no_network):
    path = old_session(tmp_path / "old.json")

    async def body():
        app = SlingApp(sessions_dir=tmp_path)
        async with app.run_test(size=(120, 40)):
            return app.session["messages"]

    assert asyncio.run(body()) == [{"role": "user", "content": "key [redacted]"}]
    assert KEY not in path.read_text(encoding="utf-8")  # saved again on exit


def masked_call(name, **args):
    """A tool call shaped like the ones the model sends."""
    return SimpleNamespace(function=SimpleNamespace(name=name, arguments=json.dumps(args)))


def sandbox_file(cfg, text):
    """A file inside the writable sandbox, as a path relative to work_space."""
    cfg.sandbox_dir.mkdir(parents=True, exist_ok=True)
    (cfg.sandbox_dir / "notes.txt").write_text(text, encoding="utf-8")
    return "sandbox/notes.txt", cfg.sandbox_dir / "notes.txt"


def test_write_file_refuses_the_redaction_marker(agent):
    """A model that read API_KEY=[redacted] must not save the marker as the value."""
    _, cfg = agent
    with pytest.raises(ValueError) as err:
        write_file(WriteFileInput(file_path="sandbox/notes.txt",
                                  content=f"API_KEY={MASK}\n"), cfg=cfg)
    message = str(err.value)
    assert message.startswith("[redacted marker]: ") and len(message.splitlines()) == 1
    assert not (cfg.sandbox_dir / "notes.txt").exists()


def test_write_file_overwrite_refuses_the_redaction_marker(agent):
    _, cfg = agent
    rel, target = sandbox_file(cfg, f"API_KEY={KEY}\n")
    with pytest.raises(ValueError, match="redaction marker"):
        write_file(WriteFileInput(file_path=rel, content=f"API_KEY={MASK}\n",
                                  overwrite=True), cfg=cfg)
    assert target.read_text(encoding="utf-8") == f"API_KEY={KEY}\n"  # the key survives


def test_write_file_still_writes_text_without_the_marker(agent):
    _, cfg = agent
    ok = write_file(WriteFileInput(file_path="sandbox/notes.txt",
                                   content="API_KEY=placeholder\n"), cfg=cfg)
    assert "Created" in ok
    assert (cfg.sandbox_dir / "notes.txt").read_text(encoding="utf-8") == "API_KEY=placeholder\n"


def test_edit_file_refuses_a_new_string_with_the_redaction_marker(agent):
    _, cfg = agent
    rel, target = sandbox_file(cfg, f"API_KEY={KEY}\nOTHER=1\n")
    with pytest.raises(ValueError) as err:
        edit_file(EditFileInput(file_path=rel, old_string="OTHER=1",
                                new_string=f"OTHER={MASK}"), cfg=cfg)
    message = str(err.value)
    assert message.startswith("[redacted marker]: ") and len(message.splitlines()) == 1
    assert target.read_text(encoding="utf-8") == f"API_KEY={KEY}\nOTHER=1\n"


def test_edit_file_still_makes_a_clean_edit(agent):
    _, cfg = agent
    rel, target = sandbox_file(cfg, "OTHER=1\n")
    head = edit_file(EditFileInput(file_path=rel, old_string="OTHER=1",
                                   new_string="OTHER=2"), cfg=cfg)
    assert "Replaced 1 occurrence(s)" in head
    assert target.read_text(encoding="utf-8") == "OTHER=2\n"


def test_marker_refusal_reaches_the_model_as_one_line(agent):
    """Through ToolExecution the refusal is an ordinary one-line tool error."""
    _, cfg = agent
    rel, target = sandbox_file(cfg, "OTHER=1\n")
    single = {"file_path": rel, "old_string": "OTHER=1", "new_string": f"OTHER={MASK}"}
    # the tool functions default their cfg at import time, so bind this cfg here
    regis = {t.name: replace(t, function=lambda args, f=t.function: f(args, cfg=cfg))
             for t in TOOLS}
    executor = ToolExecution(regis, lambda *a, **k: True, cfg=cfg)
    assert executor.execute_tool(masked_call("read_file", file_path=rel), cfg=cfg).ok
    res = executor.execute_tool(masked_call("edit_file", **single), cfg=cfg)
    assert not res.ok
    assert "[redacted marker]: " in res.content and len(res.content.splitlines()) == 1
    assert target.read_text(encoding="utf-8") == "OTHER=1\n"


def test_tui_session_file_is_masked(tmp_path, monkeypatch, no_network):
    async def no_agent(self, prompt):
        return

    monkeypatch.setattr(SlingApp, "run_agent", no_agent)

    async def body():
        app = SlingApp(sessions_dir=tmp_path)
        async with app.run_test(size=(120, 40)):
            # the title is cut at 64 characters: put the key across that cut
            await app.submit_prompt_text("x" * 50 + " " + KEY)
            await app.handle_event({"kind": "tool_start", "id": "1", "name": "run_bash",
                                    "arguments": json.dumps({"command": f"echo {KEY}"})})
            await app.handle_event({"kind": "tool_end", "id": "1", "ok": True, "tag": "success",
                                    "content": f"API_KEY={KEY}"})
            app.save_session()
            return app.session_path.read_text(encoding="utf-8")

    saved = asyncio.run(body())
    assert "API_KEY=[redacted]" in saved and "sk-test" not in saved
