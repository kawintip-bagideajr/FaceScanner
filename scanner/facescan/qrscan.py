"""อ่านรหัสจากบัตร QR

เครื่องอ่านบาร์โค้ด USB ทำตัวเป็นคีย์บอร์ด ถ้า Windows ตั้งภาษาเป็นไทยอยู่ รหัส "FS1ABC..." จะกลายเป็น
"ฤฆๅฟิแ..." ไฟล์นี้แปลงกลับเป็นตัวอักษรอังกฤษตามผังแป้นเกษมณี (แป้นไทยมาตรฐานของ Windows)
"""
from __future__ import annotations

import re

PREFIX = "FS1"
TOKEN_LEN = 29
_TOKEN_RE = re.compile(r"^FS1[A-Z2-7]{26}$")

# แป้นเกษมณี: ตัวอักษรไทย -> ปุ่มอังกฤษที่ตำแหน่งเดียวกัน
_UNSHIFT_US = "`1234567890-=qwertyuiop[]\\asdfghjkl;'zxcvbnm,./"
_UNSHIFT_TH = "_ๅ/-ภถุึคตจขชๆไำพะัีรนยบลฃฟหกดเ้่าสวงผปแอิืทมใฝ"
_SHIFT_US = "~!@#$%^&*()_+QWERTYUIOP{}|ASDFGHJKL:\"ZXCVBNM<>?"
_SHIFT_TH = "%+๑๒๓๔ู฿๕๖๗๘๙๐\"ฎฑธํ๊ณฯญฐ,ฅฤฆฏโฌ็๋ษศซ.()ฉฮฺ์?ฒฬฦ"
assert len(_UNSHIFT_US) == len(_UNSHIFT_TH) and len(_SHIFT_US) == len(_SHIFT_TH)

# ตัวไทยที่ซ้ำกันระหว่างสองแถว (เช่น "-" "/" "_") เลือกแบบไม่กด shift ก่อน
THAI_TO_US = {**dict(zip(_SHIFT_TH, _SHIFT_US)), **dict(zip(_UNSHIFT_TH, _UNSHIFT_US))}


def normalize(raw: str) -> str:
    """ข้อความจากเครื่องอ่าน -> รหัสบัตรตัวพิมพ์ใหญ่ ไม่มีช่องว่าง (แปลงแป้นไทยกลับเป็นอังกฤษ)"""
    s = "".join(THAI_TO_US.get(ch, ch) for ch in raw)
    return "".join(s.split()).upper()


def looks_like_token(text: str) -> bool:
    """เช็กรูปแบบในเครื่องก่อนส่ง (ลายมือชื่อตรวจที่เซิร์ฟเวอร์) กันการสแกน QR อื่นที่ไม่ใช่บัตร"""
    return bool(_TOKEN_RE.match(text))
