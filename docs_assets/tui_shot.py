# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "textual==8.2.8", "openai==2.45.0", "httpx==0.28.1",
#   "pydantic==2.13.4", "python-dotenv==1.2.2",
# ]
# ///
"""Drive the sling TUI headlessly and export real screenshots (SVG).

Usage:
  uv run --script docs_assets/tui_shot.py --probe
  uv run --script docs_assets/tui_shot.py --shot feed
  uv run --script docs_assets/tui_shot.py --shot modal

Real mode (demo=False): the worker calls the model configured in .env (AMD).
SVG output goes to docs_assets/svg/<shot>.svg; convert with chrome_shot.py.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SVG_DIR = Path(__file__).resolve().parent / "svg"


async def drive(shot: str) -> None:
    sys.path.insert(0, str(ROOT))
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    import tui as tuimod
    from textual.widgets import Input

    sessions = ROOT / ".local" / "tui-sessions-zh"
    # start from a clean slate: a leftover session would be auto-loaded on
    # mount and mix old content into this shot
    if sessions.exists():
        for old in sessions.glob("*.json"):
            old.unlink()
    app = tuimod.SlingApp(demo=False, sessions_dir=sessions)
    rows: list[str] = []

    async with app.run_test(size=(150, 36)) as pilot:
        await pilot.pause()

        if shot == "feed":
            # turn 1: Chinese question, read_file (no approval needed)
            app.query_one("#prompt", Input).value = (
                "用一句话说明这个项目是做什么的。"
            )
            await pilot.press("enter")
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                await pilot.pause(0.2)
                if not app.busy and app.phase in {"COMPLETED", "ERROR"}:
                    break
            rows.append(f"feed turn1: phase={app.phase}")

            # turn 2: Chinese task needing run_bash -> approval dialog
            app.query_one("#prompt", Input).value = (
                "运行命令 dir /b src\\sling，告诉我列出了几行，用中文回答。"
            )
            await pilot.press("enter")
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                await pilot.pause(0.2)
                if type(app.screen).__name__ == "ToolConfirmation":
                    break
            if type(app.screen).__name__ == "ToolConfirmation":
                app.screen.dismiss(True)
                rows.append("feed turn2: approved")
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                await pilot.pause(0.2)
                if not app.busy and app.phase in {"COMPLETED", "ERROR"}:
                    break
            rows.append(f"feed turn2: phase={app.phase}")

        elif shot == "modal":
            app.query_one("#prompt", Input).value = (
                "运行命令 dir /b src\\sling，告诉我列出了几行。"
            )
            await pilot.press("enter")
            # wait until the PERMISSION REQUIRED modal is on screen
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                await pilot.pause(0.2)
                if type(app.screen).__name__ == "ToolConfirmation":
                    break
            rows.append(f"modal: screen={type(app.screen).__name__}")

        svg = app.export_screenshot()
        SVG_DIR.mkdir(parents=True, exist_ok=True)
        out = SVG_DIR / f"{shot}.svg"
        out.write_text(svg, encoding="utf-8")
        rows.append(f"wrote {out} ({len(svg)} chars)")
        for line in rows:
            print(line)

        # leave cleanly
        try:
            await app.action_stop()
        except Exception:
            pass


def probe() -> None:
    from textual.app import App
    from textual.pilot import Pilot
    print("textual methods:",
          [m for m in dir(App) if "screen" in m.lower() and "shot" in m.lower()])
    print("pilot methods:", [m for m in dir(Pilot) if not m.startswith("_")])
    print("run_test:", App.run_test.__doc__.splitlines()[0] if App.run_test.__doc__ else "?")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--shot", choices=["feed", "modal"])
    args = parser.parse_args()
    if args.probe:
        probe()
    elif args.shot:
        asyncio.run(drive(args.shot))
    else:
        parser.error("need --probe or --shot")


if __name__ == "__main__":
    main()
