from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from app import db as dbm
from app.models import AttendanceRecord, DayClosure

from .conftest import TZ, bkk, last_weekday, login, scan


def _status(student_id, day):
    with dbm.SessionLocal() as db:
        r = db.scalar(select(AttendanceRecord).where(AttendanceRecord.student_id == student_id,
                                                     AttendanceRecord.school_date == day))
        return None if r is None else (r.status.value, r.method.value)


def test_finalize_marks_absent_and_leave(env):
    c, ids = env
    admin = login(c, "admin")
    d = last_weekday(datetime.now(TZ).date())
    scan(c, ids["s1"], bkk(d, 7, 0))
    lv = c.post("/api/v1/leaves", headers=admin, json={
        "student_id": ids["s2"], "start_date": d.isoformat(), "end_date": d.isoformat(), "reason": "ป่วย"}).json()
    c.post(f"/api/v1/leaves/{lv['id']}/approve", headers=admin)

    r = c.post("/api/v1/admin/finalize", headers=admin)
    assert r.status_code == 200
    assert _status(ids["s1"], d) == ("PRESENT", "FACE")
    assert _status(ids["s2"], d) == ("LEAVE", "SYSTEM")
    assert _status(ids["s3"], d) == ("ABSENT", "SYSTEM")
    # วันอื่นในภาคเรียนไม่มีการเช็กชื่อเลย -> ต้องถูกข้าม ไม่ใช่ขาดทั้งโรงเรียน
    closures = [x for x in r.json() if x["school_date"] != d.isoformat()]
    assert closures and all(x["skipped"] for x in closures)
    # เรียกซ้ำไม่สร้างซ้ำ
    assert c.post("/api/v1/admin/finalize", headers=admin).json() == []


def test_day_without_activity_skipped_then_forced(env):
    c, ids = env
    admin = login(c, "admin")
    d = last_weekday(datetime.now(TZ).date())
    c.post("/api/v1/admin/finalize", headers=admin)
    assert _status(ids["s1"], d) is None
    with dbm.SessionLocal() as db:
        assert db.get(DayClosure, d).skipped is True
    r = c.post(f"/api/v1/admin/close-day/{d.isoformat()}", headers=admin).json()
    assert r["skipped"] is False and r["absent_created"] == 3
    assert _status(ids["s1"], d) == ("ABSENT", "SYSTEM")


def test_offline_event_after_close_upgrades_absent(env):
    c, ids = env
    admin = login(c, "admin")
    d = last_weekday(datetime.now(TZ).date())
    scan(c, ids["s1"], bkk(d, 7, 0))
    c.post("/api/v1/admin/finalize", headers=admin)
    assert _status(ids["s2"], d) == ("ABSENT", "SYSTEM")
    r = scan(c, ids["s2"], bkk(d, 7, 15)).json()  # event ค้างในคิวออฟไลน์ส่งมาทีหลัง
    assert r["result"] == "RECORDED" and r["code"] == "PRESENT"
    assert _status(ids["s2"], d) == ("PRESENT", "FACE")


def test_leave_approved_after_close_converts_absent(env):
    c, ids = env
    admin = login(c, "admin")
    d = last_weekday(datetime.now(TZ).date())
    scan(c, ids["s1"], bkk(d, 7, 0))
    c.post("/api/v1/admin/finalize", headers=admin)
    lv = c.post("/api/v1/leaves", headers=admin, json={
        "student_id": ids["s3"], "start_date": d.isoformat(), "end_date": d.isoformat(), "reason": "ธุระ"}).json()
    c.post(f"/api/v1/leaves/{lv['id']}/approve", headers=admin)
    assert _status(ids["s3"], d) == ("LEAVE", "SYSTEM")
