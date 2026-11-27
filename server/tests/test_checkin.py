from __future__ import annotations

import threading
from datetime import datetime, timedelta

from sqlalchemy import func, select

from app import db as dbm
from app.models import AttendanceRecord, RecognitionEvent

from .conftest import TZ, bkk, last_weekday, scan


def _day():
    return last_weekday(datetime.now(TZ).date())


def test_present_and_display_name(env):
    c, ids = env
    r = scan(c, ids["s1"], bkk(_day(), 7, 30)).json()
    assert r["result"] == "RECORDED" and r["code"] == "PRESENT" and r["status"] == "PRESENT"
    assert r["student"]["display_name"] == "ชาย"  # ชื่อเล่น ไม่ใช่ชื่อเต็ม


def test_on_time_boundary_0820(env):
    c, ids = env
    d = _day()
    assert scan(c, ids["s1"], bkk(d, 8, 20, 59)).json()["code"] == "PRESENT"
    assert scan(c, ids["s2"], bkk(d, 8, 21, 0)).json()["code"] == "LATE"


def test_too_early(env):
    c, ids = env
    r = scan(c, ids["s1"], bkk(_day(), 5, 59)).json()
    assert r["result"] == "NOT_RECORDED" and r["code"] == "TOO_EARLY"


def test_duplicate_face_then_qr(env):
    c, ids = env
    d = _day()
    assert scan(c, ids["s1"], bkk(d, 7, 0)).json()["result"] == "RECORDED"
    r = scan(c, ids["s1"], bkk(d, 7, 1), method="QR").json()
    assert r["result"] == "ALREADY_CHECKED_IN" and r["code"] == "PRESENT"
    with dbm.SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(AttendanceRecord)) == 1


def test_idempotent_replay(env):
    c, ids = env
    d = _day()
    a = scan(c, ids["s1"], bkk(d, 7, 0), key="same-key-0001").json()
    b = scan(c, ids["s1"], bkk(d, 7, 0), key="same-key-0001").json()
    assert a["result"] == b["result"] == "RECORDED"
    assert a["replay"] is False and b["replay"] is True
    with dbm.SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(RecognitionEvent)) == 1


def test_uncertain_not_recorded_and_no_name(env):
    c, ids = env
    r = scan(c, ids["s1"], bkk(_day(), 7, 0), decision="UNCERTAIN").json()
    assert r["result"] == "NOT_RECORDED" and r["code"] == "UNCERTAIN"
    assert r["student"] is None
    with dbm.SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(AttendanceRecord)) == 0
        assert db.scalar(select(func.count()).select_from(RecognitionEvent)) == 1  # เก็บ event ไว้ตรวจ


def test_weekend_not_school_day(env):
    c, ids = env
    d = datetime.now(TZ).date() - timedelta(days=1)
    while d.weekday() != 5:
        d -= timedelta(days=1)
    assert scan(c, ids["s1"], bkk(d, 7, 0)).json()["code"] == "NOT_SCHOOL_DAY"


def test_future_time_rejected(env):
    c, ids = env
    r = scan(c, ids["s1"], datetime.now(TZ) + timedelta(minutes=10)).json()
    assert r["code"] == "BAD_TIME"


def test_unknown_student(env):
    c, _ = env
    r = scan(c, 99999, bkk(_day(), 7, 0)).json()
    assert r["code"] == "UNKNOWN_STUDENT"


def test_bad_device_token(env):
    c, ids = env
    assert scan(c, ids["s1"], bkk(_day(), 7, 0), token="nope").status_code == 401


def test_out_of_order_events_keep_earliest(env):
    c, ids = env
    d = _day()
    assert scan(c, ids["s1"], bkk(d, 8, 30)).json()["code"] == "LATE"
    r = scan(c, ids["s1"], bkk(d, 8, 10)).json()  # มาจากคิวออฟไลน์ทีหลัง
    assert r["result"] == "RECORDED" and r["code"] == "PRESENT"


def test_three_lates_equal_one_absence(env):
    c, ids = env
    d = _day()
    days = []
    while len(days) < 3:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    results = [scan(c, ids["s1"], bkk(x, 8, 45)).json() for x in reversed(days)]
    assert [r["term_late_count"] for r in results] == [1, 2, 3]
    assert [r["late_absences"] for r in results] == [0, 0, 1]


def test_concurrent_scans_single_record(env):
    c, ids = env
    d = _day()
    out = []

    def worker(i):
        out.append(scan(c, ids["s2"], bkk(d, 7, 0, i), key=f"conc-{i:04d}").json()["result"])

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert out.count("RECORDED") >= 1
    assert set(out) <= {"RECORDED", "ALREADY_CHECKED_IN"}
    with dbm.SessionLocal() as db:
        n = db.scalar(select(func.count()).select_from(AttendanceRecord).where(AttendanceRecord.student_id == ids["s2"]))
    assert n == 1


def test_spoof_suspect_not_recorded_and_listed_for_admin(env):
    from datetime import datetime

    from .conftest import TZ, login, scan

    c, ids = env
    now = datetime.now(TZ)
    body = scan(c, ids["s1"], now, decision="SPOOF_SUSPECT").json()
    assert body["result"] == "NOT_RECORDED" and body.get("student") is None
    a = login(c, "admin")
    daily = {r["student_id"]: r["status"] for r in c.get("/api/v1/attendance/daily", headers=a).json()}
    assert daily[ids["s1"]] not in ("PRESENT", "LATE")
    ev = c.get("/api/v1/admin/recognition-events", headers=a).json()
    assert len(ev) == 1 and ev[0]["student_code"] == "S001" and ev[0]["classroom"] == "ม.4/1"
    assert c.get("/api/v1/admin/recognition-events", headers=login(c, "t41")).status_code == 403
