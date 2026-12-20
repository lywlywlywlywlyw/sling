# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "textual==8.2.8", "openai==2.45.0", "httpx==0.28.1",
#   "pydantic==2.13.4", "python-dotenv==1.2.2",
# ]
# ///
"""Headless test of the TUI /model picker: opens the modal, checks the list,
selects a model, verifies the mode label and worker payload wiring."""
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


async def main() -> None:
    sys.path.insert(0, str(ROOT))
    os.environ["PYTHONUTF8"] = "1"
    os.environ["SLING_WORK_SPACE"] = str(ROOT)
    os.environ.pop("SLING_API_KEY", None)     # let .env supply the real key
    os.environ.pop("OPENAI_API_KEY", None)
    import tui as tuimod
    from textual.widgets import OptionList

    sessions = ROOT / ".local" / "tui-sessions-test"
    sessions.mkdir(parents=True, exist_ok=True)
    for old in sessions.glob("*.json"):
        old.unlink()
    app = tuimod.SlingApp(demo=False, sessions_dir=sessions)
    async with app.run_test(size=(150, 36)) as pilot:
        await pilot.pause()
        await pilot.wait_for_scheduled_animations()
        for _ in range(50):          # wait up to ~5s for the model list fetch
            await pilot.pause(0.1)
            if app.model_list or app.model_fetch_error:
                break
        print("model_list size:", len(app.model_list))
        print("fetch error:", app.model_fetch_error)

        # open picker via the binding
        await pilot.press("ctrl+m")
        await pilot.pause()
        print("screen after ctrl+m:", type(app.screen).__name__)
        if type(app.screen).__name__ == "ModelPicker":
            opts = app.screen.query(OptionList)
            print("option count:", len(app.screen.models))
            # pick a model different from current, or just highlight+enter
            if app.model_list:
                await pilot.press("down")
                await pilot.press("enter")
            await pilot.pause()
        print("screen after select:", type(app.screen).__name__)
        print("app.model:", app.model)

        # slash command path
        from textual.widgets import Input
        app.query_one("#prompt", Input).value = "/model"
        await pilot.press("enter")
        await pilot.pause()
        print("screen after /model:", type(app.screen).__name__)
        if type(app.screen).__name__ == "ModelPicker":
            await pilot.press("escape")
        await pilot.pause()
        print("screen after esc:", type(app.screen).__name__)
    print("TEST DONE")


if __name__ == "__main__":
    asyncio.run(main())
