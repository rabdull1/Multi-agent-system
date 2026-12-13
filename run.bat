@echo off
rem Launch the Multi-agent project UI (Windows). Requires Python 3.10+.
rem NOTE: if you type the full path in cmd, wrap it in quotes because the
rem folder name contains a space:
rem   "C:\Agent_from_scratch\Multi-agent project\run.bat"
cd /d "%~dp0"
python server.py --open
pause
