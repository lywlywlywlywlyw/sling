# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "textual==8.2.8", "openai==2.45.0", "httpx==0.28.1",
#   "pydantic==2.13.4", "python-dotenv==1.2.2",
# ]
# ///
"""Drive the sling TUI headlessly and export real screenshots (SVG).

Usage:
  uv run --script docs_assets/tui_shot.py --shot feed
  uv run --script docs_assets/tui_shot.py --shot slash
  uv run --script docs_assets/tui_shot.py --shot inline

Real mode (demo=False): the worker calls the model configured in .env (AMD).
SVG output goes to docs_assets/svg/<shot>.svg; convert with svg_to_png.py.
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


async def wait_done(app, seconds: int = 180) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        await asyncio.sleep(0.2)
        if not app.busy and app.phase in {"COMPLETED", "ERROR"}:
            return


async def drive(shot: str) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    # the worker is spawned with `sys.executable -m sling.tui`: when this
    # script runs under `uv run --script`, sys.executable is an ephemeral env
    # without sling installed — pin it to the project venv instead
    os.environ["SLING_TUI_PYTHON"] = str(ROOT / ".venv" / "Scripts" / "python.exe")
    from sling.tui import SlingApp, SlashCompleteWidget
    from textual.widgets import Input

    sessions = ROOT / ".local" / "tui-sessions-zh"
    # start from a clean slate: a leftover session would be auto-loaded on
    # mount and mix old content into this shot
    if sessions.exists():
        for old in sessions.glob("*.json"):
            old.unlink()
    app = SlingApp(demo=False, sessions_dir=sessions)
    rows: list[str] = []

    async with app.run_test(size=(150, 36)) as pilot:
        await pilot.pause()

        if shot == "feed":
            # turn 1: Chinese question, read_file (no approval needed)
            app.query_one("#prompt", Input).value = (
                "用一句话说明这个项目是做什么的。"
            )
            await pilot.press("enter")
            await wait_done(app)
            rows.append(f"feed turn1: phase={app.phase}")

            # turn 2: needs run_bash with a non-allow shape -> inline card
            app.query_one("#prompt", Input).value = (
                "运行命令 python sandbox\\inline_probe.py，告诉我输出。"
            )
            await pilot.press("enter")
            # wait for the inline permission card to appear in the feed
            deadline = time.monotonic() + 120
            from sling.tui import InlinePermission
            while time.monotonic() < deadline:
                await asyncio.sleep(0.2)
                if list(app.query(InlinePermission)):
                    break
            card = next(iter(app.query(InlinePermission)), None)
            if card is not None:
                card.decide("allow")
                rows.append("feed turn2: inline card -> allow")
            else:
                rows.append("feed turn2: no inline card appeared")
            await wait_done(app)
            rows.append(f"feed turn2: phase={app.phase}")

        elif shot == "slash":
            # type a slash prefix to open the completion popup over the composer
            prompt = app.query_one("#prompt", Input)
            prompt.value = "/re"
            await pilot.pause(0.5)
            popup = next(iter(app.query(SlashCompleteWidget)), None)
            rows.append(f"slash popup: {'open' if popup else 'MISSING'}")

        elif shot == "inline":
            # task that trips the permission gate; capture the card on screen.
            # `python -c *` is on the Tier-3 allow list (runs silently), so the
            # prompt uses a script path — not an allow shape -> must ask.
            app.query_one("#prompt", Input).value = (
                "运行命令 python sandbox\\inline_probe.py，把输出原样告诉我。"
            )
            await pilot.press("enter")
            deadline = time.monotonic() + 120
            from sling.tui import InlinePermission
            while time.monotonic() < deadline:
                await asyncio.sleep(0.2)
                if list(app.query(InlinePermission)):
                    break
            card = next(iter(app.query(InlinePermission)), None)
            rows.append(f"inline: {'card shown' if card else 'MISSING'}")
            # leave the card on screen for the shot; clean up after export

        svg = app.export_screenshot()
        SVG_DIR.mkdir(parents=True, exist_ok=True)
        out = SVG_DIR / f"{shot}.svg"
        out.write_text(svg, encoding="utf-8")
        rows.append(f"wrote {out} ({len(svg)} chars)")
        for line in rows:
            print(line)

        if shot == "inline":
            # deny so the turn ends without executing
            card = next(iter(app.query(InlinePermission)), None)
            if card is not None:
                card.decide("deny")
                await asyncio.sleep(0.5)

        # leave cleanly
        try:
            await app.action_stop()
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--shot", choices=["feed", "slash", "inline"])
    args = parser.parse_args()
    if args.shot:
        asyncio.run(drive(args.shot))
    else:
        parser.error("need --shot")


if __name__ == "__main__":
    main()
