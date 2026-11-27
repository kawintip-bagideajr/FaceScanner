@echo off
chcp 65001 >nul
title ติดตั้งเครื่องสแกน FaceScanner
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

echo ============================================================
echo  ติดตั้งเครื่องสแกน FaceScanner
echo ============================================================
echo.

if exist ".venv\Scripts\python.exe" goto :deps

set PY=
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set PY=py -3
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set PY=python
if not defined PY (
  echo [x] ยังไม่มี Python 3.10 ขึ้นไปในเครื่องนี้
  echo     1. ติดตั้งจากหน้าเว็บที่กำลังจะเปิด เลือก Windows installer 64-bit
  echo     2. ตอนติดตั้ง ติ๊กช่อง "Add python.exe to PATH"
  echo     3. ติดตั้งเสร็จแล้วดับเบิลคลิกไฟล์นี้อีกครั้ง
  start "" https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
echo [1/3] สร้างที่เก็บโปรแกรม (.venv)
%PY% -m venv .venv || goto :fail

:deps
echo [2/3] ติดตั้งส่วนประกอบ (ต้องต่ออินเทอร์เน็ต ครั้งแรกใช้เวลาสักพัก)
".venv\Scripts\python" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :fail
if not exist "models\face_recognition_sface_2021dec.onnx" (
  echo [x] ไม่พบไฟล์โมเดลในโฟลเดอร์ models ให้คัดลอกโฟลเดอร์ scanner มาใหม่ทั้งโฟลเดอร์
  goto :fail
)

echo [3/3] ตั้งค่า
".venv\Scripts\python" setup_scanner.py || goto :fail
echo.
pause
exit /b 0

:fail
echo.
echo [x] ติดตั้งไม่สำเร็จ อ่านข้อความด้านบน แก้แล้วดับเบิลคลิกไฟล์นี้ใหม่ได้เลย
pause
exit /b 1
