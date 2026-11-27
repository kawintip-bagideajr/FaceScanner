from __future__ import annotations

from datetime import datetime, timedelta

from .conftest import TZ, bkk, last_weekday, login, scan


def test_teacher_sees_only_own_classroom(env):
    c, ids = env
    t = login(c, "t41")
    rows = c.get("/api/v1/attendance/daily", headers=t).json()
    assert {r["student_id"] for r in rows} == {ids["s1"], ids["s2"]}
    assert c.get(f"/api/v1/attendance/daily?classroom_id={ids['r2']}", headers=t).status_code == 403
    d = last_weekday(datetime.now(TZ).date())
    r = c.put(f"/api/v1/attendance/{ids['s3']}/{d.isoformat()}", headers=t, json={"status": "PRESENT"})
    assert r.status_code == 403


def test_teacher_manual_edit_own_student(env):
    c, ids = env
    t = login(c, "t41")
    d = last_weekday(datetime.now(TZ).date())
    r = c.put(f"/api/v1/attendance/{ids['s1']}/{d.isoformat()}", headers=t,
              json={"status": "LATE", "note": "กล้องดับ ครูเห็นมาเอง"})
    assert r.status_code == 200 and r.json()["method"] == "MANUAL"


def test_student_permissions(env):
    c, ids = env
    s = login(c, "stu1")
    assert c.get("/api/v1/admin/students", headers=s).status_code == 403
    assert c.get("/api/v1/attendance/daily", headers=s).status_code == 403
    me = c.get("/api/v1/me/attendance", headers=s)
    assert me.status_code == 200 and me.json()["summary"]["student_id"] == ids["s1"]


def test_unauthenticated(env):
    c, _ = env
    assert c.get("/api/v1/attendance/daily").status_code == 401


def test_term_summary_late_rule(env):
    c, ids = env
    admin = login(c, "admin")
    d = datetime.now(TZ).date()
    lates = []
    while len(lates) < 4:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            lates.append(d)
    for x in lates:
        scan(c, ids["s1"], bkk(x, 9, 0))
    rows = {r["student_id"]: r for r in c.get("/api/v1/reports/term-summary", headers=admin).json()}
    s1 = rows[ids["s1"]]
    assert s1["late"] == 4 and s1["late_as_absent"] == 1 and s1["total_absent"] == s1["absent"] + 1


def test_login_lockout(env):
    c, _ = env
    for _ in range(5):
        assert c.post("/api/v1/auth/login", json={"username": "t41", "password": "wrong-pass"}).status_code == 401
    assert c.post("/api/v1/auth/login", json={"username": "t41", "password": "password123"}).status_code == 429


def test_import_students_csv(env):
    c, _ = env
    admin = login(c, "admin")
    csv_text = ("﻿student_code,first_name,last_name,nickname,classroom\n"
                "S100,ก,ข,เอ,ม.6/1\nS001,สมชาย,ใจดีมาก,ชาย,ม.4/1\n,ไม่มี,รหัส,,\n")
    r = c.post("/api/v1/admin/students/import", headers=admin, json={"csv": csv_text}).json()
    assert r["created"] == 1 and r["updated"] == 1 and r["classrooms_created"] == 1 and len(r["errors"]) == 1


def test_device_create_and_use(env):
    c, ids = env
    admin = login(c, "admin")
    dev = c.post("/api/v1/admin/devices", headers=admin, json={"name": "gate-2"}).json()
    d = last_weekday(datetime.now(TZ).date())
    assert scan(c, ids["s1"], bkk(d, 7, 0), token=dev["token"]).json()["result"] == "RECORDED"
    c.post(f"/api/v1/admin/devices/{dev['id']}/deactivate", headers=admin)
    assert scan(c, ids["s2"], bkk(d, 7, 0), token=dev["token"]).status_code == 401


def test_config_change_moves_late_cutoff(env):
    c, ids = env
    admin = login(c, "admin")
    r = c.put("/api/v1/admin/config", headers=admin,
              json={"check_in_open": "06:00:00", "on_time_until": "08:00:00", "late_per_absence": 3})
    assert r.status_code == 200
    d = last_weekday(datetime.now(TZ).date())
    assert scan(c, ids["s1"], bkk(d, 8, 10)).json()["code"] == "LATE"
