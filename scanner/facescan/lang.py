"""ภาษาของข้อความในหน้าต่างดำ (console)

หน้าต่างดำแบบเก่าของ Windows 10 (conhost) ไม่มีฟอนต์ไทย ข้อความไทยกลายเป็นกล่องสี่เหลี่ยมอ่านไม่ออก
Windows Terminal (ค่าเริ่มต้นของ Windows 11) และ VS Code แสดงไทยได้ -> ใช้ไทยเฉพาะตอนนั้น นอกนั้นอังกฤษ
บังคับได้ด้วย FS_LANG=th หรือ FS_LANG=en
จอกล้องและหน้าเว็บไม่เกี่ยว (วาดด้วยฟอนต์ของตัวเอง แสดงไทยเสมอ)
"""
from __future__ import annotations

import os


def _thai_console() -> bool:
    forced = os.environ.get("FS_LANG", "").lower()
    if forced:
        return forced.startswith("th")
    return bool(os.environ.get("WT_SESSION") or os.environ.get("TERM_PROGRAM"))


THAI = _thai_console()


def t(th: str, en: str) -> str:
    return th if THAI else en
