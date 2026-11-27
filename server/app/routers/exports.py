"""ดาวน์โหลดไฟล์ CSV และประวัติการดาวน์โหลด

ไฟล์สร้างที่เซิร์ฟเวอร์ และบันทึกประวัติก่อนส่งไฟล์เสมอ: ถ้าบันทึกไม่สำเร็จจะไม่ได้ไฟล์
"""
from __future__ import annotations

import csv
import io
import ipaddress
import socket
from datetime import date, datetime, time, timedelta
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import db as dbm
from ..config import settings
from ..db import get_db
from ..models import Classroom, DownloadLog, Role, User
from ..security import require_roles
from ..services.common import local_today, to_local
from .attendance import GradeQ, Staff, _resolve_term, _students, _summary_rows, daily
from .deps import scope_classroom

router = APIRouter(tags=["exports"])
Admin = Depends(require_roles(Role.ADMIN))

STATUS = {"PRESENT": "มาเรียน", "LATE": "สาย", "ABSENT": "ขาด", "LEAVE": "ลา", "NOT_YET": "ยังไม่มา",
          "NO_RECORD": "ไม่มีข้อมูล"}
METHOD = {"FACE": "สแกนหน้า", "QR": "QR", "MANUAL": "ครูบันทึก", "SYSTEM": "ระบบ"}


def _cell(v: object) -> str:
    s = "" if v is None else str(v)
    # กัน Excel ตีความข้อความเป็นสูตร (เช่น ชื่อที่ขึ้นต้นด้วย =)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def _csv(head: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    w.writerow(head)
    w.writerows([[_cell(c) for c in r] for r in rows])
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM ให้ Excel อ่านภาษาไทยถูก


def resolve_hostname(ip: str) -> str | None:
    """ชื่อเครื่องจาก IP (ถามจาก DNS/Windows ในวง LAN) หาไม่ได้ = None"""
    try:
        if ipaddress.ip_address(ip).is_loopback:
            return f"{socket.gethostname()} (เครื่องเซิร์ฟเวอร์)"
        return socket.gethostbyaddr(ip)[0][:120]
    except (ValueError, OSError):
        return None


def _fill_hostname(log_id: int, ip: str) -> None:
    # ทำหลังส่งไฟล์แล้ว เพราะการหาชื่อเครื่องอาจช้าหลายวินาที
    name = resolve_hostname(ip)
    if name:
        with dbm.SessionLocal() as db:
            row = db.get(DownloadLog, log_id)
            if row is not None:
                row.hostname = name
                db.commit()


def _send(db: Session, request: Request, bg: BackgroundTasks, user: User, kind: str, filename: str,
          head: list[str], rows: list[list]) -> Response:
    body = _csv(head, rows)
    ip = request.client.host if request.client else "?"
    log = DownloadLog(user_id=user.id, username=user.username, display_name=user.display_name, role=user.role.value,
                      kind=kind, filename=filename[:200], row_count=len(rows), ip=ip,
                      user_agent=(request.headers.get("user-agent") or "")[:300] or None)
    db.add(log)
    db.commit()
    bg.add_task(_fill_hostname, log.id, ip)
    return Response(body, media_type="text/csv; charset=utf-8", background=bg,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"})


def _scope_suffix(db: Session, cid: int | None, grade: int | None) -> str:
    if cid is not None:
        room = db.get(Classroom, cid)
        return "_" + (room.name if room else str(cid)).replace("/", "-").replace("\\", "-")
    return f"_ม{grade}" if grade else ""


@router.get("/exports/daily.csv")
def export_daily(request: Request, bg: BackgroundTasks, day: date | None = None, classroom_id: int | None = None,
                 grade: int | None = GradeQ, db: Session = Depends(get_db), user: User = Staff):
    d = day or local_today()
    rows = daily(d, classroom_id, grade, db, user)
    name = f"เช็กชื่อ_{d.isoformat()}{_scope_suffix(db, scope_classroom(user, classroom_id), grade)}.csv"
    return _send(db, request, bg, user, "DAILY", name,
                 ["ห้อง", "เลขที่", "รหัส", "ชื่อ", "สถานะ", "เวลา", "บันทึกโดย"],
                 [[r.classroom, r.roll_no, r.student_code, r.name, STATUS.get(r.status, r.status),
                   to_local(r.check_in_at).strftime("%H:%M") if r.check_in_at else "",
                   METHOD.get(getattr(r.method, "value", r.method), "")] for r in rows])


@router.get("/exports/term-summary.csv")
def export_term(request: Request, bg: BackgroundTasks, term_id: int | None = None, classroom_id: int | None = None,
                grade: int | None = GradeQ, db: Session = Depends(get_db), user: User = Staff):
    term = _resolve_term(db, term_id)
    cid = scope_classroom(user, classroom_id)
    rows = _summary_rows(db, term, _students(db, cid, grade))
    name = f"สรุปภาคเรียน_{term.name.replace('/', '-')}{_scope_suffix(db, cid, grade)}.csv"
    return _send(db, request, bg, user, "TERM_SUMMARY", name,
                 ["ห้อง", "เลขที่", "รหัส", "ชื่อ", "มา", "สาย", "ขาด", "ลา", "สายนับเป็นขาด", "ขาดรวม"],
                 [[r.classroom, r.roll_no, r.student_code, r.name, r.present, r.late, r.absent, r.leave,
                   r.late_as_absent, r.total_absent] for r in rows])


# ---------------------------------------------------------------- ประวัติ (แอดมิน อ่านอย่างเดียว)
class DownloadRow(BaseModel):
    id: int
    at: datetime
    user_id: int
    username: str
    display_name: str
    role: str
    kind: str
    filename: str
    row_count: int
    ip: str
    hostname: str | None
    browser: str


class DownloadPage(BaseModel):
    total: int
    rows: list[DownloadRow]


def _browser(ua: str | None) -> str:
    ua = ua or ""
    app = next((n for k, n in (("Edg", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                               ("CriOS/", "Chrome"), ("Safari/", "Safari")) if k in ua), "")
    os_ = next((n for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                               ("Mac OS", "Mac"), ("Linux", "Linux")) if k in ua), "")
    return " บน ".join(x for x in (app, os_) if x) or "ไม่ทราบ (อาจไม่ได้โหลดจากหน้าเว็บ)"


@router.get("/admin/downloads", response_model=DownloadPage)
def list_downloads(from_day: date | None = None, to_day: date | None = None, user_id: int | None = None,
                   limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0),
                   db: Session = Depends(get_db), _: User = Admin):
    q = select(DownloadLog)
    if from_day:
        q = q.where(DownloadLog.at >= datetime.combine(from_day, time(0), tzinfo=settings.tz))
    if to_day:
        q = q.where(DownloadLog.at < datetime.combine(to_day + timedelta(days=1), time(0), tzinfo=settings.tz))
    if user_id is not None:
        q = q.where(DownloadLog.user_id == user_id)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(DownloadLog.at.desc(), DownloadLog.id.desc()).limit(limit).offset(offset))
    return DownloadPage(total=total, rows=[DownloadRow(
        id=r.id, at=to_local(r.at), user_id=r.user_id, username=r.username, display_name=r.display_name, role=r.role,
        kind=r.kind, filename=r.filename, row_count=r.row_count, ip=r.ip, hostname=r.hostname,
        browser=_browser(r.user_agent)) for r in rows])
