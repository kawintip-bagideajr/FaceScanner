from __future__ import annotations

import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..schemas import LoginIn, TokenOut, UserOut
from ..security import create_access_token, current_user, session_generation, verify_password
from ..services.common import audit

router = APIRouter(prefix="/auth", tags=["auth"])

# กันเดารหัสผ่าน (เก็บในหน่วยความจำ พอสำหรับเซิร์ฟเวอร์เครื่องเดียว รีสตาร์ทแล้วเริ่มนับใหม่)
# - เครื่อง + ชื่อผู้ใช้เดียวกัน ผิด 5 ครั้งใน 5 นาที -> ล็อกคู่นี้ 5 นาที
# - เครื่องเดียวกัน ผิดรวม 20 ครั้งใน 15 นาที (ไล่เดาหลายบัญชี) -> ล็อกเครื่องนั้น 15 นาที
# ล็อกตามเครื่อง ไม่ใช่ตามบัญชี: นักเรียนแกล้งใส่รหัสผิดจะล็อกแค่เครื่องตัวเอง ครูยังเข้าระบบจากเครื่องอื่นได้
_PAIR_MAX, _PAIR_WINDOW = 5, 300
_IP_MAX, _IP_WINDOW = 20, 900
_pair_fails: dict[tuple[str, str], list[float]] = defaultdict(list)
_ip_fails: dict[str, list[float]] = defaultdict(list)


def _recent(log: list[float], now: float, window: float) -> list[float]:
    return [t for t in log if now - t < window]


def _wait_min(log: list[float], now: float, window: float) -> int:
    return max(1, int((min(log) + window - now) // 60) + 1)


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> TokenOut:
    ip = request.client.host if request.client else "?"
    pair = (ip, body.username.lower())
    now = time.monotonic()
    _ip_fails[ip] = _recent(_ip_fails[ip], now, _IP_WINDOW)
    _pair_fails[pair] = _recent(_pair_fails[pair], now, _PAIR_WINDOW)
    if len(_ip_fails[ip]) >= _IP_MAX:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            f"เครื่องนี้ใส่รหัสผิดหลายครั้ง ลองใหม่ใน {_wait_min(_ip_fails[ip], now, _IP_WINDOW)} นาที")
    if len(_pair_fails[pair]) >= _PAIR_MAX:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            f"ใส่รหัสผิดหลายครั้ง ลองใหม่ใน {_wait_min(_pair_fails[pair], now, _PAIR_WINDOW)} นาที")

    user = db.scalar(select(User).where(User.username == body.username))
    if user is None or not user.active or not verify_password(body.password, user.password_hash):
        _pair_fails[pair].append(now)
        _ip_fails[ip].append(now)
        if user is not None:
            audit(db, "LOGIN_FAILED", "user", user.id, ip=ip)
            db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง")
    _pair_fails.pop(pair, None)
    audit(db, "LOGIN", "user", user.id, user_id=user.id, ip=ip)
    db.commit()
    return TokenOut(access_token=create_access_token(user, session_generation(db, user.id)), role=user.role, display_name=user.display_name)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)) -> User:
    return user
