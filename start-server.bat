@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
title เปิด FaceScanner
cd /d "%~dp0server"
curl -sk --max-time 2 https://localhost:8000/health >nul 2>&1 && goto open
echo กำลังเปิดเซิร์ฟเวอร์ รอสักครู่...
start "FaceScanner Server - ปิดหน้าต่างนี้ = ปิดเซิร์ฟเวอร์" /min cmd /k "chcp 65001 >nul & .venv\Scripts\python -m app.serve"
for /l %%i in (1,1,30) do (
  ping -n 2 127.0.0.1 >nul
  curl -sk --max-time 2 https://localhost:8000/health >nul 2>&1 && goto open
)
echo.
echo [x] เซิร์ฟเวอร์ยังไม่ขึ้น เปิดหน้าต่าง "FaceScanner Server" ที่แถบด้านล่างเพื่อดูข้อความ
pause
exit /b 1
:open
start "" https://localhost:8000/
