"""ตั้งค่าเครื่องสแกนแบบถามตอบ (เรียกจาก INSTALL.bat หรือ install.ps1)

ถามที่อยู่เซิร์ฟเวอร์ -> ดาวน์โหลดใบรับรอง -> ใส่รหัสเครื่อง -> เลือกกล้องจากภาพจริง -> เขียน config.json
รันซ้ำได้ ค่าเดิมจะเป็นค่าตั้งต้น กด Enter เพื่อใช้ค่าเดิม
ข้อความเป็นไทยเมื่อหน้าต่างแสดงไทยได้ ไม่อย่างนั้นเป็นอังกฤษ (ดู facescan/lang.py)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import ssl
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx

from facescan.lang import t

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
DATA = ROOT / "data"
CA = DATA / "server-ca.crt"


def say(text: str = "") -> None:
    print(text, flush=True)


def ask(question: str, default: str = "") -> str:
    hint = f" [{default}]" if default else ""
    try:
        ans = input(f"{question}{hint}: ").strip()
    except (EOFError, KeyboardInterrupt):
        stop(t("ยกเลิกการติดตั้ง", "Setup cancelled"))
    return ans or default


def yes(question: str, default: bool = True) -> bool:
    ans = ask(question + (" (Y/n)" if default else " (y/N)")).lower()
    return default if not ans else ans.startswith("y")


def stop(text: str) -> None:
    say(f"\n[x] {text}")
    sys.exit(1)


def load() -> dict:
    src = CONFIG if CONFIG.exists() else ROOT / "config.example.json"
    return json.loads(src.read_text(encoding="utf-8"))


# ------------------------------------------------------------ 1. เซิร์ฟเวอร์
def normalize(addr: str) -> str:
    addr = addr.strip().rstrip("/")
    if "://" not in addr:
        addr = "https://" + addr
    u = urlparse(addr)
    port = u.port or (8000 if u.scheme == "https" else 80)
    return f"{u.scheme}://{u.hostname}:{port}"


def fetch_ca(base: str) -> bool:
    """ดาวน์โหลดใบรับรองของโรงเรียน"""
    try:
        r = httpx.get(f"{base}/ca.crt", verify=False, timeout=8)
    except httpx.HTTPError as e:
        say(t(f"    ติดต่อ {base} ไม่ได้ ({type(e).__name__})", f"    Cannot reach {base} ({type(e).__name__})"))
        say(t("    ตรวจว่า: เซิร์ฟเวอร์เปิดอยู่ / สองเครื่องต่อ WiFi หรือแลนวงเดียวกัน / พิมพ์ชื่อหรือ IP ถูก",
              "    Check: the server is running / both computers are on the same WiFi or LAN / the name or IP is right"))
        return False
    if r.status_code != 200 or b"BEGIN CERTIFICATE" not in r.content:
        say(t(f"    เซิร์ฟเวอร์ตอบกลับไม่ใช่ใบรับรอง ({r.status_code}) ตรวจที่อยู่อีกครั้ง",
              f"    The server did not return a certificate ({r.status_code}). Check the address."))
        return False
    der = ssl.PEM_cert_to_DER_cert(r.text)
    fp = hashlib.sha256(der).hexdigest().upper()
    say(t(f"    ดาวน์โหลดใบรับรองแล้ว (ลายนิ้วมือ {fp[:4]} {fp[4:8]} ... {fp[-4:]})",
          f"    Certificate downloaded (fingerprint {fp[:4]} {fp[4:8]} ... {fp[-4:]})"))
    DATA.mkdir(exist_ok=True)
    CA.write_bytes(r.content)
    return True


def setup_server(cfg: dict, preset: str | None = None) -> str:
    say(t("\n1) เซิร์ฟเวอร์", "\n1) Server"))
    if not preset:
        say(t("   พิมพ์ชื่อเครื่องหรือ IP ของคอมที่เปิดเซิร์ฟเวอร์ เช่น DESKTOP-6AP1UAP หรือ 192.168.1.120",
              "   Type the name or IP of the server computer, e.g. DESKTOP-6AP1UAP or 192.168.1.120"))
    old = cfg.get("api_url", "")
    old = "" if "127.0.0.1" in old or "localhost" in old else urlparse(old).hostname or ""
    while True:
        base = normalize(preset) if preset else normalize(ask(t("   ชื่อหรือ IP เซิร์ฟเวอร์", "   Server name or IP"), old))
        if base.startswith("http://"):
            say(t("   [!] ใช้ http: รหัสเครื่องส่งผ่านเครือข่ายแบบไม่เข้ารหัส ใช้ได้เฉพาะตอนทดลอง",
                  "   [!] Using http: the device code is sent unencrypted. Only for testing."))
            return base
        if CA.exists():
            say(t("   ใช้ใบรับรองที่มากับโปรแกรม", "   Using the bundled certificate"))
        elif not fetch_ca(base):
            if preset:
                stop(t(f"ติดต่อเซิร์ฟเวอร์ {base} ไม่ได้", f"Cannot reach the server {base}"))
            if not yes(t("   ลองใหม่?", "   Try again?")):
                stop(t("ยังติดต่อเซิร์ฟเวอร์ไม่ได้ ติดตั้งต่อไม่ได้", "Cannot reach the server, setup cannot continue"))
            continue
        try:
            httpx.get(f"{base}/health", verify=str(CA), timeout=8)
        except httpx.ConnectError as e:
            if "certificate" in str(e).lower() or "hostname" in str(e).lower():
                say(t("   [!] ใบรับรองไม่ตรงกับชื่อนี้ (เช่น IP ของเซิร์ฟเวอร์เปลี่ยน)",
                      "   [!] The certificate does not match this name (e.g. the server IP changed)"))
                say(t("       ลองใช้ชื่อเครื่องแทน IP หรือปิดแล้วเปิดเซิร์ฟเวอร์ใหม่ (ออกใบรับรองใหม่ให้เอง)",
                      "       Try the computer name instead of the IP, or restart the server (it renews the certificate)"))
                say(t("       ถ้ายังไม่ได้ ลบไฟล์ data\\server-ca.crt แล้วรันอีกครั้ง",
                      "       If it still fails, delete data\\server-ca.crt and run this again"))
                if not preset and yes(t("   ลองชื่ออื่น?", "   Try another name?")):
                    continue
                stop(t("ใบรับรองไม่ตรงกับชื่อเซิร์ฟเวอร์", "Certificate does not match the server name"))
            raise
        except httpx.HTTPError:
            pass  # ไม่มีหน้า health ก็ไม่เป็นไร ขอแค่เชื่อมต่อ https ผ่าน
        say(t(f"   [OK] เชื่อมต่อ {base} แบบเข้ารหัสได้", f"   [OK] Connected to {base} (encrypted)"))
        return base


# ------------------------------------------------------------ 2. รหัสเครื่อง
def ping(base: str, tok: str) -> str | None:
    """ชื่อเครื่องตามที่เซิร์ฟเวอร์รู้จัก หรือ None ถ้ารหัสใช้ไม่ได้"""
    verify = str(CA) if base.startswith("https") else True
    try:
        r = httpx.get(f"{base}/api/v1/scanner/ping", headers={"X-Device-Token": tok}, verify=verify, timeout=8)
    except httpx.HTTPError as e:
        stop(t(f"ติดต่อเซิร์ฟเวอร์ไม่ได้ ({type(e).__name__})", f"Cannot reach the server ({type(e).__name__})"))
    return r.json().get("device") if r.status_code == 200 else None


def auto_token(cfg: dict, base: str, server_dir: Path) -> str:
    """เซิร์ฟเวอร์อยู่เครื่องเดียวกัน: ใช้รหัสเดิมถ้ายังใช้ได้ ไม่อย่างนั้นสร้างเครื่องใหม่ให้เลย"""
    say(t("\n2) รหัสเครื่องสแกน", "\n2) Scanner device code"))
    old = cfg.get("device_token", "")
    if old and (name := ping(base, old)):
        say(t(f'   [OK] ใช้รหัสเดิม เซิร์ฟเวอร์รู้จักเครื่องนี้ในชื่อ "{name}"', "   [OK] Using the existing device code"))
        return old
    py = server_dir / ".venv" / "Scripts" / "python.exe"
    name = f"ประตู ({socket.gethostname()})"
    out = subprocess.run([str(py), "-m", "app.cli", "create-device", "--name", name], cwd=server_dir,
                         capture_output=True, text=True, encoding="utf-8", errors="replace",
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    m = re.search(r"X-Device-Token:\s*(\S+)", out.stdout)
    if out.returncode != 0 or not m or not ping(base, m.group(1)):
        stop(t("สร้างรหัสเครื่องอัตโนมัติไม่สำเร็จ ", "Could not create the device code ")
             + (out.stderr.strip().splitlines() or [""])[-1])
    say(t(f'   [OK] สร้างเครื่อง "{name}" ในเซิร์ฟเวอร์ให้แล้ว (ดูหรือปิดใช้งานได้ที่หน้าตั้งค่าในเว็บ)',
          "   [OK] Device code created on the server (see Settings in the web page)"))
    return m.group(1)


def setup_token(cfg: dict, base: str) -> str:
    say(t("\n2) รหัสเครื่องสแกน", "\n2) Scanner device code"))
    say(t("   เปิดเว็บหลังบ้าน > ตั้งค่า > เครื่องสแกนและการสำรองข้อมูล > ตั้งชื่อเครื่อง > สร้างรหัสเครื่อง > คัดลอกรหัส",
          "   In the admin web page: Settings > 2nd tab > name the device > create device code > copy it"))
    say(t("   แล้ววางที่นี่ (คลิกขวาในหน้าต่างนี้เพื่อวาง)", "   Paste it here (right-click in this window to paste)"))
    verify = str(CA) if base.startswith("https") else True
    old = cfg.get("device_token", "")
    keep = t("ใช้รหัสเดิม", "keep")
    while True:
        tok = ask(t("   รหัสเครื่อง", "   Device code"), keep if old else "")
        tok = old if tok == keep else tok
        if not tok:
            continue
        try:
            r = httpx.get(f"{base}/api/v1/scanner/ping", headers={"X-Device-Token": tok}, verify=verify, timeout=8)
        except httpx.HTTPError as e:
            stop(t(f"ติดต่อเซิร์ฟเวอร์ไม่ได้ ({type(e).__name__})", f"Cannot reach the server ({type(e).__name__})"))
        if r.status_code == 200:
            say(t(f"   [OK] เซิร์ฟเวอร์รู้จักเครื่องนี้ในชื่อ \"{r.json().get('device')}\"", "   [OK] The server accepted this device code"))
            return tok
        say(t("   [x] รหัสไม่ถูกต้องหรือถูกปิดใช้งานแล้ว ลองคัดลอกใหม่ หรือสร้างรหัสใหม่ในเว็บ",
              "   [x] Wrong or disabled code. Copy it again, or create a new one in the web page"))


# ------------------------------------------------------------ 3. กล้อง
def setup_camera(cfg: dict) -> int:
    import cv2

    from facescan.camera import open_camera
    say(t("\n3) กล้อง", "\n3) Camera"))
    if os.getenv("FS_CAMERA", "").isdigit():  # ใช้ตอนทดสอบตัวติดตั้ง: ไม่เปิดกล้อง
        say(t(f"   ใช้กล้อง {os.environ['FS_CAMERA']} ตามที่ตั้งไว้", f"   Using camera {os.environ['FS_CAMERA']} (preset)"))
        return int(os.environ["FS_CAMERA"])
    say(t("   กำลังหากล้องที่ต่ออยู่...", "   Looking for cameras..."))
    found = []
    for i in range(6):
        cap = open_camera(i, cfg.get("width", 1920), cfg.get("height", 1080), cfg.get("fps", 30), cfg.get("backend", "dshow"))
        ok, frame = cap.read() if cap.isOpened() else (False, None)
        if ok and frame is not None:
            found.append((i, frame.shape[1], frame.shape[0]))
        cap.release()
    if not found:
        stop(t("ไม่พบกล้อง ตรวจว่าเสียบกล้องแล้ว และไม่มีโปรแกรมอื่นใช้กล้องอยู่ (เช่น Zoom, Teams, โปรแกรมสแกนที่เปิดค้าง)",
               "No camera found. Check the camera is plugged in and no other program is using it (Zoom, Teams, an open scanner window)"))
    for i, w, h in found:
        say(t(f"   กล้อง {i}: {w}x{h}", f"   Camera {i}: {w}x{h}"))
    say(t("   จะเปิดภาพจากกล้องให้ดูทีละตัว: กด y ถ้าเป็นกล้องที่จะใช้ที่ประตู, กด n ดูตัวถัดไป",
          "   Each camera will open in a window: press y to use it at the gate, n for the next one"))
    while True:
        for i, w, h in sorted(found, key=lambda f: -f[1] * f[2]):  # ความละเอียดสูงสุดก่อน (มักเป็นกล้อง USB)
            cap = open_camera(i, cfg.get("width", 1920), cfg.get("height", 1080), cfg.get("fps", 30), cfg.get("backend", "dshow"))
            win = f"Camera {i}  -  y = use this camera   n = next"
            cv2.namedWindow(win, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(win, 960, 540)
            choice = None
            while choice is None:
                ok, frame = cap.read()
                if ok:
                    cv2.imshow(win, cv2.flip(frame, 1))
                k = cv2.waitKey(30) & 0xFF
                if k in (ord("y"), ord("Y"), 13):
                    choice = True
                elif k in (ord("n"), ord("N"), 27) or cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                    choice = False
            cap.release()
            cv2.destroyAllWindows()
            if choice:
                say(t(f"   [OK] ใช้กล้อง {i} ({w}x{h})", f"   [OK] Using camera {i} ({w}x{h})"))
                if w < 1280:
                    say(t("   [!] กล้องนี้ความละเอียดต่ำ ใช้ทดลองได้ แต่ที่ประตูจริงควรใช้กล้อง Full HD",
                          "   [!] Low resolution camera: fine for testing, use a Full HD camera at the gate"))
                return i
        say(t("   ยังไม่ได้เลือกกล้อง วนดูใหม่อีกรอบ", "   No camera chosen, showing them again"))


# ------------------------------------------------------------ 4. ปุ่มลัด
def write_bat(name: str, body: str) -> None:
    text = "@echo off\r\nchcp 65001 >nul\r\nset PYTHONIOENCODING=utf-8\r\ncd /d \"%~dp0\"\r\n" + body.replace("\n", "\r\n")
    (ROOT / name).write_bytes(text.encode("utf-8"))


def write_shortcuts() -> None:
    write_bat("scan.bat", "title FaceScanner\n.venv\\Scripts\\python run_scanner.py %*\nif errorlevel 1 pause\n")
    # หน้าต่างดำของ Windows 10 แสดงไทยไม่ได้: ใช้ไทยเฉพาะใน Windows Terminal (มี WT_SESSION)
    write_bat("enroll.bat", """title FaceScanner enroll
