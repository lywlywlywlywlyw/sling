# -*- coding: utf-8 -*-
"""Render captured terminal output (raw/*.json) into Windows Terminal style PNGs.

Usage: .venv/Scripts/python docs_assets/render.py [scene-id ...]
"""
import json
import re
import sys
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                                   # project directory
RAW = HERE / "raw"
IMG = HERE / "img"

LATIN_FONT = r"C:\Windows\Fonts\consola.ttf"     # Consolas
CJK_FONT = r"C:\Windows\Fonts\msyh.ttc"           # Microsoft YaHei

FONT_SIZE = 15
LINE_H = 20
COLS = 118
PAD_X = 14
TITLE_H = 34
MAX_ROWS = 54

BG = (12, 12, 12)
TITLE_BG = (31, 31, 33)
TITLE_FG = (204, 204, 204)
TAB_BG = (45, 45, 48)
ACCENT = (31, 111, 235)
BORDER = (70, 70, 74)

C_DEFAULT = (204, 204, 204)
C_DIM = (128, 128, 132)
C_GREEN = (22, 198, 12)
C_GREEN_SOFT = (120, 220, 130)
C_RED = (231, 72, 86)
C_YELLOW = (249, 241, 165)
C_CYAN = (97, 214, 214)
C_BLUE = (80, 160, 255)
C_CMD = (235, 235, 235)
C_OMIT = (90, 90, 95)

TOOL_NAMES = ("read_file", "grep_file", "glob_file", "write_file", "edit_file",
              "run_bash", "run_sandbox", "run_todo", "run_subagent")
TOOL_RE = re.compile(r"^((" + "|".join(TOOL_NAMES) + r"):\s*)(.*)$")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

latin_font = ImageFont.truetype(LATIN_FONT, FONT_SIZE)
cjk_font = ImageFont.truetype(CJK_FONT, FONT_SIZE)


def is_wide(ch: str) -> bool:
    return unicodedata.east_asian_width(ch) in ("W", "F")


def cell_px(ch: str) -> float:
    return latin_font.getlength(ch) if not is_wide(ch) else latin_font.getlength("0") * 2


def text_px(s: str) -> float:
    return sum(cell_px(c) for c in s)


def line_classes(line: str) -> str:
    if line.startswith("[retry]"):
        return "warn"
    if line.startswith("[run failed]") or line.startswith("Traceback") \
            or line.startswith("  File \"") or line.startswith("RuntimeError") \
            or line.startswith("ModuleNotFoundError"):
        return "err"
    if line.startswith("[sling]:") or line.startswith("[ctx]:") \
            or line.startswith("[outcome]:") or line.startswith("[save successfully!]") \
            or line.startswith("[timeout]") or line.startswith("[intterupted]") \
            or line.startswith("[agent done]") or line.startswith("[compact content]"):
        return "dim"
    if line.startswith("####SLING_RUN####"):
        return "telemetry"
    if line.startswith("[execute_failed]") or "[need_read]:" in line \
            or "[duplicate]:" in line or "[stale]:" in line \
            or "[exists]:" in line or "[need_full]:" in line \
            or "[denied]" in line or "PermissionError" in line \
            or "[access_denied]:" in line or "matches a deny policy" in line:
        return "err"
    if TOOL_RE.match(line):
        return "tool"
    if line.startswith("Please enter your command ->") \
            or line.startswith("ALLOW or Not(yes / always / no) ->") \
            or line.startswith("ALLOW or Not(yes/no) ->") \
            or line.startswith("允许吗？") \
            or line.startswith("请输入你的任务 ->") \
            or line.startswith("the agent will use the tool:") \
            or line.startswith("Agent 想调用工具:") \
            or line.startswith("Found the memory, want to continue") \
            or line.startswith("number (empty cancels) ->"):
        return "prompt"
    if line.startswith("PS "):
        return "ps"
    if "Error code: 401" in line or "Invalid bearer token" in line:
        return "err"
    return "default"


