"""กฎการเช็กชื่อ - หัวใจของระบบ

- 06:00 ถึง 08:20 (รวมทั้งนาที 08:20) = PRESENT, หลังจากนั้น = LATE  (ตั้งค่าได้ใน attendance_config)
- ไม่มีบันทึกเมื่อปิดยอดวัน = ABSENT (หรือ LEAVE ถ้ามีใบลาอนุมัติ)
- ปิดยอดวันทำตอนเปิดระบบครั้งถัดไป (ทีมเลือก "ปิดรับสายเมื่อปิดคอม/sleep")
- สาย N ครั้งต่อภาคเรียน = ขาด 1 (N = late_per_absence, ค่าเริ่มต้น 3) คำนวณ ไม่แก้ข้อมูลเดิม
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..models import (
    AttendanceRecord,
    AttendanceStatus,
    CheckInMethod,
    DayClosure,
    Decision,
    Device,
    LeaveRequest,
    LeaveStatus,
    RecognitionEvent,
    Student,
    Term,
    User,
    utcnow,
)
from . import qr
from .common import audit, get_config, is_school_day, school_days, term_for, to_local

RECORDED = "RECORDED"
ALREADY = "ALREADY_CHECKED_IN"
NOT_RECORDED = "NOT_RECORDED"

SCANNER_METHODS = (CheckInMethod.FACE, CheckInMethod.QR)


@dataclass
class CheckInInput:
    idempotency_key: str
    method: CheckInMethod
    occurred_at: datetime
    decision: Decision
    student_id: int | None
    top1_score: float | None = None
    top2_score: float | None = None
    frames_used: int | None = None
    liveness_score: float | None = None
    qr_token: str | None = None


@dataclass
class CheckInResult:
    result: str            # RECORDED / ALREADY_CHECKED_IN / NOT_RECORDED
    code: str              # สถานะ (PRESENT/LATE/...) หรือเหตุผลที่ไม่บันทึก
    replay: bool
    record: AttendanceRecord | None
    student: Student | None
    term_late_count: int | None = None
    late_absences: int | None = None


def classify(db: Session, local_dt: datetime) -> AttendanceStatus | None:
    """คืน None ถ้ายังไม่ถึงเวลาเปิด"""
    cfg = get_config(db)
    if local_dt.time() < cfg.check_in_open:
        return None
    minute = local_dt.time().replace(second=0, microsecond=0)
    return AttendanceStatus.PRESENT if minute <= cfg.on_time_until else AttendanceStatus.LATE


# --------------------------------------------------------------------------- check-in

def check_in(db: Session, device: Device, req: CheckInInput) -> CheckInResult:
    # ถ้ามี 2 คำขอชนกัน (เช่น 2 เครื่องพร้อมกัน) unique constraint จะทำให้รายการหนึ่ง IntegrityError
    # -> rollback แล้วลองใหม่ รอบใหม่จะเห็นรายการที่บันทึกแล้ว
    for _ in range(3):
        try:
            res = _check_in_once(db, device, req)
            db.commit()
            return res
        except IntegrityError:
            db.rollback()
    raise RuntimeError("check-in conflict ไม่หายหลังลองซ้ำ")


def _check_in_once(db: Session, device: Device, req: CheckInInput) -> CheckInResult:
    prior = db.scalar(select(RecognitionEvent).where(RecognitionEvent.idempotency_key == req.idempotency_key))
    if prior is not None:
        return _replay(db, prior)

    qr_error = None
    if req.method == CheckInMethod.QR:
        # QR ต้องมาจากบัตรที่เซิร์ฟเวอร์ออกให้เท่านั้น ไม่เชื่อ student_id ที่เครื่องส่งมาเอง
        student, qr_error = qr.resolve(db, req.qr_token or "")
    else:
        student = db.get(Student, req.student_id) if req.student_id is not None else None
    ev = RecognitionEvent(
        device_id=device.id, idempotency_key=req.idempotency_key, occurred_at=req.occurred_at,
        method=req.method, decision=req.decision, student_id=student.id if student else None,
        top1_score=req.top1_score, top2_score=req.top2_score, frames_used=req.frames_used,
        liveness_score=req.liveness_score,
    )
    db.add(ev)

    def finish(result: str, code: str, record: AttendanceRecord | None = None) -> CheckInResult:
        db.flush()
        ev.result_code = f"{result}:{code}"
        ev.attendance_record_id = record.id if record else None
        res = CheckInResult(result, code, False, record, student)
        if record is not None and student is not None:
            _fill_term_counts(db, res, student.id, record.school_date)
        return res

    now = utcnow()
    if (req.occurred_at > now + timedelta(seconds=settings.max_clock_skew_s)
            or req.occurred_at < now - timedelta(days=settings.max_event_age_days)):
        return finish(NOT_RECORDED, "BAD_TIME")
    if qr_error:
        return finish(NOT_RECORDED, qr_error)
    if req.decision != Decision.ACCEPT:
        return finish(NOT_RECORDED, req.decision.value)
    if student is None or not student.active:
        return finish(NOT_RECORDED, "UNKNOWN_STUDENT")

    local = to_local(req.occurred_at)
    day = local.date()
    if not is_school_day(db, day):
        return finish(NOT_RECORDED, "NOT_SCHOOL_DAY")
    status = classify(db, local)
    if status is None:
        return finish(NOT_RECORDED, "TOO_EARLY")

    existing = db.scalar(select(AttendanceRecord).where(
        AttendanceRecord.student_id == student.id, AttendanceRecord.school_date == day))

    if existing is not None:
        upgrade = (
            # ปิดยอดไปแล้ว (ABSENT อัตโนมัติ) แต่ event จากคิวออฟไลน์มาถึงทีหลัง -> มาเรียนจริง
            (existing.method == CheckInMethod.SYSTEM and existing.status == AttendanceStatus.ABSENT)
            # event มาไม่เรียงลำดับ: เครื่องหนึ่งบันทึก 08:25 แต่อีกเครื่องเห็นตั้งแต่ 08:10
            or (existing.method in SCANNER_METHODS and existing.check_in_at is not None
                and req.occurred_at < existing.check_in_at)
        )
        if not upgrade:
            return finish(ALREADY, existing.status.value, existing)
        before = {"status": existing.status.value, "method": existing.method.value,
                  "check_in_at": existing.check_in_at}
        existing.status, existing.method = status, req.method
        existing.check_in_at, existing.device_id, existing.confidence = req.occurred_at, device.id, req.top1_score
        audit(db, "ATTENDANCE_CORRECTED_BY_SCAN", "attendance_record", existing.id,
              device_id=device.id, before=before, after_status=status.value)
        return finish(RECORDED, status.value, existing)

    rec = AttendanceRecord(
        student_id=student.id, school_date=day, status=status, method=req.method,
        check_in_at=req.occurred_at, device_id=device.id, confidence=req.top1_score,
    )
    db.add(rec)
    db.flush()  # IntegrityError ถ้าชนกัน -> check_in() ลองใหม่
    return finish(RECORDED, status.value, rec)


def _replay(db: Session, ev: RecognitionEvent) -> CheckInResult:
    result, _, code = ev.result_code.partition(":")
    record = db.get(AttendanceRecord, ev.attendance_record_id) if ev.attendance_record_id else None
    student = db.get(Student, ev.student_id) if ev.student_id else None
    res = CheckInResult(result, code, True, record, student)
    if record is not None and student is not None:
        _fill_term_counts(db, res, student.id, record.school_date)
    return res


def _fill_term_counts(db: Session, res: CheckInResult, student_id: int, day: date) -> None:
    term = term_for(db, day)
    if term is None:
        return
    late = db.scalar(select(func.count()).select_from(AttendanceRecord).where(
        AttendanceRecord.student_id == student_id, AttendanceRecord.status == AttendanceStatus.LATE,
        AttendanceRecord.school_date.between(term.start_date, term.end_date))) or 0
    res.term_late_count = late
    res.late_absences = late // get_config(db).late_per_absence


# --------------------------------------------------------------------------- ปิดยอดวัน

def finalize_days(db: Session, before: date) -> list[DayClosure]:
    """ปิดยอดทุกวันเรียนที่ยังไม่ปิด ก่อนวันที่ `before` (ปกติ = วันนี้) เรียกตอนเปิดระบบ"""
    first = db.scalar(select(func.min(Term.start_date)))
    if first is None:
        return []
    last = before - timedelta(days=1)
    if last < first:
        return []
    closed = set(db.scalars(select(DayClosure.school_date).where(
        DayClosure.school_date.between(first, last))))
    out = []
    for d in school_days(db, first, last):
        if d not in closed:
            out.append(close_day(db, d))
            db.commit()
    return out


def close_day(db: Session, day: date, *, force: bool = False, user: User | None = None) -> DayClosure:
    closure = db.get(DayClosure, day)
    if closure is not None and not closure.skipped:
        return closure  # ปิดแล้ว

    activity = db.scalar(select(func.count()).select_from(AttendanceRecord).where(
        AttendanceRecord.school_date == day, AttendanceRecord.method != CheckInMethod.SYSTEM)) or 0

    if closure is None:
        closure = DayClosure(school_date=day)
        db.add(closure)

    # ไม่มีใครเช็กชื่อเลยทั้งวัน = ระบบน่าจะไม่ได้เปิด อย่าบันทึกว่าทุกคนขาด รอแอดมินยืนยัน
    if activity == 0 and not force:
        closure.skipped = True
        audit(db, "DAY_SKIPPED_NO_ACTIVITY", "day_closure", day, user_id=user.id if user else None)
        db.flush()
        return closure

    students = db.scalars(select(Student).where(
        Student.active.is_(True),
        (Student.enrolled_on.is_(None)) | (Student.enrolled_on <= day))).all()
    have = set(db.scalars(select(AttendanceRecord.student_id).where(AttendanceRecord.school_date == day)))
    on_leave = set(db.scalars(select(LeaveRequest.student_id).where(
        LeaveRequest.status == LeaveStatus.APPROVED,
        LeaveRequest.start_date <= day, LeaveRequest.end_date >= day)))

    absent = leave = 0
    for s in students:
        if s.id in have:
            continue
        st = AttendanceStatus.LEAVE if s.id in on_leave else AttendanceStatus.ABSENT
        db.add(AttendanceRecord(student_id=s.id, school_date=day, status=st, method=CheckInMethod.SYSTEM))
        if st == AttendanceStatus.LEAVE:
            leave += 1
        else:
            absent += 1

    closure.skipped = False
    closure.closed_at = utcnow()
    closure.absent_created, closure.leave_created = absent, leave
    audit(db, "DAY_CLOSED", "day_closure", day, user_id=user.id if user else None,
          absent=absent, leave=leave, forced=force)
    db.flush()
    return closure


# --------------------------------------------------------------------------- ลา / บันทึกเอง

def apply_approved_leave(db: Session, leave: LeaveRequest, user: User) -> int:
    """ใบลาอนุมัติย้อนหลัง: เปลี่ยน ABSENT อัตโนมัติในช่วงนั้นเป็น LEAVE"""
    recs = db.scalars(select(AttendanceRecord).where(
        AttendanceRecord.student_id == leave.student_id,
        AttendanceRecord.school_date.between(leave.start_date, leave.end_date),
        AttendanceRecord.status == AttendanceStatus.ABSENT,
        AttendanceRecord.method == CheckInMethod.SYSTEM)).all()
    for r in recs:
        r.status = AttendanceStatus.LEAVE
        audit(db, "ABSENT_TO_LEAVE", "attendance_record", r.id, user_id=user.id, leave_id=leave.id)
    return len(recs)


def set_manual(db: Session, user: User, student: Student, day: date,
               status: AttendanceStatus, note: str | None) -> AttendanceRecord:
    rec = db.scalar(select(AttendanceRecord).where(
        AttendanceRecord.student_id == student.id, AttendanceRecord.school_date == day))
    before = None
    if rec is None:
        rec = AttendanceRecord(student_id=student.id, school_date=day, status=status,
                               method=CheckInMethod.MANUAL, note=note)
        db.add(rec)
    else:
        before = {"status": rec.status.value, "method": rec.method.value, "note": rec.note}
        rec.status, rec.method, rec.note = status, CheckInMethod.MANUAL, note
    db.flush()
    audit(db, "ATTENDANCE_SET_MANUAL", "attendance_record", rec.id, user_id=user.id,
          before=before, after={"status": status.value, "note": note})
    db.commit()
    return rec


# --------------------------------------------------------------------------- สรุปภาคเรียน

def term_summary(db: Session, term: Term, student_ids: list[int]) -> dict[int, dict[str, int]]:
    cfg = get_config(db)
    out = {sid: {s.value: 0 for s in AttendanceStatus} for sid in student_ids}
    if not student_ids:
        return out
    rows = db.execute(
        select(AttendanceRecord.student_id, AttendanceRecord.status, func.count())
        .where(AttendanceRecord.student_id.in_(student_ids),
               AttendanceRecord.school_date.between(term.start_date, term.end_date))
        .group_by(AttendanceRecord.student_id, AttendanceRecord.status))
    for sid, st, n in rows:
        out[sid][st.value] = n
    for c in out.values():
        c["LATE_AS_ABSENT"] = c["LATE"] // cfg.late_per_absence
        c["TOTAL_ABSENT"] = c["ABSENT"] + c["LATE_AS_ABSENT"]
    return out
