@echo off
chcp 65001 >nul
REM Open the live camera check. Extra args pass through, e.g.  run.bat --camera 1 --hfov 72
cd /d "%~dp0"
call .venv\Scripts\python camera_check.py %*
pause
