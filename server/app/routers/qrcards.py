"""บัตร QR (ADMIN): ดึงข้อมูลไปพิมพ์บัตร และออกบัตรใหม่เมื่อบัตรหาย/ถูกเอาไปให้คนอื่นใช้"""
from __future__ import annotations

import segno
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Classroom, QrCard, Role, Student, User, utcnow
from ..security import require_roles
from ..services.common import audit, student_sort_key
from ..services.qr import card_for, make_token
from .deps import get_student_or_404

router = APIRouter(prefix="/admin", tags=["qr"])
Admin = Depends(require_roles(Role.ADMIN))


class CardOut(BaseModel):
    student_id: int
    student_code: str
    full_name: str
    nickname: str | None
    classroom: str | None
    roll_no: int | None
    version: int
    svg: str  # รูป QR แบบ SVG ฝังในหน้าเว็บได้เลย (ไม่ส่งรหัสดิบ ลดโอกาสหลุดไปที่อื่น)


def _svg(token: str) -> str:
    # error='m' + boost -> segno ใช้ระดับแก้ผิดสูงสุดที่ยังได้รุ่นเดิม (บัตรเปื้อน/ยับยังอ่านได้)
    return segno.make(token, error="m", micro=False).svg_inline(scale=1, border=2, omitsize=True)


def _out(s: Student, card: QrCard, rooms: dict[int, str]) -> CardOut:
    return CardOut(student_id=s.id, student_code=s.student_code, full_name=f"{s.first_name} {s.last_name}",
                   nickname=s.nickname, classroom=rooms.get(s.classroom_id), roll_no=s.roll_no,
                   version=card.version, svg=_svg(make_token(s.id, card.version)))


@router.get("/qr-cards", response_model=list[CardOut])
def list_cards(classroom_id: int | None = None, grade: int | None = None, student_id: int | None = None,
               db: Session = Depends(get_db), user: User = Admin):
    """บัตรของนักเรียนที่ยังใช้งานอยู่ (สร้างบัตรใบแรกให้คนที่ยังไม่มี)"""
    q = select(Student).where(Student.active.is_(True))
    if classroom_id is not None:
        q = q.where(Student.classroom_id == classroom_id)
    if grade is not None:
        q = q.join(Classroom, Classroom.id == Student.classroom_id).where(Classroom.grade == grade)
    if student_id is not None:
        q = q.where(Student.id == student_id)
    rooms_all = {c.id: c for c in db.scalars(select(Classroom))}
    students = sorted(db.scalars(q), key=lambda s: student_sort_key(s, rooms_all))
    names = {i: c.name for i, c in rooms_all.items()}
    out = [_out(s, card_for(db, s, user.id), names) for s in students]
    db.commit()
    return out


@router.post("/students/{student_id}/qr-card/reissue", response_model=CardOut)
def reissue(student_id: int, db: Session = Depends(get_db), user: User = Admin):
    """ออกบัตรใหม่ บัตรเดิมสแกนไม่ผ่านทันที (ขึ้นว่า บัตรถูกยกเลิก)"""
    s = get_student_or_404(db, student_id)
    if not s.active:
        raise HTTPException(409, "นักเรียนคนนี้ถูกปิดใช้งาน")
    card = card_for(db, s, user.id)
    card.version += 1
    card.issued_at, card.issued_by = utcnow(), user.id
    audit(db, "QR_REISSUE", "student", s.id, user_id=user.id, version=card.version)
    db.commit()
    return _out(s, card, {c.id: c.name for c in db.scalars(select(Classroom))})
