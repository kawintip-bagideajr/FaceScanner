"""ตั้งค่าครั้งแรก: ระบบยังไม่มีผู้ใช้เลย -> สร้างบัญชีผู้ดูแลคนแรกจากหน้าเว็บ

ทำได้เฉพาะจากคอมพิวเตอร์ที่รันเซิร์ฟเวอร์ (localhost) กันคนอื่นในวง LAN มาสร้างบัญชีผู้ดูแลก่อน
หลังมีผู้ใช้คนแรกแล้ว endpoint นี้ปิดตัวเองถาวร
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Role, User
from ..schemas import TokenOut
from ..security import create_access_token, hash_password, password_problem
from ..services.common import audit

router = APIRouter(prefix="/setup", tags=["setup"])
_LOCAL = {"127.0.0.1", "::1", "localhost", "testclient"}


class SetupStatus(BaseModel):
    needs_admin: bool
    from_server_computer: bool


class FirstAdminIn(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(max_length=128)


def _is_local(request: Request) -> bool:
    return bool(request.client) and request.client.host in _LOCAL


def _no_users(db: Session) -> bool:
    return db.scalar(select(func.count()).select_from(User)) == 0


@router.get("/status", response_model=SetupStatus)
def status(request: Request, db: Session = Depends(get_db)):
    return SetupStatus(needs_admin=_no_users(db), from_server_computer=_is_local(request))


@router.post("/admin", response_model=TokenOut, status_code=201)
def first_admin(body: FirstAdminIn, request: Request, db: Session = Depends(get_db)):
    if not _no_users(db):
        raise HTTPException(409, "ระบบมีผู้ดูแลแล้ว เข้าสู่ระบบตามปกติ")
    if not _is_local(request):
        raise HTTPException(403, "สร้างบัญชีผู้ดูแลคนแรกได้จากคอมพิวเตอร์ที่รันเซิร์ฟเวอร์เท่านั้น (เปิดเว็บด้วยที่อยู่ localhost บนเครื่องนั้น)")
    if problem := password_problem(body.password, body.username, body.display_name):
        raise HTTPException(422, problem)
    u = User(username=body.username, password_hash=hash_password(body.password), role=Role.ADMIN,
             display_name=body.display_name.strip())
    db.add(u)
    db.flush()
    audit(db, "CREATE", "user", u.id, user_id=u.id, role="ADMIN", first_run=True)
    db.commit()
    return TokenOut(access_token=create_access_token(u), role=u.role, display_name=u.display_name)
