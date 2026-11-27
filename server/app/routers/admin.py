"""API ผู้ดูแลระบบ (ADMIN เท่านั้น)"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import (
    AuditLog,
    Decision,
    RecognitionEvent,
    CalendarException,
    Classroom,
    Device,
    Role,
    Student,
    Term,
    User,
)
from ..schemas import (
    CalendarExceptionIn,
    CalendarExceptionOut,
    ClassroomIn,
    ClassroomOut,
    ClosureOut,
    ConfigIO,
    DeviceCreatedOut,
    DeviceIn,
    DeviceOut,
    ImportResult,
    StudentImportIn,
    StudentIn,
    StudentOut,
    StudentPatch,
    TermIn,
    TermOut,
    PasswordIn,
    PasswordOut,
    UserIn,
    UserOut,
    UserPatch,
    grade_from_name,
)
from ..security import (
    create_access_token,
    hash_device_token,
    hash_password,
    new_device_token,
    password_problem,
    require_roles,
    revoke_sessions,
    session_generation,
)
from ..services.attendance import close_day, finalize_days
from ..services.common import audit, get_config, local_today, student_sort_key, to_local
from .promotion import record_move

router = APIRouter(prefix="/admin", tags=["admin"])
Admin = Depends(require_roles(Role.ADMIN))


def _commit_or_409(db: Session, msg: str) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, msg) from None


# ---------------------------------------------------------------- classrooms
@router.get("/classrooms", response_model=list[ClassroomOut])
def list_classrooms(db: Session = Depends(get_db), _: User = Admin):
    return db.scalars(select(Classroom).order_by(Classroom.grade, Classroom.name)).all()


@router.post("/classrooms", response_model=ClassroomOut, status_code=201)
def create_classroom(body: ClassroomIn, db: Session = Depends(get_db), user: User = Admin):
    c = Classroom(**body.model_dump())
    db.add(c)
    _commit_or_409(db, "มีห้องนี้แล้ว")
    audit(db, "CREATE", "classroom", c.id, user_id=user.id, name=c.name)
    db.commit()
    return c


@router.get("/server-address")
def server_address(request: Request, _: User = Admin) -> dict:
    """ที่อยู่ที่ครูใช้เข้าเว็บจากเครื่องอื่น (ชื่อเครื่องก่อน แล้วตามด้วย IP)"""
    import socket

    from ..tls import lan_addresses
    port = request.url.port or (443 if request.url.scheme == "https" else 80)
    suffix = "" if port in (80, 443) else f":{port}"
    hosts = [socket.gethostname()] + lan_addresses()
    return {"urls": [f"{request.url.scheme}://{h}{suffix}" for h in hosts], "https": request.url.scheme == "https"}


# ---------------------------------------------------------------- students
@router.get("/students", response_model=list[StudentOut])
def list_students(classroom_id: int | None = None, grade: int | None = None, include_inactive: bool = False,
                  db: Session = Depends(get_db), _: User = Admin):
    q = select(Student).order_by(Student.student_code)
    if classroom_id is not None:
        q = q.where(Student.classroom_id == classroom_id)
    if grade is not None:
        q = q.join(Classroom, Classroom.id == Student.classroom_id).where(Classroom.grade == grade)
    if not include_inactive:
        q = q.where(Student.active.is_(True))
    rooms = {c.id: c for c in db.scalars(select(Classroom))}
    return sorted(db.scalars(q), key=lambda s: student_sort_key(s, rooms))


@router.post("/students", response_model=StudentOut, status_code=201)
def create_student(body: StudentIn, db: Session = Depends(get_db), user: User = Admin):
    data = body.model_dump()
    data["enrolled_on"] = data["enrolled_on"] or local_today()
    s = Student(**data)
    db.add(s)
    _commit_or_409(db, "รหัสนักเรียนซ้ำ")
    audit(db, "CREATE", "student", s.id, user_id=user.id, code=s.student_code)
    db.commit()
    return s


@router.patch("/students/{student_id}", response_model=StudentOut)
def update_student(student_id: int, body: StudentPatch, db: Session = Depends(get_db), user: User = Admin):
    s = db.get(Student, student_id)
    if s is None:
        raise HTTPException(404, "ไม่พบนักเรียน")
    changes = body.model_dump(exclude_unset=True)
    room_id = changes.get("classroom_id", s.classroom_id)
    roll = changes.get("roll_no", s.roll_no)
    if roll is not None and room_id is not None and ("roll_no" in changes or "classroom_id" in changes):
        dup = db.scalar(select(Student).where(Student.classroom_id == room_id, Student.roll_no == roll,
                                              Student.active.is_(True), Student.id != s.id))
        if dup is not None:
            raise HTTPException(409, f"เลขที่ {roll} มีแล้วในห้องนี้ (รหัส {dup.student_code})")
    if changes.get("classroom_id", s.classroom_id) != s.classroom_id:
        record_move(db, s, to_room=room_id, to_roll=roll, kind="TRANSFER", user=user)
    for k, v in changes.items():
        setattr(s, k, v)
    audit(db, "UPDATE", "student", s.id, user_id=user.id, changes=changes)
    db.commit()
    return s


HEADER_ALIASES = {
    "student_code": ("student_code", "รหัสนักเรียน", "รหัส", "เลขประจำตัว", "เลขประจำตัวนักเรียน"),
    "first_name": ("first_name", "ชื่อ"),
    "last_name": ("last_name", "นามสกุล", "สกุล"),
    "nickname": ("nickname", "ชื่อเล่น"),
    "classroom": ("classroom", "ห้อง", "ชั้น", "ชั้น/ห้อง"),
    "roll_no": ("roll_no", "เลขที่"),
}


def _canon_rows(text: str) -> tuple[list[str], list[dict]]:
    """อ่าน CSV แล้วเปลี่ยนหัวคอลัมน์ภาษาไทยเป็นชื่อมาตรฐาน (ตัดช่องว่างและ BOM ที่ Excel ใส่มา)"""
    text = text.lstrip("\ufeff")
    first = text.split("\n", 1)[0]
    # คัดลอกจาก Excel มาวางตรง ๆ จะคั่นด้วย tab ไม่ใช่จุลภาค
    reader = csv.reader(io.StringIO(text), delimiter="\t" if "\t" in first and "," not in first else ",")
    try:
        head = next(reader)
    except StopIteration:
        return [], []
    lookup = {alias.lower(): k for k, aliases in HEADER_ALIASES.items() for alias in aliases}
    keys = [lookup.get(h.strip().lstrip("\ufeff").lower(), h.strip()) for h in head]
    rows = [dict(zip(keys, r)) for r in reader if any(c.strip() for c in r)]
    return keys, rows


def _parse_roll(row: dict, line: int, errors: list[str]) -> int | None:
    raw = (row.get("roll_no") or "").strip()
    if not raw:
        return None
    if raw.isdigit() and 1 <= int(raw) <= 99:
        return int(raw)
    errors.append(f"แถว {line}: เลขที่ '{raw}' ไม่ถูกต้อง (ต้องเป็น 1-99)")
    return None


@router.post("/students/import", response_model=ImportResult)
def import_students(body: StudentImportIn, db: Session = Depends(get_db), user: User = Admin):
    """นำเข้ารายชื่อจาก CSV (export จาก Excel ได้) - รหัสซ้ำ = อัปเดตข้อมูล"""
    fields, all_rows = _canon_rows(body.csv)
    required = {"student_code", "first_name", "last_name"}
    if not required <= set(fields):
        raise HTTPException(422, "ไม่พบหัวคอลัมน์ รหัสนักเรียน, ชื่อ, นามสกุล ในแถวแรกของไฟล์ "
                                 "(ใช้แม่แบบจากหน้านำเข้า หรือหัวคอลัมน์ student_code,first_name,last_name)")
    if not all_rows:
        raise HTTPException(422, "ไฟล์ไม่มีรายชื่อนักเรียน มีแต่หัวคอลัมน์")
    rooms = {c.name: c for c in db.scalars(select(Classroom))}
    created = updated = rooms_created = 0
    errors: list[str] = []
    enrolled = body.enrolled_on or local_today()
    new_rooms: list[str] = []
    codes_in_file = {(r.get("student_code") or "").strip() for r in all_rows}
    seen_roll: dict[tuple[str, int], str] = {}  # (ห้อง, เลขที่) -> รหัส ในไฟล์นี้
    for i, row in enumerate(all_rows, start=2):
        code = (row.get("student_code") or "").strip()
        first, last = (row.get("first_name") or "").strip(), (row.get("last_name") or "").strip()
        if not code or not first or not last:
            errors.append(f"แถว {i}: ข้อมูลไม่ครบ")
            continue
        room_name = (row.get("classroom") or "").strip()
        room = None
        if room_name:
            room = rooms.get(room_name)
            if room is None:
                room = Classroom(name=room_name, grade=grade_from_name(room_name))
                db.add(room)
                db.flush()
                rooms[room_name] = room
                rooms_created += 1
                new_rooms.append(room_name)
        nick = (row.get("nickname") or "").strip() or None
        roll = _parse_roll(row, i, errors)
        if roll is not None and room is not None:
            other = seen_roll.get((room.name, roll))
            if other is None:
                holder = db.scalar(select(Student).where(
                    Student.classroom_id == room.id, Student.roll_no == roll, Student.active.is_(True)))
                if holder is not None and holder.student_code != code and holder.student_code not in codes_in_file:
                    other = holder.student_code
            if other is not None and other != code:
                errors.append(f"แถว {i}: เลขที่ {roll} ห้อง {room.name} ซ้ำกับรหัส {other} (ไม่ได้บันทึกเลขที่)")
                roll = None
            else:
                seen_roll[(room.name, roll)] = code
        s = db.scalar(select(Student).where(Student.student_code == code))
        if s is None:
            db.add(Student(student_code=code, first_name=first, last_name=last, nickname=nick,
                           classroom_id=room.id if room else None, roll_no=roll, enrolled_on=enrolled))
            created += 1
        else:
            s.first_name, s.last_name, s.nickname = first, last, nick
            s.classroom_id = room.id if room else s.classroom_id
            if roll is not None:
                s.roll_no = roll
            updated += 1
    counts: dict[str, int] = {}
    for r in all_rows:
        c = (r.get("student_code") or "").strip()
        if c:
            counts[c] = counts.get(c, 0) + 1
    dup = sorted(c for c, n in counts.items() if n > 1)
    if dup:
        errors.insert(0, f"รหัสซ้ำในไฟล์: {', '.join(dup[:10])} (แถวหลังทับแถวก่อน)")
    if body.dry_run:
        db.rollback()
    else:
        audit(db, "IMPORT", "student", None, user_id=user.id, created=created, updated=updated)
        db.commit()
    return ImportResult(created=created, updated=updated, classrooms_created=rooms_created, errors=errors,
                        dry_run=body.dry_run, new_classrooms=new_rooms)


# ---------------------------------------------------------------- users
@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Admin):
    return db.scalars(select(User).order_by(User.role, User.username)).all()


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserIn, db: Session = Depends(get_db), user: User = Admin):
    if problem := password_problem(body.password, body.username, body.display_name):
        raise HTTPException(422, problem)
    u = User(username=body.username, password_hash=hash_password(body.password), role=body.role,
             display_name=body.display_name, student_id=body.student_id, classroom_id=body.classroom_id)
    db.add(u)
    _commit_or_409(db, "ชื่อผู้ใช้ซ้ำ หรือนักเรียนคนนี้มีบัญชีแล้ว")
    audit(db, "CREATE", "user", u.id, user_id=user.id, role=u.role.value)
    db.commit()
    return u


def _user_or_404(db: Session, user_id: int) -> User:
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "ไม่พบผู้ใช้")
    return u


def _set_active(db: Session, u: User, active: bool, actor: User) -> None:
    if active == u.active:
        return
    if not active:
        if u.id == actor.id:
            raise HTTPException(400, "ปิดบัญชีตัวเองไม่ได้")
        if u.role == Role.ADMIN and db.scalar(select(func.count()).select_from(User).where(
                User.role == Role.ADMIN, User.active.is_(True))) <= 1:
            raise HTTPException(400, "ต้องเหลือผู้ดูแลระบบอย่างน้อย 1 คน")
    u.active = active
    if not active:
        revoke_sessions(db, u.id)  # เปิดบัญชีกลับมาแล้ว token เก่าก็ยังใช้ไม่ได้
    audit(db, "ACTIVATE" if active else "DEACTIVATE", "user", u.id, user_id=actor.id)


@router.post("/users/{user_id}/deactivate", response_model=UserOut)
def deactivate_user(user_id: int, db: Session = Depends(get_db), user: User = Admin):
    u = _user_or_404(db, user_id)
    _set_active(db, u, False, user)
    db.commit()
    return u


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserPatch, db: Session = Depends(get_db), user: User = Admin):
    """แก้ชื่อที่แสดง เปลี่ยนห้องที่ครูดูแล หรือเปิด/ปิดบัญชี"""
    u = _user_or_404(db, user_id)
    changes: dict = {}
    if body.display_name is not None and body.display_name.strip() != u.display_name:
        u.display_name = changes["display_name"] = body.display_name.strip()
    if u.role == Role.TEACHER and (body.clear_classroom or body.classroom_id is not None):
        new_room = None if body.clear_classroom else body.classroom_id
        if new_room is not None and db.get(Classroom, new_room) is None:
            raise HTTPException(404, "ไม่พบห้อง")
        if new_room != u.classroom_id:
            changes["classroom_id"] = [u.classroom_id, new_room]
            u.classroom_id = new_room
    if changes:
        audit(db, "UPDATE", "user", u.id, user_id=user.id, **changes)
    if body.active is not None:
        _set_active(db, u, body.active, user)
    db.commit()
    return u


@router.post("/users/{user_id}/password", response_model=PasswordOut)
def reset_password(user_id: int, body: PasswordIn, db: Session = Depends(get_db), user: User = Admin):
    """ตั้งรหัสผ่านใหม่ให้ผู้ใช้ (ครูลืมรหัสผ่าน หรือเปลี่ยนรหัสของตัวเอง)

    ทุกเครื่องที่เข้าระบบด้วยบัญชีนี้ค้างไว้จะหลุดทันที ถ้าเปลี่ยนรหัสของตัวเองจะได้ token ใหม่กลับไปใช้ต่อ
    """
    u = _user_or_404(db, user_id)
    if problem := password_problem(body.password, u.username, u.display_name):
        raise HTTPException(422, problem)
    u.password_hash = hash_password(body.password)
    revoke_sessions(db, u.id)
    audit(db, "RESET_PASSWORD", "user", u.id, user_id=user.id)
    db.commit()
    if u.id != user.id:
        return PasswordOut()
    return PasswordOut(access_token=create_access_token(u, session_generation(db, u.id)))


# ---------------------------------------------------------------- terms & calendar
@router.get("/terms", response_model=list[TermOut])
def list_terms(db: Session = Depends(get_db), _: User = Admin):
    return db.scalars(select(Term).order_by(Term.start_date)).all()


@router.post("/terms", response_model=TermOut, status_code=201)
def create_term(body: TermIn, db: Session = Depends(get_db), user: User = Admin):
    overlap = db.scalar(select(Term).where(Term.start_date <= body.end_date, Term.end_date >= body.start_date))
    if overlap:
        raise HTTPException(409, f"ช่วงวันซ้อนกับภาคเรียน {overlap.name}")
    t = Term(**body.model_dump())
    db.add(t)
    _commit_or_409(db, "ชื่อภาคเรียนซ้ำ")
    audit(db, "CREATE", "term", t.id, user_id=user.id, name=t.name)
    db.commit()
    return t


@router.get("/calendar", response_model=list[CalendarExceptionOut])
def list_calendar(db: Session = Depends(get_db), _: User = Admin):
    return db.scalars(select(CalendarException).order_by(CalendarException.day)).all()


@router.put("/calendar/{day}", response_model=CalendarExceptionOut)
def set_calendar(day: date, body: CalendarExceptionIn, db: Session = Depends(get_db), user: User = Admin):
    e = db.get(CalendarException, day) or CalendarException(day=day)
    e.is_school_day, e.note = body.is_school_day, body.note
    db.add(e)
    audit(db, "SET", "calendar", day, user_id=user.id, is_school_day=body.is_school_day, note=body.note)
    db.commit()
    return e


@router.delete("/calendar/{day}", status_code=204)
def delete_calendar(day: date, db: Session = Depends(get_db), user: User = Admin):
    e = db.get(CalendarException, day)
    if e:
        db.delete(e)
        audit(db, "DELETE", "calendar", day, user_id=user.id)
        db.commit()


# ---------------------------------------------------------------- config
@router.get("/config", response_model=ConfigIO)
def get_cfg(db: Session = Depends(get_db), _: User = Admin):
    cfg = get_config(db)
    db.commit()
    return cfg


@router.put("/config", response_model=ConfigIO)
def put_cfg(body: ConfigIO, db: Session = Depends(get_db), user: User = Admin):
    if body.on_time_until < body.check_in_open:
        raise HTTPException(422, "on_time_until ต้องไม่ก่อน check_in_open")
    cfg = get_config(db)
    before = ConfigIO.model_validate(cfg).model_dump(mode="json")
    for k, v in body.model_dump().items():
        setattr(cfg, k, v)
    audit(db, "UPDATE", "attendance_config", 1, user_id=user.id, before=before,
          after=body.model_dump(mode="json"))
    db.commit()
    return cfg


# ---------------------------------------------------------------- devices
@router.get("/devices", response_model=list[DeviceOut])
def list_devices(db: Session = Depends(get_db), _: User = Admin):
    return db.scalars(select(Device).order_by(Device.name)).all()


@router.post("/devices", response_model=DeviceCreatedOut, status_code=201)
def create_device(body: DeviceIn, db: Session = Depends(get_db), user: User = Admin):
    token = new_device_token()
    d = Device(name=body.name, token_hash=hash_device_token(token))
    db.add(d)
    _commit_or_409(db, "ชื่อเครื่องซ้ำ")
    audit(db, "CREATE", "device", d.id, user_id=user.id, name=d.name)
    db.commit()
    return DeviceCreatedOut(id=d.id, name=d.name, active=d.active, last_seen_at=d.last_seen_at, token=token)


@router.post("/devices/{device_id}/deactivate", response_model=DeviceOut)
def deactivate_device(device_id: int, db: Session = Depends(get_db), user: User = Admin):
    d = db.get(Device, device_id)
    if d is None:
        raise HTTPException(404, "ไม่พบเครื่อง")
    d.active = False
    audit(db, "DEACTIVATE", "device", d.id, user_id=user.id)
    db.commit()
    return d


# ---------------------------------------------------------------- day closing
@router.post("/finalize", response_model=list[ClosureOut])
def run_finalize(db: Session = Depends(get_db), _: User = Admin):
    """ปิดยอดวันเรียนที่ผ่านมาแล้วทั้งหมด (ระบบทำเองตอนเปิด แต่สั่งเองได้)"""
    return finalize_days(db, local_today())


@router.post("/close-day/{day}", response_model=ClosureOut)
def force_close_day(day: date, db: Session = Depends(get_db), user: User = Admin):
    """ปิดยอดวันที่ถูกข้าม (ไม่มีการเช็กชื่อเลย) - ยืนยันว่าวันนั้นนักเรียนที่ไม่มีบันทึก = ขาดจริง"""
    if day >= local_today():
        raise HTTPException(400, "ปิดยอดได้เฉพาะวันที่ผ่านมาแล้ว")
    c = close_day(db, day, force=True, user=user)
    db.commit()
    return c


# ---------------------------------------------------------------- audit
@router.get("/audit-logs")
def list_audit(limit: int = 100, db: Session = Depends(get_db), _: User = Admin):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 1000)))
    return [{"id": r.id, "at": r.at, "user_id": r.actor_user_id, "device_id": r.actor_device_id,
             "action": r.action, "entity": r.entity, "entity_id": r.entity_id, "detail": r.detail}
            for r in rows]


# ---------------------------------------------------------------- เหตุการณ์สแกนที่น่าสงสัย
@router.get("/recognition-events")
def list_recognition_events(day: date | None = None, decision: Decision = Decision.SPOOF_SUSPECT,
                            db: Session = Depends(get_db), _: User = Admin):
    """การสแกนที่ไม่ได้บันทึกของวันหนึ่ง (ค่าเริ่มต้น: สงสัยว่าใช้รูปถ่าย/จอ) ไว้ให้เจ้าหน้าที่ตามต่อ

    student = คนที่ระบบจำได้ว่าหน้าตรงกับใคร (คือคนที่อาจถูกเช็กชื่อแทน ไม่ใช่คนที่ถือรูป)
    """
    d = day or local_today()
    start = datetime.combine(d, time(0), tzinfo=settings.tz)
    rows = db.scalars(select(RecognitionEvent).where(
        RecognitionEvent.decision == decision, RecognitionEvent.occurred_at >= start,
        RecognitionEvent.occurred_at < start + timedelta(days=1)).order_by(RecognitionEvent.occurred_at.desc())).all()
    rooms = {c.id: c.name for c in db.scalars(select(Classroom))}
    devices = {x.id: x.name for x in db.scalars(select(Device))}
    out = []
    for e in rows:
        s = db.get(Student, e.student_id) if e.student_id else None
        out.append({"id": e.id, "occurred_at": to_local(e.occurred_at).isoformat(), "device": devices.get(e.device_id),
                    "student_id": s.id if s else None, "student_code": s.student_code if s else None,
                    "name": f"{s.first_name} {s.last_name}" if s else None,
                    "classroom": rooms.get(s.classroom_id) if s else None,
                    "liveness_score": e.liveness_score, "top1_score": e.top1_score})
    return out