def color_for(kind: str, seg: str) -> tuple:
    return {"default": C_DEFAULT, "dim": C_DIM, "err": C_RED, "warn": C_YELLOW,
            "prompt": C_YELLOW, "ps": C_DEFAULT, "tool": C_CYAN,
            "telemetry": C_GREEN_SOFT}.get(kind, C_DEFAULT)


def split_segments(line: str, kind: str):
    """Yield (text, color) pairs; inline markers get their own color."""
    if kind == "telemetry":
        marker = "####SLING_RUN####"
        return [(marker, C_GREEN_SOFT), (line[len(marker):], C_DIM)]
    if kind == "tool":
        m = TOOL_RE.match(line)
        head, rest = m.group(1), m.group(3)
        if "-> Failed" in rest:
            ok_part, fail_part = rest.split("-> Failed", 1)
            return [(head, C_CYAN), (ok_part, C_DEFAULT), ("-> Failed" + fail_part, C_RED)]
        return [(head, C_CYAN), (rest, C_DEFAULT)]
    if kind == "ps":
        m = re.match(r"^(PS )(\S+)(>)\s?(.*)$", line)
        if m:
            return [(m.group(1), C_DEFAULT), (m.group(2), C_GREEN), (m.group(3), C_DEFAULT),
                    (m.group(4), C_CMD)]
        return [(line, C_DEFAULT)]
    if "[ctx]:" in line and kind in ("default", "dim"):
        i = line.index("[ctx]:")
        return [(line[:i], C_DEFAULT), (line[i:], C_DIM)]
    if line.startswith("Please enter your command ->") and "->" in line:
        i = line.index("->") + 2
        return [(line[:i], C_YELLOW), (line[i:].lstrip(), C_CMD)]
    if line.startswith("请输入你的任务 ->") and "->" in line:
        i = line.index("->") + 2
        return [(line[:i], C_YELLOW), (line[i:].lstrip(), C_CMD)]
    if line.startswith("ALLOW or Not(yes / always / no) ->") \
            or line.startswith("ALLOW or Not(yes/no) ->") \
            or line.startswith("允许吗？") \
            or line.startswith("number (empty cancels) ->"):
        return [(line, C_YELLOW)]
    if line.startswith("the agent will use the tool:") \
            or line.startswith("Agent 想调用工具:"):
        return [(line, C_YELLOW)]
    if line.startswith("Found the memory"):
        return [(line, C_YELLOW)]
    if line.startswith("available skills:") or line.startswith("可用 skill:") \
            or line.startswith("sessions (newest first") \
            or line.startswith("会话（最新在前") \
            or line.startswith("usage: /skill") or line.startswith("用法: /skill"):
        return [(line, C_DIM)]
    return [(line, color_for(kind, line))]


def splice_typing(text: str, sends: list) -> str:
    """Insert the operator's typed keystrokes after their trigger markers."""
    cursor = 0
    for marker, payload in sends:
        idx = text.find(marker, cursor)
        if idx < 0:
            continue
        insert_at = idx + len(marker)
        typed = payload.rstrip("\n") + "\n"
        text = text[:insert_at] + typed + text[insert_at:]
        cursor = insert_at + len(typed)
    return text


def wrap_rows(text: str) -> list:
    rows, cur, w = [], "", 0.0
    limit = text_px("0") * COLS
    for ch in text:
        if ch == "\n":
            rows.append(cur)
            cur, w = "", 0.0
            continue
        cw = cell_px(ch)
        if w + cw > limit and cur:
            rows.append(cur)
            cur, w = ch, cw
        else:
            cur += ch
            w += cw
    if cur:
        rows.append(cur)
    return rows


def load_scene(scene_id: str) -> tuple[dict, dict]:
    data = json.loads((RAW / f"{scene_id}.json").read_text(encoding="utf-8"))
    from capture import SCENES
    meta = next((s for s in SCENES if s["id"] == scene_id), {})
    return data, meta


