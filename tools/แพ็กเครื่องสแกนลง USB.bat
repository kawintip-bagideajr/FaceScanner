@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0.."
scanner\.venv\Scripts\python tools\pack_scanner.py
if exist dist explorer dist
pause
