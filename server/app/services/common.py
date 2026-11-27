from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import AttendanceConfig, AuditLog, CalendarException, Term, utcnow


def local_now() -> datetime:
    return utcnow().astimezone(settings.tz)


def local_today() -> date:
    return local_now().date()


def to_local(dt: datetime) -> datetime:
    return dt.astimezone(settings.tz)


def get_config(db: Session) -> AttendanceConfig:
    cfg = db.get(AttendanceConfig, 1)
    if cfg is None:
        cfg = AttendanceConfig(id=1)
        db.add(cfg)
        db.flush()
    return cfg


def term_for(db: Session, d: date) -> Term | None:
    return db.scalar(select(Term).where(Term.start_date <= d, Term.end_date >= d))


def is_school_day(db: Session, d: date) -> bool:
    """จันทร์-ศุกร์ในภาคเรียน = วันเรียน เว้นแต่มีข้อยกเว้นใน calendar_exceptions"""
    exc = db.get(CalendarException, d)
    if exc is not None:
        return exc.is_school_day
    return d.weekday() < 5 and term_for(db, d) is not None


def school_days(db: Session, start: date, end: date) -> list[date]:
    """วันเรียนทั้งหมดในช่วง [start, end]"""
    terms = db.scalars(select(Term).where(Term.start_date <= end, Term.end_date >= start)).all()
    excs = {e.day: e.is_school_day for e in db.scalars(
        select(CalendarException).where(CalendarException.day >= start, CalendarException.day <= end))}
    out = []
    d = start
    while d <= end:
        if d in excs:
            ok = excs[d]
        else:
            ok = d.weekday() < 5 and any(t.start_date <= d <= t.end_date for t in terms)
        if ok:
            out.append(d)
        d += timedelta(days=1)
    return out


def room_sort_key(name: str | None) -> tuple:
    """'ม.4/2' < 'ม.4/10' (เรียงตามตัวเลข ไม่ใช่ตัวอักษร)"""
    import re

    if not name:
        return (999,)
    return tuple(int(n) for n in re.findall(r"\d+", name)) or (998, name)


def student_sort_key(s, rooms: dict) -> tuple:
    """เรียง: ชั้น -> ห้อง -> เลขที่ -> รหัส"""
    room = rooms.get(s.classroom_id)
    return (room.grade if room and room.grade else 99, room_sort_key(room.name if room else None),
            s.roll_no if s.roll_no is not None else 999, s.student_code)


def audit(db: Session, action: str, entity: str, entity_id: object = None, *,
          user_id: int | None = None, device_id: int | None = None, **detail: object) -> None:
    db.add(AuditLog(
        actor_user_id=user_id, actor_device_id=device_id, action=action, entity=entity,
        entity_id=None if entity_id is None else str(entity_id),
        detail=json.dumps(detail, ensure_ascii=False, default=str) if detail else None,
    ))
