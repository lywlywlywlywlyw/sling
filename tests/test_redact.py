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
from sling.tool.box import TOOLS, RunBashInput, ToolExecution, run_bash  # noqa: E402
from sling.tui import SlingApp  # noqa: E402

# joined here so secret scanners do not flag this file
KEY = "sk-" + "test1234567890abcdef"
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


@pytest.fixture()
def config_file(agent):
    """A file with a key in it that the model has already read in full."""
    _, cfg = agent
    path = cfg.sandbox_dir / "config.yaml"
    path.parent.mkdir()
    path.write_text(f"debug: false\napi_key: {KEY}\n", encoding="utf-8")
    regis = {tool.name: replace(tool, function=lambda args, run=tool.function: run(args, cfg=cfg))
             for tool in TOOLS if tool.name in ("read_file", "write_file", "edit_file")}
    execution = ToolExecution(regis, None, cfg=cfg)

    def call(name, **arguments):
        arguments = json.dumps({"file_path": str(path), **arguments})
        return execution.execute_tool(
            SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments)), cfg=cfg)

    assert "api_key: [redacted]" in CLIP.clip(call("read_file").content)
    return path, call


@pytest.mark.parametrize("name, arguments", [
    ("write_file", {"content": "debug: true\napi_key: [redacted]\n", "overwrite": True}),
    ("edit_file", {"old_string": "debug: false", "new_string": "debug: true\napi_key: [redacted]"}),
    ("edit_file", {"old_string": "api_key: [redacted]", "new_string": "api_key: none"}),
], ids=["write_file", "edit_file-new", "edit_file-old"])
def test_marker_is_never_written_to_a_file(config_file, name, arguments):
    path, call = config_file
    before = path.read_text(encoding="utf-8")
    result = call(name, **arguments)
    assert path.read_text(encoding="utf-8") == before
    assert not result.ok
    assert "[redacted marker]" in result.content and "\n" not in result.content


def test_editing_around_a_masked_line_still_works(config_file):
    path, call = config_file
    assert call("edit_file", old_string="debug: false", new_string="debug: true  # task sketch").ok
    assert path.read_text(encoding="utf-8") == f"debug: true  # task sketch\napi_key: {KEY}\n"


@pytest.mark.parametrize("marker", [
    "[redacted]",
    "[red\u200bacted]",
    r"\u005bredacted\u005d",
    '"[red""acted]"',
    "'[red''acted]'",
], ids=["literal", "zero-width", "unicode-escape", "double-quote-concat", "single-quote-concat"])
def test_run_bash_refuses_redacted_marker(agent, marker):
    _, cfg = agent
    out_file = cfg.work_space / "out.txt"
    with pytest.raises(ValueError) as exc:
        run_bash(RunBashInput(command=f"echo {marker} > out.txt"), cfg=cfg)
    msg = str(exc.value)
    assert "[redacted marker]" in msg and "\n" not in msg
    assert not out_file.exists()


def test_run_bash_allows_normal_commands(agent):
    _, cfg = agent
    assert "hello" in run_bash(RunBashInput(command="echo hello"), cfg=cfg)


def test_split_and_obfuscated_marker_refused_in_file_tools(config_file):
    path, call = config_file
    before = path.read_text(encoding="utf-8")

    # obfuscated markers in write_file / edit_file
    for bad in ("[red\u200bacted]", r"\u005bredacted\u005d"):
        r1 = call("write_file", content=f"api_key: {bad}\n", overwrite=True)
        assert not r1.ok and "[redacted marker]" in r1.content
        r2 = call("edit_file", old_string="debug: false", new_string=f"debug: {bad}")
        assert not r2.ok and "[redacted marker]" in r2.content
    assert path.read_text(encoding="utf-8") == before

    # single-call assembly via edit_file
    doc = path.with_name("split.txt")
    doc.write_text("api_key: [redPLACEHOLDER\n", encoding="utf-8")
    assert call("read_file", file_path=str(doc)).ok
    r3 = call("edit_file", file_path=str(doc), old_string="PLACEHOLDER", new_string="acted]")
    assert not r3.ok and "[redacted marker]" in r3.content
    assert doc.read_text(encoding="utf-8") == "api_key: [redPLACEHOLDER\n"

    # sequential-call assembly: write_file writes prefix, edit_file tries to append suffix
    seq = path.with_name("seq.txt")
    assert call("write_file", file_path=str(seq), content="api_key: [redaX\n").ok
    r4 = call("edit_file", file_path=str(seq), old_string="X", new_string="cted]")
    assert not r4.ok and "[redacted marker]" in r4.content
    assert seq.read_text(encoding="utf-8") == "api_key: [redaX\n"


def test_legitimate_prose_with_redacted_marker(config_file):
    path, call = config_file
    prose = path.with_name("docs.md")
    # writing prose quoting [redacted] succeeds with allow_redacted=True
    assert call("write_file", file_path=str(prose),
                content="The placeholder is [redacted].\nline2\n",
                allow_redacted=True).ok
    # editing another line in a file that already has [redacted] works without allow_redacted
    assert call("edit_file", file_path=str(prose), old_string="line2", new_string="line2 updated").ok
    assert prose.read_text(encoding="utf-8") == "The placeholder is [redacted].\nline2 updated\n"
