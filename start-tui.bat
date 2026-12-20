@echo off
rem Launch the Sling TUI from this script's own directory (cwd-safe).
cd /d "%~dp0"
set PYTHONUTF8=1
D:\uv\bin\uv.exe run --script tui.py
