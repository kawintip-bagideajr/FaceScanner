"""เลื่อนชั้น / ย้ายห้อง (ADMIN เท่านั้น)

- ใบหน้าและความยินยอมผูกกับ student_id ไม่ใช่ห้อง ย้ายแล้วสแกนหน้าได้ทันทีโดยไม่ต้องลงทะเบียนใหม่
- ประวัติการเข้าเรียนเดิมไม่ถูกแก้
- เลื่อนชั้นทั้งโรงเรียน: ดูแผนก่อน (GET /promotion/plan) -> ลองดูผล (dry_run) -> ยืนยัน
  ยกเลิกทั้งชุดได้ภายหลัง (POST /promotion/batches/{id}/undo)
- ม.6 เลือก "จบการศึกษา" = ปิดใช้งาน (หายจากรายชื่อและเครื่องสแกน แต่ข้อมูลยังอยู่)
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Classroom, ClassroomMove, Role, Student, User, utcnow
from ..schemas import grade_from_name
from ..security import require_roles
from ..services.common import audit, room_sort_key
from .deps import get_student_or_404

router = APIRouter(prefix="/admin", tags=["promotion"])
Admin = Depends(require_roles(Role.ADMIN))

Action = Literal["MOVE", "GRADUATE", "STAY"]


class PlanRow(BaseModel):
    from_classroom_id: int
    from_name: str
    grade: int | None
    students: int
    action: Action
    to_name: str | None = None


class PromotionRowIn(BaseModel):
    from_classroom_id: int
    action: Action
    to_name: str | None = Field(default=None, max_length=32)


class PromotionIn(BaseModel):
    rows: list[PromotionRowIn] = Field(min_length=1)
    dry_run: bool = False


class PromotionOut(BaseModel):
    dry_run: bool
    batch_id: str | None
    moved: int
    graduated: int
    rooms_created: list[str]
    warnings: list[str]


class BatchOut(BaseModel):
    batch_id: str
    moved_at: datetime
    moved: int
    graduated: int
    undone: bool


class UndoOut(BaseModel):
    restored: int
    skipped: list[str]


class MoveIn(BaseModel):
    student_ids: list[int] = Field(min_length=1, max_length=500)
    to_classroom_id: int
    roll_no: int | None = Field(default=None, ge=1, le=99, description="ใช้ได้เมื่อย้ายคนเดียว")


class MoveOut(BaseModel):
    moved: int
    warnings: list[str]


class MoveHistoryRow(BaseModel):
    moved_at: datetime
    kind: str
    from_name: str | None
    to_name: str | None
    from_roll_no: int | None
    to_roll_no: int | None
    undone: bool


_GRADE_RE = re.compile(r"((?:ม|m)\s*\.?\s*)([1-6])(?!\d)", re.IGNORECASE)


def next_room_name(name: str) -> str | None:
    """'ม.1/2' -> 'ม.2/2', ม.6 หรือชื่อที่อ่านชั้นไม่ได้ -> None"""
    m = _GRADE_RE.search(name)
    if not m or int(m.group(2)) >= 6:
        return None
    return name[:m.start(2)] + str(int(m.group(2)) + 1) + name[m.end(2):]


def _active_in(db: Session, room_id: int) -> list[Student]:
    rows = db.scalars(select(Student).where(Student.classroom_id == room_id, Student.active.is_(True))).all()
    return sorted(rows, key=lambda s: (s.roll_no is None, s.roll_no or 0, s.student_code))


def record_move(db: Session, s: Student, *, to_room: int | None, to_roll: int | None, kind: str,
                user: User, batch_id: str | None = None) -> None:
    db.add(ClassroomMove(student_id=s.id, from_classroom_id=s.classroom_id, to_classroom_id=to_room,
                         from_roll_no=s.roll_no, to_roll_no=to_roll, kind=kind, batch_id=batch_id,
                         moved_by=user.id))


# ---------------------------------------------------------------- เลื่อนชั้นทั้งโรงเรียน
@router.get("/promotion/plan", response_model=list[PlanRow])
def promotion_plan(db: Session = Depends(get_db), _: User = Admin):
    """แผนที่ระบบแนะนำ: ม.1/x -> ม.2/x ... ม.6 -> จบการศึกษา (แก้ได้ก่อนยืนยัน)"""
    out = []
    for c in sorted(db.scalars(select(Classroom)), key=lambda c: room_sort_key(c.name)):
        n = len(_active_in(db, c.id))
        if n == 0:
            continue
        nxt = next_room_name(c.name)
        if c.grade == 6:
            action, to = "GRADUATE", None
        elif nxt:
            action, to = "MOVE", nxt
        else:
            action, to = "STAY", None
        out.append(PlanRow(from_classroom_id=c.id, from_name=c.name, grade=c.grade, students=n,
                           action=action, to_name=to))
    return out


@router.post("/promotion", response_model=PromotionOut)
def run_promotion(body: PromotionIn, db: Session = Depends(get_db), user: User = Admin):
    rooms = {c.id: c for c in db.scalars(select(Classroom))}
    by_name = {c.name: c for c in rooms.values()}
    seen: set[int] = set()
    for r in body.rows:
        if r.from_classroom_id not in rooms:
            raise HTTPException(404, f"ไม่พบห้อง id {r.from_classroom_id}")
        if r.from_classroom_id in seen:
            raise HTTPException(422, f"ห้อง {rooms[r.from_classroom_id].name} อยู่ในรายการซ้ำ")
        seen.add(r.from_classroom_id)
        if r.action == "MOVE":
            r.to_name = (r.to_name or "").strip()
            if not r.to_name:
                raise HTTPException(422, f"ห้อง {rooms[r.from_classroom_id].name}: ยังไม่ได้ใส่ห้องปลายทาง")
            if r.to_name == rooms[r.from_classroom_id].name:
                raise HTTPException(422, f"ห้อง {r.to_name}: ห้องปลายทางเป็นห้องเดิม")

    leaving = {r.from_classroom_id for r in body.rows if r.action != "STAY"}
    batch_id = str(uuid.uuid4())
    created: list[str] = []
    warnings: list[str] = []
    moved = graduated = 0

    # คำนวณทั้งหมดจากสถานะก่อนย้าย แล้วค่อยแก้ทีเดียว (ห้องปลายทางอาจเป็นห้องต้นทางของอีกแถว)
    sources = {r.from_classroom_id: _active_in(db, r.from_classroom_id) for r in body.rows if r.action != "STAY"}
    taken: dict[str, set[int]] = {}
    plan: list[tuple[Student, Classroom | None, int | None]] = []
    for r in sorted(body.rows, key=lambda r: room_sort_key(rooms[r.from_classroom_id].name)):
        if r.action == "STAY":
            continue
        if r.action == "GRADUATE":
            plan.extend((s, None, s.roll_no) for s in sources[r.from_classroom_id])
            continue
        target = by_name.get(r.to_name)
        if target is None:
            target = Classroom(name=r.to_name, grade=grade_from_name(r.to_name))
            db.add(target)
            db.flush()
            by_name[target.name] = target
            created.append(target.name)
        if target.name not in taken:
            stay = [] if target.id in leaving else _active_in(db, target.id)
            taken[target.name] = {s.roll_no for s in stay if s.roll_no is not None}
        for s in sources[r.from_classroom_id]:
            roll = s.roll_no
            if roll is not None and roll in taken[target.name]:
                warnings.append(f"{s.student_code} {s.first_name}: เลขที่ {roll} ซ้ำใน {target.name} ล้างเลขที่ไว้ให้ใส่ใหม่")
                roll = None
            if roll is not None:
                taken[target.name].add(roll)
            plan.append((s, target, roll))

    for s, target, roll in plan:
        if target is None:
            record_move(db, s, to_room=None, to_roll=s.roll_no, kind="GRADUATE", user=user, batch_id=batch_id)
            s.active = False
            graduated += 1
        else:
            record_move(db, s, to_room=target.id, to_roll=roll, kind="PROMOTE", user=user, batch_id=batch_id)
            s.classroom_id, s.roll_no = target.id, roll
            moved += 1

    if body.dry_run or not plan:
        db.rollback()
        return PromotionOut(dry_run=body.dry_run, batch_id=None, moved=moved, graduated=graduated,
                            rooms_created=created, warnings=warnings)
    audit(db, "PROMOTE", "student", batch_id, user_id=user.id, moved=moved, graduated=graduated,
          rooms_created=created)
    db.commit()
    return PromotionOut(dry_run=False, batch_id=batch_id, moved=moved, graduated=graduated,
                        rooms_created=created, warnings=warnings)


@router.get("/promotion/batches", response_model=list[BatchOut])
def list_batches(db: Session = Depends(get_db), _: User = Admin):
    rows = db.scalars(select(ClassroomMove).where(ClassroomMove.batch_id.is_not(None))
                      .order_by(ClassroomMove.id.desc())).all()
    out: dict[str, BatchOut] = {}
    for m in rows:
        b = out.setdefault(m.batch_id, BatchOut(batch_id=m.batch_id, moved_at=m.moved_at, moved=0, graduated=0,
                                                undone=m.undone_at is not None))
        if m.kind == "GRADUATE":
            b.graduated += 1
        else:
            b.moved += 1
    return list(out.values())[:20]


@router.post("/promotion/batches/{batch_id}/undo", response_model=UndoOut)
def undo_batch(batch_id: str, db: Session = Depends(get_db), user: User = Admin):
    moves = db.scalars(select(ClassroomMove).where(ClassroomMove.batch_id == batch_id)
                       .order_by(ClassroomMove.id.desc())).all()
    if not moves:
        raise HTTPException(404, "ไม่พบการเลื่อนชั้นชุดนี้")
    if all(m.undone_at is not None for m in moves):
        raise HTTPException(409, "ยกเลิกชุดนี้ไปแล้ว")
    restored, skipped = 0, []
    now = utcnow()
    for m in moves:
        if m.undone_at is not None:
            continue
        s = db.get(Student, m.student_id)
        if m.kind == "GRADUATE":
            ok = s is not None and not s.active
            if ok:
                s.active = True
        else:
            ok = s is not None and s.active and s.classroom_id == m.to_classroom_id
            if ok:
                s.classroom_id, s.roll_no = m.from_classroom_id, m.from_roll_no
        if ok:
            restored += 1
        elif s is not None:
            skipped.append(f"{s.student_code} {s.first_name}: ถูกแก้ไขหลังเลื่อนชั้นแล้ว ไม่ได้ย้ายกลับ")
        m.undone_at = now
    audit(db, "PROMOTE_UNDO", "student", batch_id, user_id=user.id, restored=restored, skipped=len(skipped))
    db.commit()
    return UndoOut(restored=restored, skipped=skipped)


# ---------------------------------------------------------------- ย้ายห้องรายคน
@router.post("/students/move", response_model=MoveOut)
def move_students(body: MoveIn, db: Session = Depends(get_db), user: User = Admin):
    target = db.get(Classroom, body.to_classroom_id)
    if target is None:
        raise HTTPException(404, "ไม่พบห้องปลายทาง")
    if body.roll_no is not None and len(body.student_ids) != 1:
        raise HTTPException(422, "กำหนดเลขที่ได้เฉพาะตอนย้ายทีละคน")
    students = [get_student_or_404(db, sid) for sid in dict.fromkeys(body.student_ids)]
    ids = {s.id for s in students}
    taken = {s.roll_no for s in _active_in(db, target.id) if s.id not in ids and s.roll_no is not None}
    if body.roll_no is not None and body.roll_no in taken:
        raise HTTPException(409, f"เลขที่ {body.roll_no} มีแล้วใน {target.name}")
    warnings: list[str] = []
    moved = 0
    for s in sorted(students, key=lambda s: (s.roll_no is None, s.roll_no or 0)):
        if s.classroom_id == target.id and body.roll_no is None:
            continue
        roll = body.roll_no if body.roll_no is not None else s.roll_no
        if roll is not None and roll in taken:
            warnings.append(f"{s.student_code} {s.first_name}: เลขที่ {roll} ซ้ำใน {target.name} ล้างเลขที่ไว้ให้ใส่ใหม่")
            roll = None
        if roll is not None:
            taken.add(roll)
        record_move(db, s, to_room=target.id, to_roll=roll, kind="TRANSFER", user=user)
        s.classroom_id, s.roll_no = target.id, roll
        moved += 1
    audit(db, "MOVE", "student", None, user_id=user.id, to=target.name, students=sorted(ids))
    db.commit()
    return MoveOut(moved=moved, warnings=warnings)


@router.get("/students/{student_id}/moves", response_model=list[MoveHistoryRow])
def student_moves(student_id: int, db: Session = Depends(get_db), _: User = Admin):
    get_student_or_404(db, student_id)
    names = {c.id: c.name for c in db.scalars(select(Classroom))}
    rows = db.scalars(select(ClassroomMove).where(ClassroomMove.student_id == student_id)
                      .order_by(ClassroomMove.id.desc())).all()
    return [MoveHistoryRow(moved_at=m.moved_at, kind=m.kind, from_name=names.get(m.from_classroom_id),
                           to_name=names.get(m.to_classroom_id), from_roll_no=m.from_roll_no,
                           to_roll_no=m.to_roll_no, undone=m.undone_at is not None) for m in rows]
