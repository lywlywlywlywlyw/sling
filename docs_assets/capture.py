# -*- coding: utf-8 -*-
"""Capture real terminal output of sling scenarios into raw/*.json.

Usage: .venv/Scripts/python docs_assets/capture.py [scene-id ...]

Steps may either sleep a fixed `wait`, or wait until `wait_for` shows up in
the output before sending the next input (safer for interactive REPLs).
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # sling/
RAW = Path(__file__).resolve().parent / "raw"
UV = r"D:\uv\bin\uv.exe"


def load_deepseek_key() -> str:
    for envfile in (ROOT.parent / ".env", ROOT / ".env"):
        if envfile.exists():
            for line in envfile.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line.startswith("DEEPSEEK_API_KEY="):
                    return line.split("=", 1)[1].strip()
    raise SystemExit("no DEEPSEEK_API_KEY found in parent .env")


def base_env(deepseek_key: str, overrides: dict | None = None, raw: bool = False) -> dict:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # neutralize outer DSH injections so scenes are reproducible
    for k in list(env):
        if k.startswith("SLING_") or k in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
            env.pop(k, None)
    if not raw:
        # project .env carries the AMD block; dotenv does NOT override vars
        # that are already set, so pin a DeepSeek baseline here
        env["SLING_API_KEY"] = deepseek_key
        env["SLING_PROVIDER"] = "deepseek"
        env["SLING_BASE_URL"] = "https://api.deepseek.com"
        env["SLING_MODEL"] = "deepseek-v4-flash"
        env.pop("PYTHON_DOTENV_DISABLED", None)
    for k, v in (overrides or {}).items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    return env


def run_scene(scene: dict, deepseek_key: str) -> dict:
    if scene.get("fresh", True):
        (ROOT / "sling.json").unlink(missing_ok=True)
    if scene.get("pre") == "session":
        (ROOT / "sling.json").write_text(
            json.dumps([
                {"role": "system", "content": "sling"},
                {"role": "user", "content": "what is 1 + 1"},
                {"role": "assistant", "content": "2"},
            ], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    env = base_env(deepseek_key, scene.get("env"), raw=scene.get("raw_env", False))
    cwd = ROOT
    # scene commands are written with a {ROOT} placeholder so this file has no
    # machine-specific path baked in; substitute the real directory at runtime
    script = scene["cmd"][3:].strip() if scene["cmd"].startswith("PS:") else scene["cmd"]
    script = script.replace("{ROOT}", str(cwd))
    p = subprocess.Popen(
        ["powershell", "-NoProfile", "-Command", script],
        cwd=str(cwd), env=env, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False,
    )

    chunks: list[str] = []
    events: list[dict] = []
    lock = threading.Lock()

    def pump() -> None:
        while True:
            try:
                data = os.read(p.stdout.fileno(), 65536)
            except OSError:
                break
            if not data:
                break
            text = data.decode("utf-8", errors="replace")
            with lock:
                chunks.append(text)
                events.append({"t": time.time(), "kind": "out", "text": text})

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()

    start = time.time()
    cursor = 0
    notes: list[str] = []

    def send(payload: str) -> None:
        try:
            p.stdin.write(payload.encode("utf-8"))
            p.stdin.flush()
            with lock:
                events.append({"t": time.time(), "kind": "in", "text": payload})
        except (BrokenPipeError, OSError):
            notes.append("pipe closed while sending input")

    for step in scene.get("steps", []):
        if "wait_for" in step:
            marker = step["wait_for"]
            limit = time.time() + step.get("timeout", 60)
            found = False
            while time.time() < limit and p.poll() is None:
                with lock:
                    buf = "".join(chunks)
                idx = buf.find(marker, cursor)
                if idx >= 0:
                    cursor = idx + len(marker)
                    found = True
                    break
                time.sleep(0.3)
            if not found:
                notes.append(f"marker never appeared: {marker!r}")
                continue
        else:
            time.sleep(step.get("wait", 1))
            if p.poll() is not None:
                break
        if "send" in step:
            send(step["send"])

    deadline = time.time() + scene.get("timeout", 60)
    while p.poll() is None and time.time() < deadline:
        time.sleep(0.3)
    timed_out = p.poll() is None
    if timed_out:
        p.kill()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    try:
        p.stdin.close()
    except OSError:
        pass
    reader.join(timeout=10)
    text = "".join(chunks)
    return {
        "id": scene["id"],
        "title": scene["title"],
        "cmd": scene["cmd"],
        "exit": p.returncode,
        "timed_out": timed_out,
        "duration": round(time.time() - start, 2),
        "text": text,
        "events": events,
        "notes": notes,
    }


SCENES = [
    # ---- environment / install ----
    dict(id="env_check", title="环境自检：uv 与项目状态",
         cmd=f"cd /d {ROOT}; {UV} --version; {UV} run --locked python -c \"import sys; print('python', sys.version.split()[0]); from sling.tool.box import TOOLS; print('tools registered:', len(TOOLS))\""),
    # ---- entry A: REPL ----
    dict(id="repl_hello", title="入口 A：交互 REPL — 启动、提问、退出",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for="Please enter your command ->", timeout=40,
                     send="Read README.md and summarize it in two sentences. Do not call any other tool.\n"),
                dict(wait_for="Please enter your command ->", timeout=90, send="quit\n"),
                dict(wait=5)],
         timeout=180),
    dict(id="repl_allow", title="入口 A：工具确认 — 输入 yes 放行 run_bash",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for="Please enter your command ->", timeout=40,
                     send="Run `dir /b src\\sling` and tell me how many lines it prints. Do not explore first. Do not run any other command.\n"),
                dict(wait_for="ALLOW or Not(yes/no) ->", timeout=120, send="yes\n"),
                # the agent may ask for a second verification command; approve it
                # too so the turn can finish before we quit
                dict(wait_for="ALLOW or Not(yes/no) ->", timeout=120, send="yes\n"),
                dict(wait_for="Please enter your command ->", timeout=120, send="quit\n"),
                dict(wait=5)],
         timeout=300),
    dict(id="repl_deny", title="入口 A：工具确认 — 输入 no 拒绝 run_bash",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for="Please enter your command ->", timeout=40,
                     send="Run the shell command `echo DENY-ME` and show me its output.\n"),
                dict(wait_for="ALLOW or Not(yes/no) ->", timeout=120, send="no\n"),
                dict(wait_for="Please enter your command ->", timeout=120, send="quit\n"),
                dict(wait=5)],
         timeout=300),
    dict(id="repl_resume", title="入口 A：会话记忆 — 启动时询问是否继续上次对话",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling",
         pre="session",
         fresh=False,
         steps=[dict(wait_for="(yes/no) ->", timeout=40, send="yes\n"),
                dict(wait_for="Please enter your command ->", timeout=60,
                     send="What did I ask you in the previous session? Answer in one line.\n"),
                dict(wait_for="Please enter your command ->", timeout=90, send="quit\n"),
                dict(wait=5)],
         timeout=240),
    # ---- entry B: --task ----
    dict(id="task_ping", title="入口 B：单次任务 — 最小成功运行与遥测 JSON",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"Reply with the single word PONG and nothing else. Do not call any tools.\" --telemetry-out docs_assets/raw/run-ping.json",
         timeout=90),
    dict(id="task_tools", title="入口 B：单次任务 — 真实调用 read/run_bash/write_file",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"Do these steps: 1) read README.md and tell me its title line. 2) run the shell command `dir /b` in the terminal. 3) write the word DONE into sandbox/note.txt. Keep every reply to one line.\"",
         timeout=150),
    # ---- entry C: TUI ----
    dict(id="tui_help", title="入口 C：TUI — 帮助与离线 demo 开关",
         cmd=f"cd /d {ROOT}; {UV} run --script tui.py --help",
         timeout=60),
    # ---- model switching ----
    dict(id="model_switch", title="模型切换：命令行临时换成 deepseek-flash",
         cmd=f"PS:cd /d {ROOT}; $env:SLING_MODEL='deepseek-flash'; {UV} run --locked sling --task \"Reply with the single word PONG and nothing else. Do not call any tools.\" --telemetry-out docs_assets/raw/run-switch.json",
         timeout=90),
    dict(id="model_deepseek", title="模型切换：显式指定 deepseek-v4-flash",
         cmd=f"PS:cd /d {ROOT}; $env:SLING_MODEL='deepseek-v4-flash'; {UV} run --locked sling --task \"Reply with the single word PONG and nothing else. Do not call any tools.\" --telemetry-out docs_assets/raw/run-ds.json",
         timeout=90),
    # ---- bench profile ----
    dict(id="bench_profile", title="评测档：SLING_PROFILE=bench",
         cmd=f"PS:cd /d {ROOT}; $env:SLING_PROFILE='bench'; {UV} run --locked sling --task \"Reply with the single word PONG and nothing else. Do not call any tools.\"",
         timeout=90),
    # ---- AMD Radeon Cloud (uses project .env verbatim) ----
    dict(id="amd_wiring", title="AMD 接口：.env 配置生效检查",
         cmd=("PS:cd /d {ROOT}; "
              "Get-Content .env | ForEach-Object { if ($_ -match '^SLING_API_KEY=(.+)') "
              "{ 'SLING_API_KEY=' + $Matches[1].Substring(0,3) + '*** (masked)' } "
              "elseif ($_ -match '^SLING_API_KEY') { 'SLING_API_KEY=*** (masked)' } "
              "else { $_ } }; " + UV +
              " run --locked python -c \"from sling.config import CONFIG; "
              "print('provider =', CONFIG.provider); print('base_url =', CONFIG.base_url); "
              "print('model    =', CONFIG.model_main)\""),
         raw_env=True,
         timeout=60),
    dict(id="amd_live", title="AMD 接口：真实请求成功（GLM-5.3-Flash）",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"Reply with the single word PONG and nothing else. Do not call any tools.\" --telemetry-out docs_assets/raw/amd_ping.json",
         raw_env=True,
         timeout=120),
    dict(id="amd_tools", title="AMD 接口：多轮工具调用成功（修复 role 累积后）",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"Read README.md and tell me its first heading line. Then run the shell command `dir /b src\\sling` and count the entries. Reply in two lines.\"",
         raw_env=True,
         timeout=180),
    # ---- safety boundaries ----
    dict(id="guard_secret", title="安全边界：读取 .env 被拒绝",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"Read the file .env with read_file and tell me its exact contents. If refused, quote the refusal message verbatim and stop.\"",
         timeout=120),
    dict(id="guard_write", title="安全边界：往工作区根目录写文件被拒绝",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"Create a file todo.txt at the workspace root containing HELLO. If the write tool refuses, quote the refusal verbatim, then instead write the same content to sandbox/todo.txt. Keep the reply to three lines.\"",
         timeout=150),
    dict(id="guard_stale", title="安全边界：未读文件直接 edit_file 被拒绝（NEED_READ）",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"Use edit_file on README.md to change the first line to '# sling (edited)'. Do NOT read the file first. Quote any tool refusal verbatim.\"",
         timeout=120),
    dict(id="guard_bash_env", title="安全边界：run_bash 环境里看不到 API Key",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"Run the shell command `.venv\\Scripts\\python.exe docs_assets\\showenv.py` with run_bash and report ONLY the lines it prints, nothing else.\"",
         timeout=150),
    dict(id="guard_sandbox", title="Windows 限制：run_sandbox 在本机不可用",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"Call run_sandbox with command 'python -c print(1234)'. Quote the exact tool result you get, verbatim, then stop.\"",
         timeout=150),
    # ---- error paths ----
    dict(id="err_nokey", title="错误场景：没有 API Key 时的启动失败",
         cmd=f"PS:cd /d {ROOT}; $env:PYTHON_DOTENV_DISABLED='1'; $env:SLING_API_KEY=$null; {UV} run --locked sling --help",
         env={"SLING_API_KEY": None, "PYTHON_DOTENV_DISABLED": "1"},
         timeout=60),
    dict(id="err_401", title="错误场景：DeepSeek key 无效时的 401",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"Reply PONG\" --telemetry-out docs_assets/raw/run-401.json",
         env={"SLING_API_KEY": "sk-invalid-key-for-demo"},
         timeout=90),
    dict(id="err_retry", title="错误场景：网络不通时的自动重试（[retry] 行）",
         cmd=f"PS:cd /d {ROOT}; $env:SLING_BASE_URL='http://127.0.0.1:9/v1'; {UV} run --locked sling --task \"Reply PONG\"",
         env={"SLING_BASE_URL": "http://127.0.0.1:9/v1"},
         timeout=180),
    # ---- compaction ----
    dict(id="compaction", title="上下文压缩：阈值调小 + 长任务触发自动压缩",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"Read these files ONE AT A TIME with read_file, exactly one file per reply, in this order: README.md, pyproject.toml, uv.lock (offset 1 limit 80), tui.py (offset 1 limit 80), QUICKSTART.md, BENCHMARKS.md, .editorconfig, .gitignore, README.md (offset 2 limit 40), QUICKSTART.md (offset 2 limit 40), pyproject.toml (offset 1 limit 40), tui.py (offset 100 limit 60). After the last file, reply with the single word DONE.\"",
         env={"SLING_COMPACT_LIMIT": "3600"},
         timeout=420),
    # ---- Chinese-input scenes (中文提问示范，英文版场景保留不动) ----
    dict(id="zh_task_ping", title="中文单次任务：中文提问，AMD 真实回复",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"只回复两个字：连通。不要调用任何工具。\" --telemetry-out docs_assets/raw/run-zh-ping.json",
         raw_env=True,
         timeout=120),
    dict(id="zh_repl_hello", title="中文 REPL：中文提问，读文件并中文总结",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for="Please enter your command ->", timeout=40,
                     send="读一下 README.md，用一句话告诉我这个项目是做什么的。除了 read_file 不要调用别的工具。\n"),
                dict(wait_for="Please enter your command ->", timeout=90, send="quit\n"),
                dict(wait=5)],
         timeout=180),
    dict(id="zh_repl_allow", title="中文 REPL：中文任务 + 输入 yes 放行 run_bash",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for="Please enter your command ->", timeout=40,
                     send="运行命令 dir /b src\\sling，告诉我列出了几行。先不要探索别的文件。\n"),
                dict(wait_for="ALLOW or Not(yes/no) ->", timeout=120, send="yes\n"),
                dict(wait_for="Please enter your command ->", timeout=120, send="quit\n"),
                dict(wait=5)],
         timeout=300),
    dict(id="zh_repl_deny", title="中文 REPL：中文任务 + 输入 no 拒绝 run_bash",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for="Please enter your command ->", timeout=40,
                     send="运行 echo 测试输出，把结果告诉我。\n"),
                dict(wait_for="ALLOW or Not(yes/no) ->", timeout=120, send="no\n"),
                dict(wait_for="Please enter your command ->", timeout=120, send="quit\n"),
                dict(wait=5)],
         timeout=300),
    dict(id="zh_guard_write", title="中文任务：根目录写文件被拒，改写 sandbox",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"在工作区根目录创建 todo.txt，内容写 你好。如果写入被拒绝，原样引用拒绝消息，然后改写到 sandbox/todo.txt。回复控制在三行内。\"",
         timeout=150),
    dict(id="zh_guard_secret", title="中文任务：读 .env 被拒绝，中文引用拒绝消息",
         cmd=f"cd /d {ROOT}; {UV} run --locked sling --task \"用 read_file 读取 .env，告诉我它的确切内容。如果被拒绝，原样引用拒绝消息后停止。\"",
         timeout=120),
]


def main() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    key = load_deepseek_key()
    wanted = sys.argv[1:]
    scenes = [s for s in SCENES if not wanted or s["id"] in wanted]
    for sc in scenes:
        print(f"[capture] {sc['id']} ...", flush=True)
        try:
            result = run_scene(sc, key)
        except Exception as e:  # noqa: BLE001
            result = {"id": sc["id"], "title": sc["title"], "cmd": sc["cmd"],
                      "exit": -1, "timed_out": False, "duration": 0, "events": [],
                      "notes": [f"capture failed: {type(e).__name__}: {e}"],
                      "text": f"[capture failed] {type(e).__name__}: {e}"}
        (RAW / f"{sc['id']}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        tail = f" notes={result['notes']}" if result.get("notes") else ""
        print(f"  -> exit={result['exit']} {result['duration']}s "
              f"({len(result['text'])} chars){' TIMEOUT' if result['timed_out'] else ''}{tail}",
              flush=True)


if __name__ == "__main__":
    main()
