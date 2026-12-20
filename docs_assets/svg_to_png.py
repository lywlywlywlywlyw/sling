# -*- coding: utf-8 -*-
"""Rebuild the Rich SVG export: Rich duplicates each <text> span 2-3 times.

Double-drawn spans of ascii are invisible; CJK spans are offset by Rich's
wrong textLength math, so the copies show as a heavy ghost row. We keep the
first copy of every span, drop the echoes, and strip textLength on spans that
contain full-width chars so Chromium stops squeezing them together.
"""
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SVG_DIR = HERE / "svg"
IMG_DIR = HERE / "img"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
VIEW_W, VIEW_H = 1848, 930
CJK = re.compile(r"[\u2e80-\u9fff\uff00-\uffef]")

SPAN = re.compile(r"<text\b([^>]*)>(.*?)</text>", re.S)
# Rich emits these as separate <g> blocks with their own fill; keep the outer one.
FIRST_G = re.compile(r"<g[^>]*class=\"[^\"]*matrix[^\"]*\"[^>]*>", re.S)


def clean_span(m: re.Match) -> str:
    attrs, body = m.group(1), m.group(2)
    if CJK.search(body):
        attrs = re.sub(r'\s*lengthAdjust="[^"]*"', "", attrs)
        attrs = re.sub(r'\s*textLength="[\d.]+"', "", attrs)
    return f"<text{attrs}>{body}</text>"


def rebuild(svg: str) -> str:
    out, seen, kept = [], set(), 0
    pos = 0
    for m in SPAN.finditer(svg):
        out.append(svg[pos:m.start()])
        key = (m.group(1), m.group(2))          # identical attrs+body = echo
        if key in seen:
            out.append("")
        else:
            seen.add(key)
            out.append(clean_span(m))
            kept += 1
        pos = m.end()
    out.append(svg[pos:])
    body = "".join(out)
    # one solid background; Rich paints a translucent overlay that would
    # otherwise be drawn twice once the echoes are gone
    body = re.sub(r'(<rect[^>]*fill=")rgb\((\d+), (\d+), (\d+)\)"([^>]*opacity="0[^"]*")',
                  lambda mm: mm.group(1) + mm.group(2) + ", " + mm.group(3) + ", "
                  + mm.group(4) + '"' + mm.group(5), body, count=1)
    return body, kept


def convert(name: str) -> None:
    src = SVG_DIR / f"{name}.svg"
    if not src.exists():
        print(f"[skip] {name}: no svg")
        return
    svg = src.read_text(encoding="utf-8")
    fixed, kept = rebuild(svg)
    fixed = fixed.replace("font-family: Fira Code, monospace;",
                          'font-family: "Fira Code", "Microsoft YaHei UI", '
                          '"Microsoft YaHei", "PingFang SC", monospace;')
    out_svg = SVG_DIR / f"{name}.fixed.svg"
    out_svg.write_text(fixed, encoding="utf-8")

    IMG_DIR.mkdir(parents=True, exist_ok=True)
    png = IMG_DIR / f"{name}.png"
    png.unlink(missing_ok=True)
    url = "file:///" + str(out_svg).replace("\\", "/")
    proc = subprocess.run(
        [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
         "--virtual-time-budget=8000", f"--window-size={VIEW_W},{VIEW_H}",
         f"--screenshot={png}", url],
        capture_output=True, text=True, timeout=90)
    if png.exists():
        print(f"[ok] {name}: kept {kept} spans, {png.stat().st_size} bytes")
    else:
        print(f"[fail] {name}: {proc.stderr[-300:]}")


if __name__ == "__main__":
    for n in (sys.argv[1:] or ["feed", "modal"]):
        convert(n)
