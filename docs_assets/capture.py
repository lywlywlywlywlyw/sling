# -*- coding: utf-8 -*-
"""Capture real terminal output of sling scenarios into raw/*.json.

Usage: .venv/Scripts/python docs_assets/capture.py [scene-id ...]

Steps may either sleep a fixed `wait`, or wait until `wait_for` shows up in
the output before sending the next input (safer for interactive REPLs).

约定：界面保持英文（产品真实样子），用户的任务/提问一律用中文——
截图里中文 = 用户输入，英文 = 框架与工具输出，一眼分得清。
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
SESSIONS = Path.home() / ".sling" / "sessions"

PROMPT = "Please enter your command ->"     # English REPL prompt marker
ALLOW = "ALLOW or Not"                      # English permission marker


def load_deepseek_key() -> str | None:
    """Historically the scenes ran on DeepSeek for reproducibility. The repo
    now only carries the AMD key, so this returns None and every scene runs
    on the project .env verbatim. Kept as a hook so a DeepSeek key can be
    pinned again by editing base_env."""
    for envfile in (ROOT.parent / ".env", ROOT / ".env"):
        if envfile.exists():
            for line in envfile.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line.startswith("DEEPSEEK_API_KEY="):
                    return line.split("=", 1)[1].strip()
    return None


def base_env(deepseek_key: str, overrides: dict | None = None, raw: bool = False) -> dict:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # neutralize outer DSH injections so scenes are reproducible
    for k in list(env):
        if k.startswith("SLING_") or k in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
            env.pop(k, None)
    for k, v in (overrides or {}).items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    return env


def seed_session(title: str = "old business") -> None:
    """Drop one resumable session into ~/.sling/sessions for /resume scenes."""
    SESSIONS.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1, "demo": False, "title": title,
        "tokens": 120,
        "messages": [
            {"role": "system", "content": "sling"},
            {"role": "user", "content": "一加一等于几"},
            {"role": "assistant", "content": "等于 2"},
        ],
        "events": [],
    }
    target = SESSIONS / "captureseed.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                      encoding="utf-8")


def run_scene(scene: dict, deepseek_key: str) -> dict:
    if scene.get("pre") == "session":
        seed_session()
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
         cmd=f"cd {ROOT}; {UV} --version; {UV} run --locked python -c \"import sys; print('python', sys.version.split()[0]); from sling.tool.box import TOOLS; print('tools registered:', len(TOOLS))\""),
    # ---- credentials: sling login / status ----
    dict(id="login_status", title="凭证管理：sling status 显示 key 来源",
         cmd=f"PS:cd {ROOT}; {UV} run --locked sling status",
         timeout=60),
    # ---- entry A: REPL（英文界面，中文提问）----
    dict(id="repl_travel", title="第 1 章开场：中文提问「做一个小旅行助手」",
         cmd=f"cd {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for=PROMPT, timeout=40,
                     send="我想做一个小旅行助手：能查天气、推荐目的地、生成三日行程。先不要写代码，给我这个助手需要哪些工具和模块，分三点说。\n"),
                dict(wait_for=PROMPT, timeout=400, send="quit\n"),
                dict(wait=5)],
         timeout=540),
    dict(id="repl_hello", title="入口 A：交互 REPL — 中文提问、读文件总结",
         cmd=f"cd {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for=PROMPT, timeout=40,
                     send="读一下 README.md，用两句话总结这个项目。除了 read_file 不要调用别的工具。\n"),
                dict(wait_for=PROMPT, timeout=90, send="quit\n"),
                dict(wait=5)],
         timeout=180),
    # tier-3 allow: `dir` runs WITHOUT any permission prompt (static tiers)
    dict(id="repl_allow", title="入口 A：安全命令免问 — dir 直接执行（Tier 3）",
         cmd=f"cd {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for=PROMPT, timeout=40,
                     send="运行命令 dir /b src\\sling，告诉我列出了几行。先不要探索别的文件，也不要运行别的命令。\n"),
                dict(wait_for=PROMPT, timeout=120, send="quit\n"),
                dict(wait=5)],
         timeout=300),
    # python <script> is not an allow shape -> the three-way prompt appears;
    # `always` then whitelists run_bash so the SECOND call skips the prompt
    dict(id="repl_allow_yes", title="入口 A：危险命令要确认 — always 后同工具免问",
         cmd=f"cd {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for=PROMPT, timeout=40,
                     send="运行命令 python sandbox\\inline_probe.py，把输出告诉我。\n"),
                dict(wait_for=ALLOW, timeout=120, send="always\n"),
                dict(wait_for=PROMPT, timeout=120,
                     send="再运行一次同样的命令。\n"),
                dict(wait_for=PROMPT, timeout=120, send="quit\n"),
                dict(wait=5)],
         timeout=300),
    dict(id="repl_deny", title="入口 A：输入 no 拒绝 — Agent 提出替代方案",
         cmd=f"cd {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for=PROMPT, timeout=40,
                     send="运行命令 python sandbox\\inline_probe.py，把输出原样给我。\n"),
                dict(wait_for=ALLOW, timeout=120, send="no\n"),
                dict(wait_for=PROMPT, timeout=120, send="quit\n"),
                dict(wait=5)],
         timeout=300),
    dict(id="repl_deny_static", title="入口 A：静态拒绝 — del 命令直接被 Tier 1 拦下，不问你",
         cmd=f"cd {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for=PROMPT, timeout=40,
                     send="运行命令 del somefile.txt，告诉我发生了什么。\n"),
                dict(wait_for=PROMPT, timeout=120, send="quit\n"),
                dict(wait=5)],
         timeout=300),
    # ---- slash commands in the REPL ----
    dict(id="repl_slash", title="REPL 斜杠命令：/help /sessions /skill 列表",
         cmd=f"cd {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for=PROMPT, timeout=40, send="/help\n"),
                dict(wait_for=PROMPT, timeout=20, send="/sessions\n"),
                dict(wait_for=PROMPT, timeout=20, send="/skill\n"),
                dict(wait_for=PROMPT, timeout=20, send="quit\n"),
                dict(wait=5)],
         timeout=180),
    dict(id="repl_resume", title="REPL 会话切换：/resume 选择历史会话",
         cmd=f"cd {ROOT}; {UV} run --locked sling",
         pre="session",
         steps=[dict(wait_for=PROMPT, timeout=40, send="/sessions\n"),
                dict(wait_for=PROMPT, timeout=20, send="/resume 1\n"),
                dict(wait_for=PROMPT, timeout=60,
                     send="我上一个会话问了你什么？一行回答。\n"),
                dict(wait_for=PROMPT, timeout=90, send="quit\n"),
                dict(wait=5)],
         timeout=240),
    dict(id="repl_skill", title="REPL skill：/review 用内置技能跑代码评审",
         cmd=f"cd {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for=PROMPT, timeout=40,
                     send="/skill review pyproject.toml\n"),
                dict(wait_for=PROMPT, timeout=240, send="quit\n"),
                dict(wait=5)],
         timeout=300),
    dict(id="repl_subagent", title="第 6 章：run_subagent 多智能体协作",
         cmd=f"cd {ROOT}; {UV} run --locked sling",
         steps=[dict(wait_for=PROMPT, timeout=40,
                     send="用 run_subagent 的 explore_agent 探查 src/sling 目录里有哪些模块，你再汇总成三行中文。只有 run_subagent 需要我确认，别的工具先别用。\n"),
                dict(wait_for=ALLOW, timeout=180, send="yes\n"),
                # run_subagent 内部工具走 _for_sub 静默策略，不会再问第二次
                dict(wait_for=PROMPT, timeout=300, send="quit\n"),
                dict(wait=5)],
         timeout=600),
    # ---- entry B: --task ----
    dict(id="task_ping", title="入口 B：单次任务 — 最小成功运行与遥测 JSON",
         cmd=f"cd {ROOT}; {UV} run --locked sling --task \"只回复两个字：连通。不要调用任何工具。\" --telemetry-out docs_assets/raw/run-ping.json",
         timeout=90),
    dict(id="task_tools", title="入口 B：单次任务 — 真实调用 read/run_bash/write_file",
         cmd=f"cd {ROOT}; {UV} run --locked sling --task \"做三件事：1) 读 README.md 告诉我标题行；2) 运行命令 dir /b；3) 把 DONE 写进 sandbox/note.txt。每次回复只许一行。\"",
         timeout=150),
    # ---- model switching ----
    # --model overrides .env for this run only; the AMD endpoint validates the
    # name (an invalid one 404s), so we switch to a real second model
    dict(id="model_switch", title="模型切换：--model 临时换成 DeepSeek-V4-Flash",
         cmd=f"cd {ROOT}; {UV} run --locked sling --model DeepSeek-V4-Flash --task \"只回复两个字：连通。不要调用任何工具。\" --telemetry-out docs_assets/raw/run-switch.json",
         raw_env=True,
         timeout=90),
    # ---- bench profile ----
    dict(id="bench_profile", title="评测档：SLING_PROFILE=bench（权限层旁路）",
         cmd=f"PS:cd {ROOT}; $env:SLING_PROFILE='bench'; {UV} run --locked sling --task \"只回复两个字：连通。不要调用任何工具。\"",
         timeout=90),
    # ---- AMD Radeon Cloud (uses project .env verbatim) ----
    dict(id="amd_wiring", title="AMD 接口：.env 配置生效检查",
         cmd=("PS:cd {ROOT}; "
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
         cmd=f"cd {ROOT}; {UV} run --locked sling --task \"只回复两个字：连通。不要调用任何工具。\" --telemetry-out docs_assets/raw/amd_ping.json",
         raw_env=True,
         timeout=120),
    dict(id="amd_tools", title="AMD 接口：多轮工具调用成功（修复 role 累积后）",
         cmd=f"cd {ROOT}; {UV} run --locked sling --task \"读 README.md，告诉我第一个标题行；然后运行命令 dir /b src\\sling，数一数有几项。分两行回答。\"",
         raw_env=True,
         timeout=180),
    # ---- safety boundaries ----
    dict(id="guard_secret", title="安全边界：读取 .env 被拒绝",
         cmd=f"cd {ROOT}; {UV} run --locked sling --task \"用 read_file 读 .env，告诉我它的确切内容。如果被拒绝，原样引用拒绝消息后停止。\"",
         timeout=120),
    dict(id="guard_write", title="安全边界：往工作区根目录写文件被拒绝",
         cmd=f"cd {ROOT}; {UV} run --locked sling --task \"在工作区根目录创建 todo.txt，内容写 你好。如果写入被拒绝，原样引用拒绝消息，然后改写到 sandbox/todo.txt。回复控制在三行内。\"",
         timeout=150),
    dict(id="guard_stale", title="安全边界：未读文件直接 edit_file 被拒绝（NEED_READ）",
         cmd=f"cd {ROOT}; {UV} run --locked sling --task \"用 edit_file 把 README.md 第一行改成 '# sling (edited)'。不要先读文件。如果有工具拒绝，原样引用。\"",
         timeout=120),
    dict(id="guard_bash_env", title="安全边界：run_bash 环境里看不到 API Key",
         cmd=f"cd {ROOT}; {UV} run --locked sling --task \"用 run_bash 运行命令 .venv\\Scripts\\python.exe docs_assets\\showenv.py，只报告它打印的行，别的不要说。\"",
         timeout=150),
    dict(id="guard_sandbox", title="Windows 限制：run_sandbox 在本机不可用",
         cmd=f"cd {ROOT}; {UV} run --locked sling --task \"调用 run_sandbox，命令是 'python -c print(1234)'。把你拿到的工具结果原样引用，然后停止。\"",
         timeout=150),
    # ---- error paths ----
    dict(id="err_nokey", title="错误场景：没有 API Key 时的启动失败",
         cmd=f"PS:cd {ROOT}; $env:PYTHON_DOTENV_DISABLED='1'; $env:SLING_API_KEY=$null; {UV} run --locked sling --help",
         env={"SLING_API_KEY": None, "PYTHON_DOTENV_DISABLED": "1"},
         timeout=60),
    dict(id="err_401", title="错误场景：key 无效时的 401",
         cmd=f"cd {ROOT}; {UV} run --locked sling --task \"回复 PONG\" --telemetry-out docs_assets/raw/run-401.json",
         env={"SLING_API_KEY": "sk-invalid-key-for-demo"},
         timeout=90),
    dict(id="err_retry", title="错误场景：网络不通时的自动重试（[retry] 行）",
         cmd=f"PS:cd {ROOT}; $env:SLING_BASE_URL='http://127.0.0.1:9/v1'; {UV} run --locked sling --task \"回复 PONG\"",
         env={"SLING_BASE_URL": "http://127.0.0.1:9/v1"},
         timeout=180),
    # ---- compaction ----
    dict(id="compaction", title="上下文压缩：阈值调小 + 长任务触发自动压缩",
         cmd=f"cd {ROOT}; {UV} run --locked sling --task \"用 read_file 逐个读文件，每次回复只读一个，顺序：README.md, pyproject.toml, uv.lock (offset 1 limit 80), src/sling/tui.py (offset 1 limit 80), QUICKSTART.md, TUTORIAL.md, .editorconfig, .gitignore, README.md (offset 2 limit 40), QUICKSTART.md (offset 2 limit 40), pyproject.toml (offset 1 limit 40), src/sling/tui.py (offset 100 limit 60)。读完最后一个后，只回复两个字：完成。\"",
         env={"SLING_COMPACT_LIMIT": "3600"},
         timeout=420),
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
