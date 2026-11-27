@echo off
chcp 65001 >nul
REM First-time setup: create virtual env and install libraries (needs Python 3.10+ and internet)
cd /d "%~dp0"
python --version
if errorlevel 1 (
  echo [x] Python not found. Install from python.org and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
python -m venv .venv
call .venv\Scripts\python -m pip install --upgrade pip
call .venv\Scripts\python -m pip install -r requirements.txt
echo.
echo [OK] Setup done. Double-click run.bat to open the camera.
pause