if defined WT_SESSION (
  set "M0=ลงทะเบียนใบหน้านักเรียน (ต้องมีใบยินยอมก่อน)"
  set "M1=ชื่อผู้ใช้ผู้ดูแลระบบ (ที่ใช้เข้าเว็บ): "
  set "M2=รหัสนักเรียน (ว่าง = จบ): "
  set "M3=เลขที่ใบยินยอม (บันทึกในเว็บแล้ว กด Enter ข้าม): "
) else (
  set "M0=Enroll student faces (consent form required)"
  set "M1=Admin username (the one for the web page): "
  set "M2=Student code (empty = finish): "
  set "M3=Consent form number (already recorded in the web page? press Enter): "
)
echo %M0%
echo.
set /p USERNAME_=%M1%
:again
echo.
set CODE=
set /p CODE=%M2%
if "%CODE%"=="" goto :eof
set DOC=
set /p DOC=%M3%
if "%DOC%"=="" (
  .venv\\Scripts\\python enroll.py --student-code "%CODE%" --username "%USERNAME_%"
) else (
  .venv\\Scripts\\python enroll.py --student-code "%CODE%" --username "%USERNAME_%" --record-consent GUARDIAN --consent-doc "%DOC%"
)
goto again
""")
    write_bat("accuracy.bat", "title FaceScanner accuracy\n.venv\\Scripts\\python accuracy_report.py\npause\n")


def main() -> None:
    ap = argparse.ArgumentParser(description="FaceScanner scanner setup")
    ap.add_argument("--local-server", type=Path, metavar="SERVER_DIR",
                    help="server on this computer (server folder): no questions about address and device code")
    args = ap.parse_args()
    say("=" * 60)
    say(t(" ตั้งค่าเครื่องสแกน FaceScanner", " FaceScanner scanner setup"))
    say("=" * 60)
    cfg = load()
    if args.local_server:
        DATA.mkdir(exist_ok=True)
        shutil.copyfile(args.local_server / "data" / "tls" / "ca.crt", CA)
        base = setup_server(cfg, "https://localhost:8000")
        tok = auto_token(cfg, base, args.local_server.resolve())
    else:
        base = setup_server(cfg)
        tok = setup_token(cfg, base)
    cam = setup_camera(cfg)
    cfg.update(api_url=base, device_token=tok, camera=cam, ca_cert="")
    if yes(t("\n4) เปิดหน้าจอสแกนแบบเต็มจอ (แนะนำสำหรับจอที่ประตู)?", "\n4) Full screen scanner (recommended for the gate screen)?"),
           default=False):
        cfg["fullscreen"] = True
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    write_shortcuts()
    if not args.local_server:
        say("\n" + "=" * 60)
        say(t(" ตั้งค่าเครื่องสแกนเสร็จแล้ว", " Scanner setup done"))
        say("=" * 60)


if __name__ == "__main__":
    main()
