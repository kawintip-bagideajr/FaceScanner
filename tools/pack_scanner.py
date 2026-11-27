"""แพ็กโฟลเดอร์ scanner เป็น zip สำหรับติดตั้งบนคอมเครื่องอื่น

ไม่ใส่ข้อมูลในเครื่องนี้: .venv (ใช้ข้ามเครื่องไม่ได้), data (คิว, ใบหน้าที่ cache ไว้, log), config.json (มีรหัสเครื่อง)
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "scanner"
OUT = ROOT / "dist" / "FaceScanner-scanner.zip"
SKIP_DIRS = {".venv", "data", "__pycache__", ".pytest_cache", "tests"}
SKIP_FILES = {"config.json", "เปิดสแกน.bat", "ลงทะเบียนใบหน้า.bat", "วัดความแม่น.bat"}


def main() -> None:
    if not (SRC / "models" / "face_recognition_sface_2021dec.onnx").exists():
        sys.exit("[x] ไม่พบไฟล์โมเดลใน scanner\models")
    OUT.parent.mkdir(exist_ok=True)
    n = 0
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(SRC.rglob("*")):
            rel = p.relative_to(SRC)
            if p.is_dir() or SKIP_DIRS & set(rel.parts) or p.name in SKIP_FILES or p.suffix == ".pyc":
                continue
            z.write(p, Path("scanner") / rel)
            n += 1
        # ใบรับรองของโรงเรียน: เครื่องใหม่จะเชื่อเซิร์ฟเวอร์นี้ได้ทันทีโดยไม่ต้องดาวน์โหลดจากเครือข่าย
        ca = ROOT / "server" / "data" / "tls" / "ca.crt"
        if ca.exists():
            z.write(ca, "scanner/data/server-ca.crt")
            print("     ใส่ใบรับรองของเซิร์ฟเวอร์นี้ไว้ด้วยแล้ว")
        else:
            print("[!] ยังไม่มีใบรับรอง (python -m app.cli make-cert) เครื่องใหม่จะดาวน์โหลดเองตอนติดตั้ง")
    print(f"[OK] {OUT}  ({n} ไฟล์, {OUT.stat().st_size / 1e6:.0f} MB)")
    print("     คัดลอกไฟล์นี้ลง USB ไปที่คอมเครื่องใหม่ แตกไฟล์ (คลิกขวา > Extract All)")
    print("     แล้วดับเบิลคลิก scanner\INSTALL.bat")


if __name__ == "__main__":
    main()
