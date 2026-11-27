"""รหัสบนบัตร QR: "FS1" + base32(student_id 4 ไบต์ + version 2 ไบต์) + base32(HMAC-SHA256 10 ไบต์)

- ยาว 29 ตัวอักษร ใช้แค่ A-Z, 2-7 และ 1 -> QR โหมด alphanumeric รุ่น 2 (25x25 จุด) อ่านง่ายแม้บัตรเก่า
- ไม่มีชื่อหรือรหัสนักเรียนในรหัส ใครถ่ายรูปบัตรไปก็อ่านไม่ออกว่าเป็นใคร
- กุญแจลับเก็บที่ data/qr_secret (หรือ FS_QR_SECRET) ถ้ากุญแจเปลี่ยน บัตรทั้งหมดต้องพิมพ์ใหม่
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import struct
from functools import lru_cache

from sqlalchemy.orm import Session

from ..config import settings
from ..models import QrCard, Student

PREFIX = "FS1"
TOKEN_LEN = 29


@lru_cache(maxsize=1)
def _secret() -> bytes:
    env = os.getenv("FS_QR_SECRET")
    if env:
        return env.encode()
    p = settings.data_dir / "qr_secret"
    if not p.exists():
        p.write_text(secrets.token_urlsafe(48), encoding="utf-8")
    return p.read_text(encoding="utf-8").strip().encode()


def _b32(b: bytes) -> str:
    return base64.b32encode(b).decode().rstrip("=")


def _sig(body: bytes) -> str:
    return _b32(hmac.new(_secret(), PREFIX.encode() + body, hashlib.sha256).digest()[:10])


def make_token(student_id: int, version: int) -> str:
    body = struct.pack(">IH", student_id, version)
    return PREFIX + _b32(body) + _sig(body)


class BadToken(ValueError):
    pass


def parse_token(raw: str) -> tuple[int, int]:
    """คืน (student_id, version) ถ้าลายมือชื่อถูกต้อง ไม่อย่างนั้น BadToken"""
    t = "".join(raw.split()).upper()
    if len(t) != TOKEN_LEN or not t.startswith(PREFIX):
        raise BadToken("รูปแบบไม่ถูกต้อง")
    body_s, sig = t[3:13], t[13:]
    try:
        body = base64.b32decode(body_s + "======")
    except ValueError:
        raise BadToken("รูปแบบไม่ถูกต้อง") from None
    if len(body) != 6 or not hmac.compare_digest(_sig(body), sig):
        raise BadToken("ลายมือชื่อไม่ถูกต้อง")
    return struct.unpack(">IH", body)


def card_for(db: Session, student: Student, user_id: int | None = None) -> QrCard:
    """บัตรปัจจุบันของนักเรียน สร้างใบแรกให้ถ้ายังไม่มี"""
    c = db.get(QrCard, student.id)
    if c is None:
        c = QrCard(student_id=student.id, version=1, issued_by=user_id)
        db.add(c)
        db.flush()
    return c


def resolve(db: Session, raw: str) -> tuple[Student | None, str | None]:
    """รหัสจากเครื่องอ่าน -> (นักเรียน, None) หรือ (None, เหตุผล: INVALID_QR / REVOKED_QR)"""
    try:
        sid, ver = parse_token(raw)
    except BadToken:
        return None, "INVALID_QR"
    card = db.get(QrCard, sid)
    student = db.get(Student, sid)
    if card is None or student is None:
        return None, "INVALID_QR"
    if card.version != ver:
        return None, "REVOKED_QR"
    return student, None
