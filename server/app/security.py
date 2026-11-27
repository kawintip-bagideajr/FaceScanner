"""รหัสผ่าน (scrypt), JWT สำหรับผู้ใช้, token สำหรับเครื่องสแกน"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import Device, Role, User, UserCredential, utcnow

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1


# ---------------------------------------------------------------- นโยบายรหัสผ่าน
MIN_PASSWORD = 10
_COMMON = {
    "password", "password1", "password12", "password123", "password1234", "passw0rd", "p@ssw0rd", "p@ssword",
    "qwerty", "qwerty123", "qwertyuiop", "asdfghjkl", "zxcvbnm", "abc123", "abcd1234", "abcdefgh", "abcdefghij",
    "admin", "admin123", "admin1234", "administrator", "welcome", "welcome1", "letmein", "iloveyou", "teacher",
    "teacher123", "school", "school123", "student", "facescanner", "changeme", "1q2w3e4r", "1q2w3e4r5t",
    "123456789", "1234567890", "0123456789", "987654321", "11111111", "00000000", "12341234", "88888888",
}


def _char_classes(pw: str) -> int:
    lower = any(c.isalpha() and c.islower() for c in pw)
    upper = any(c.isalpha() and c.isupper() for c in pw)
    other_letter = any(c.isalpha() and not c.islower() and not c.isupper() for c in pw)  # ตัวอักษรไทย
    digit = any(c.isdigit() for c in pw)
    symbol = any(not c.isalnum() for c in pw)
    return sum((lower or upper or other_letter, digit, symbol)) + (lower and upper)


def password_problem(pw: str, username: str = "", display_name: str = "") -> str | None:
    """คืนเหตุผลภาษาไทยถ้ารหัสผ่านอ่อนเกินไป ไม่อย่างนั้น None"""
    if len(pw) < MIN_PASSWORD:
        return f"รหัสผ่านต้องยาวอย่างน้อย {MIN_PASSWORD} ตัว"
    if len(pw) > 128:
        return "รหัสผ่านยาวเกิน 128 ตัว"
    low = pw.lower()
    if low in _COMMON or low.rstrip("!@#.0123456789") in _COMMON:
        return "รหัสผ่านนี้เดาง่ายเกินไป ใช้รหัสอื่น"
    if len(set(pw)) < 4:
        return "รหัสผ่านใช้ตัวอักษรซ้ำกันมากเกินไป"
    if low.isdigit() and (low in "01234567890123456789" or low in "98765432109876543210"):
        return "รหัสผ่านเป็นตัวเลขเรียงกัน เดาง่ายเกินไป"
    for name in (username, *display_name.split()):
        if len(name) >= 3 and name.lower() in low:
            return "รหัสผ่านห้ามมีชื่อผู้ใช้หรือชื่อของเจ้าของบัญชี"
    if _char_classes(pw) < 2:
        return "รหัสผ่านต้องผสมอย่างน้อย 2 แบบ เช่น ตัวอักษรกับตัวเลข หรือตัวอักษรกับสัญลักษณ์"
    return None


def session_generation(db: Session, user_id: int) -> int:
    c = db.get(UserCredential, user_id)
    return c.generation if c else 0


def revoke_sessions(db: Session, user_id: int) -> None:
    """token ทั้งหมดของผู้ใช้คนนี้ใช้ไม่ได้ (เปลี่ยนรหัสผ่าน/ปิดบัญชี)"""
    c = db.get(UserCredential, user_id) or UserCredential(user_id=user_id, generation=0)
    c.generation = (c.generation or 0) + 1
    c.changed_at = utcnow()
    db.add(c)
    db.flush()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${b64(salt)}${b64(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64),
                            n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except (ValueError, TypeError):
        return False


def create_access_token(user: User, generation: int = 0) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user.id), "role": user.role.value, "gen": generation, "iat": now,
               "exp": now + timedelta(minutes=settings.jwt_ttl_minutes)}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def new_device_token() -> str:
    return "dev_" + secrets.token_urlsafe(32)


def hash_device_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


_bearer = HTTPBearer(auto_error=False)


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
                 db: Session = Depends(get_db)) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "ต้องเข้าสู่ระบบ")
    try:
        payload = jwt.decode(creds.credentials, settings.jwt_secret, algorithms=["HS256"])
        user = db.get(User, int(payload["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "token ไม่ถูกต้องหรือหมดอายุ") from None
    if user is None or not user.active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "บัญชีถูกปิดใช้งาน")
    if payload.get("gen", 0) != session_generation(db, user.id):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "รหัสผ่านถูกเปลี่ยนแล้ว กรุณาเข้าสู่ระบบใหม่")
    return user


def require_roles(*roles: Role):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "ไม่มีสิทธิ์เข้าถึง")
        return user
    return dep


def current_device(x_device_token: str | None = Header(default=None),
                   db: Session = Depends(get_db)) -> Device:
    if not x_device_token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "ต้องมี X-Device-Token")
    dev = db.query(Device).filter(Device.token_hash == hash_device_token(x_device_token)).one_or_none()
    if dev is None or not dev.active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "เครื่องสแกนไม่ได้รับอนุญาต")
    dev.last_seen_at = utcnow()
    db.commit()
    return dev
