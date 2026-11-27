from __future__ import annotations

from app import db as dbm
from app.models import User
from sqlalchemy import delete

from .conftest import login

A = "/api/v1/admin"


def _wipe_users():
    with dbm.SessionLocal() as db:
        db.execute(delete(User))
        db.commit()


def test_first_admin_only_when_empty(env):
    c, _ = env
    assert c.get("/api/v1/setup/status").json() == {"needs_admin": False, "from_server_computer": True}
    body = {"username": "principal", "display_name": "ผอ.", "password": "longpassword1"}
    assert c.post("/api/v1/setup/admin", json=body).status_code == 409
    _wipe_users()
    assert c.get("/api/v1/setup/status").json()["needs_admin"] is True
    assert c.post("/api/v1/setup/admin", json={**body, "password": "short"}).status_code == 422
    r = c.post("/api/v1/setup/admin", json=body)
    assert r.status_code == 201 and r.json()["role"] == "ADMIN"
    tok = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert c.get("/api/v1/auth/me", headers=tok).json()["username"] == "principal"
    assert c.post("/api/v1/setup/admin", json={**body, "username": "second"}).status_code == 409


def test_first_admin_rejected_from_lan(env):
    from fastapi.testclient import TestClient
    from app.main import app
    c, _ = env
    _wipe_users()
    lan = TestClient(app, client=("192.168.1.50", 50000))
    assert lan.get("/api/v1/setup/status").json() == {"needs_admin": True, "from_server_computer": False}
    r = lan.post("/api/v1/setup/admin", json={"username": "evil", "display_name": "x", "password": "longpassword1"})
    assert r.status_code == 403


def test_teacher_room_password_and_deactivate(env):
    c, ids = env
    a = login(c, "admin")
    users = {u["username"]: u for u in c.get(f"{A}/users", headers=a).json()}
    t = users["t41"]
    r = c.patch(f"{A}/users/{t['id']}", headers=a, json={"classroom_id": ids["r2"], "display_name": "ครูใหม่"})
    assert r.json()["classroom_id"] == ids["r2"] and r.json()["display_name"] == "ครูใหม่"
    rows = c.get("/api/v1/attendance/daily", headers=login(c, "t41")).json()
    assert {x["classroom"] for x in rows} == {"ม.5/1"}
    assert c.post(f"{A}/users/{t['id']}/password", headers=a, json={"password": "newpassword9"}).json() == {"access_token": None}
    assert c.post("/api/v1/auth/login", json={"username": "t41", "password": "password123"}).status_code == 401
    assert c.post("/api/v1/auth/login", json={"username": "t41", "password": "newpassword9"}).status_code == 200
    assert c.patch(f"{A}/users/{t['id']}", headers=a, json={"active": False}).json()["active"] is False
    assert c.post("/api/v1/auth/login", json={"username": "t41", "password": "newpassword9"}).status_code == 401


def test_cannot_lock_out_last_admin(env):
    c, _ = env
    a = login(c, "admin")
    me = c.get("/api/v1/auth/me", headers=a).json()
    assert c.patch(f"{A}/users/{me['id']}", headers=a, json={"active": False}).status_code == 400


def test_import_thai_headers_dry_run_then_commit(env):
    c, _ = env
    a = login(c, "admin")
    csv = "﻿เลขที่,รหัสนักเรียน,ชื่อ,นามสกุล,ชื่อเล่น,ห้อง\n1,30001,มานี,มีนา,นี,ม.1/1\n2,30002,ปิติ,ชูใจ,,ม.1/1\n\n"
    r = c.post(f"{A}/students/import", headers=a, json={"csv": csv, "dry_run": True}).json()
    assert r == {"created": 2, "updated": 0, "classrooms_created": 1, "errors": [], "dry_run": True,
                 "new_classrooms": ["ม.1/1"]}
    codes = {s["student_code"] for s in c.get(f"{A}/students", headers=a).json()}
    assert "30001" not in codes
    assert "ม.1/1" not in {x["name"] for x in c.get(f"{A}/classrooms", headers=a).json()}
    r = c.post(f"{A}/students/import", headers=a, json={"csv": csv}).json()
    assert r["created"] == 2 and r["dry_run"] is False
    s = {x["student_code"]: x for x in c.get(f"{A}/students", headers=a).json()}
    assert s["30001"]["nickname"] == "นี" and s["30001"]["roll_no"] == 1


def test_import_explains_bad_files(env):
    c, _ = env
    a = login(c, "admin")
    r = c.post(f"{A}/students/import", headers=a, json={"csv": "name,surname\nก,ข\n"})
    assert r.status_code == 422 and "รหัสนักเรียน" in r.json()["detail"]
    r = c.post(f"{A}/students/import", headers=a, json={"csv": "รหัสนักเรียน,ชื่อ,นามสกุล\n"})
    assert r.status_code == 422
    r = c.post(f"{A}/students/import", headers=a,
               json={"csv": "รหัสนักเรียน,ชื่อ,นามสกุล\n9,ก,ข\n9,ค,ง\n", "dry_run": True}).json()
    assert r["errors"][0].startswith("รหัสซ้ำในไฟล์: 9")
