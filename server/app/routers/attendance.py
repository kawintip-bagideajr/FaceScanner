"""การเข้าเรียน: รายวัน, แก้ไขโดยครู, สรุปภาคเรียน, ของตัวเอง (นักเรียน)"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AttendanceRecord, Classroom, DayClosure, Role, Student, Term, User
from ..schemas import AttendanceOut, DailyRow, ManualIn, TermSummaryRow
from ..security import current_user, require_roles
from ..services.attendance import set_manual, term_summary
from ..services.common import get_config, is_school_day, local_today, student_sort_key, term_for
from .deps import ensure_can_access_student, get_student_or_404, scope_classroom

router = APIRouter(tags=["attendance"])
Staff = Depends(require_roles(Role.ADMIN, Role.TEACHER))


def _students(db: Session, classroom_id: int | None, grade: int | None = None) -> list[Student]:
    q = select(Student).where(Student.active.is_(True))
    if classroom_id is not None:
        q = q.where(Student.classroom_id == classroom_id)
    if grade is not None:
        q = q.join(Classroom, Classroom.id == Student.classroom_id).where(Classroom.grade == grade)
    rooms = _rooms(db)
    return sorted(db.scalars(q), key=lambda s: student_sort_key(s, rooms))


def _rooms(db: Session) -> dict[int, Classroom]:
    return {c.id: c for c in db.scalars(select(Classroom))}


def _room_name(rooms: dict[int, Classroom], cid: int | None) -> str | None:
    return rooms[cid].name if cid in rooms else None


def _room_grade(rooms: dict[int, Classroom], cid: int | None) -> int | None:
    return rooms[cid].grade if cid in rooms else None


GradeQ = Query(default=None, ge=1, le=6, description="ระดับชั้น ม.1-ม.6")


@router.get("/attendance/daily", response_model=list[DailyRow])
def daily(day: date | None = None, classroom_id: int | None = None, grade: int | None = GradeQ,
          db: Session = Depends(get_db), user: User = Staff):
    day = day or local_today()
    cid = scope_classroom(user, classroom_id)
    students = _students(db, cid, grade)
    recs = {r.student_id: r for r in db.scalars(select(AttendanceRecord).where(
        AttendanceRecord.school_date == day,
        AttendanceRecord.student_id.in_([s.id for s in students])))}
    closed = db.get(DayClosure, day)
    pending_label = "NOT_YET" if (closed is None or closed.skipped) and is_school_day(db, day) else "NO_RECORD"
    rooms = _rooms(db)
    out = []
    for s in students:
        r = recs.get(s.id)
        out.append(DailyRow(
            student_id=s.id, student_code=s.student_code, name=f"{s.first_name} {s.last_name}",
            classroom=_room_name(rooms, s.classroom_id), grade=_room_grade(rooms, s.classroom_id),
            roll_no=s.roll_no, status=r.status.value if r else pending_label,
            method=r.method if r else None, check_in_at=r.check_in_at if r else None))
    return out


@router.put("/attendance/{student_id}/{day}", response_model=AttendanceOut)
def manual(student_id: int, day: date, body: ManualIn, db: Session = Depends(get_db), user: User = Staff):
    """ครู/แอดมินบันทึกหรือแก้สถานะเอง (เก็บประวัติใน audit log)"""
    s = get_student_or_404(db, student_id)
    ensure_can_access_student(user, s)
    if day > local_today():
        raise HTTPException(400, "บันทึกล่วงหน้าไม่ได้ (ใช้ใบลาแทน)")
    return set_manual(db, user, s, day, body.status, body.note)


def _resolve_term(db: Session, term_id: int | None) -> Term:
    term = db.get(Term, term_id) if term_id else term_for(db, local_today())
    if term is None:
        raise HTTPException(404, "ไม่พบภาคเรียน")
    return term


def _summary_rows(db: Session, term: Term, students: list[Student]) -> list[TermSummaryRow]:
    summ = term_summary(db, term, [s.id for s in students])
    rooms = _rooms(db)
    return [TermSummaryRow(
        student_id=s.id, student_code=s.student_code, name=f"{s.first_name} {s.last_name}",
        classroom=_room_name(rooms, s.classroom_id), grade=_room_grade(rooms, s.classroom_id),
        roll_no=s.roll_no, present=c["PRESENT"], late=c["LATE"], absent=c["ABSENT"],
        leave=c["LEAVE"], late_as_absent=c["LATE_AS_ABSENT"], total_absent=c["TOTAL_ABSENT"])
        for s in students for c in [summ[s.id]]]


@router.get("/reports/term-summary", response_model=list[TermSummaryRow])
def report_term(term_id: int | None = None, classroom_id: int | None = None, grade: int | None = GradeQ,
                db: Session = Depends(get_db), user: User = Staff):
    term = _resolve_term(db, term_id)
    return _summary_rows(db, term, _students(db, scope_classroom(user, classroom_id), grade))


@router.get("/me/attendance")
def my_attendance(term_id: int | None = None, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    if user.role != Role.STUDENT or user.student_id is None:
        raise HTTPException(403, "สำหรับบัญชีนักเรียนเท่านั้น")
    term = _resolve_term(db, term_id)
    s = get_student_or_404(db, user.student_id)
    recs = db.scalars(select(AttendanceRecord).where(
        AttendanceRecord.student_id == s.id,
        AttendanceRecord.school_date.between(term.start_date, term.end_date))
        .order_by(AttendanceRecord.school_date.desc())).all()
    return {
        "term": term.name,
        "summary": _summary_rows(db, term, [s])[0],
        "records": [AttendanceOut.model_validate(r) for r in recs],
    }


@router.get("/attendance/rules")
def rules(db: Session = Depends(get_db), _: User = Depends(current_user)):
    """กฎเวลาให้หน้าเว็บแสดง (ทุกบทบาทอ่านได้ แก้ได้เฉพาะแอดมินที่ /admin/config)"""
    cfg = get_config(db)
    term = term_for(db, local_today())
    return {"check_in_open": cfg.check_in_open.strftime("%H:%M"), "on_time_until": cfg.on_time_until.strftime("%H:%M"),
            "late_per_absence": cfg.late_per_absence, "today": local_today().isoformat(),
            "is_school_day": is_school_day(db, local_today()), "term": term.name if term else None}