def scrub(text: str) -> str:
    for envfile in (Path(__file__).resolve().parent.parent.parent / ".env",
                    Path(__file__).resolve().parent.parent / ".env"):
        if envfile.exists():
            for line in envfile.read_text(encoding="utf-8", errors="replace").splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    key, _, val = line.partition("=")
                    if "KEY" in key.upper() and len(val.strip()) >= 16:
                        text = text.replace(val.strip(), "***REDACTED***")
    return text


def draw_rows(img: Image.Image, rows: list, top: int) -> None:
    draw = ImageDraw.Draw(img)
    y = top
    for row in rows:
        kind = line_classes(row)
        x = float(PAD_X)
        for seg, color in split_segments(row, kind):
            if not seg:
                continue
            cx = x
            for ch in seg:
                font = cjk_font if is_wide(ch) else latin_font
                draw.text((cx, y), ch, font=font, fill=color)
                cx += cell_px(ch)
            x = cx
        y += LINE_H


def render(scene_id: str) -> Path:
    data, meta = load_scene(scene_id)
    text = ANSI_RE.sub("", scrub(data.get("text", "")))

    sends = []
    for step in meta.get("steps", []):
        if step.get("wait_for") and step.get("send"):
            sends.append((step["wait_for"], step["send"]))
    text = splice_typing(text, sends)

    rows = wrap_rows(text)
    omitted = 0
    if len(rows) > MAX_ROWS:
        head, tail = 32, MAX_ROWS - 33
        omitted = len(rows) - head - tail
        rows = rows[:head] + [f"     ... ({omitted} lines omitted by the screenshot) ..."] + rows[-tail:]

    cmd = meta.get("cmd", "")
    if cmd.startswith("PS:"):
        cmd = cmd[3:].strip()
    # {ROOT} in captured commands stands for the project directory; the
    # rendered fake prompt shows the same literal path
    prompt_dir = str(ROOT)
    cmd = cmd.replace("{ROOT}", prompt_dir)
    cmd_rows = wrap_rows(f"PS {prompt_dir}> " + cmd)
    rows = cmd_rows + rows

    if len(rows) > MAX_ROWS + len(cmd_rows):
        rows = rows[:MAX_ROWS + len(cmd_rows) - 1] + ["     ... (cut) ..."]

    cell = latin_font.getlength("0")
    width = int(PAD_X * 2 + text_px("0") * COLS)
    height = TITLE_H + 10 + LINE_H * len(rows) + 12

    img = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(img)

    # title bar
    draw.rectangle([0, 0, width, TITLE_H], fill=TITLE_BG)
    draw.rectangle([8, 4, 8 + 190, TITLE_H - 4], fill=TAB_BG)
    draw.rectangle([8, 4, 12, TITLE_H - 4], fill=ACCENT)
    draw.text((20, 9), "PS", font=cjk_font, fill=C_YELLOW)
    draw.text((20 + latin_font.getlength("PS  "), 9),
              "sling", font=cjk_font, fill=TITLE_FG)
    right = width - 90
    draw.line([right, 17, right + 14, 17], fill=TITLE_FG, width=1)
    draw.rectangle([right + 26, 12, right + 40, 24], outline=TITLE_FG, width=1)
    draw.line([right + 54, 12, right + 66, 24], fill=TITLE_FG, width=1)
    draw.line([right + 66, 12, right + 54, 24], fill=TITLE_FG, width=1)
    draw.rectangle([0, TITLE_H - 1, width, TITLE_H], fill=BORDER)

    draw_rows(img, rows, TITLE_H + 8)
    IMG.mkdir(parents=True, exist_ok=True)
    out = IMG / f"{scene_id}.png"
    img.save(out, optimize=True)
    return out


if __name__ == "__main__":
    from capture import SCENES
    ids = sys.argv[1:] or [s["id"] for s in SCENES]
    for sid in ids:
        try:
            p = render(sid)
            print(f"[render] {p}")
        except Exception as e:  # noqa: BLE001
            print(f"[render] {sid} FAILED: {type(e).__name__}: {e}")
