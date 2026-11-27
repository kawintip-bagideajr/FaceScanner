from __future__ import annotations

import base64

import numpy as np

from app.routers.promotion import next_room_name

from .conftest import login

A = "/api/v1/admin"


def _rooms(c, a):
    return {r["name"]: r["id"] for r in c.get(f"{A}/classrooms", headers=a).json()}


def _students(c, a, inactive=False):
    rows = c.get(f"{A}/students?include_inactive={str(inactive).lower()}", headers=a).json()
    return {s["student_code"]: s for s in rows}


def test_next_room_name():
    assert next_room_name("ม.1/2") == "ม.2/2"
    assert next_room_name("ม 3/10") == "ม 4/10"
    assert next_room_name("ม.6/1") is None
    assert next_room_name("ห้องสมุด") is None


def test_plan_suggests_next_grade(env):
    c, ids = env
    a = login(c, "admin")
    c.post(f"{A}/classrooms", headers=a, json={"name": "ม.6/1"})
    plan = {r["from_name"]: r for r in c.get(f"{A}/promotion/plan", headers=a).json()}
    assert plan["ม.4/1"]["action"] == "MOVE" and plan["ม.4/1"]["to_name"] == "ม.5/1"
    assert plan["ม.4/1"]["students"] == 2
    assert "ม.6/1" not in plan  # ห้องว่างไม่อยู่ในแผน


def test_promote_whole_school_keeps_face_and_rolls(env):
    c, ids = env
    a = login(c, "admin")
    c.patch(f"{A}/students/{ids['s1']}", headers=a, json={"roll_no": 1})
    c.patch(f"{A}/students/{ids['s3']}", headers=a, json={"roll_no": 1})
    c.post(f"{A}/students/{ids['s1']}/consent", headers=a, json={"granted_by": "GUARDIAN"})
    emb = base64.b64encode(np.ones(8, dtype=np.float32).tobytes()).decode()
    assert c.post(f"{A}/students/{ids['s1']}/face-templates", headers=a,
                  json={"model_version": "m1", "embeddings": [emb]}).status_code == 201

    rows = [{"from_classroom_id": ids["r1"], "action": "MOVE", "to_name": "ม.5/1"},
            {"from_classroom_id": ids["r2"], "action": "MOVE", "to_name": "ม.6/1"}]
    dry = c.post(f"{A}/promotion", headers=a, json={"rows": rows, "dry_run": True}).json()
    assert dry["dry_run"] and dry["moved"] == 3 and dry["rooms_created"] == ["ม.6/1"]
    assert "ม.6/1" not in _rooms(c, a)  # dry run ไม่บันทึก

    r = c.post(f"{A}/promotion", headers=a, json={"rows": rows}).json()
    assert r["moved"] == 3 and r["warnings"] == []  # ม.5/1 ว่างลงพร้อมกัน เลขที่ 1 ไม่ชน
    rooms = _rooms(c, a)
    s = _students(c, a)
    assert s["S001"]["classroom_id"] == rooms["ม.5/1"] and s["S001"]["roll_no"] == 1
    assert s["S003"]["classroom_id"] == rooms["ม.6/1"]

    # ใบหน้าเดิมยังอยู่ เครื่องสแกนยังเห็น
    g = c.get("/api/v1/scanner/gallery?model_version=m1", headers={"X-Device-Token": "dev_test_token_123456"}).json()
    assert [x["student_id"] for x in g["students"]] == [ids["s1"]]

    # ยกเลิกทั้งชุด
    batch = c.get(f"{A}/promotion/batches", headers=a).json()[0]
    assert batch["batch_id"] == r["batch_id"] and batch["moved"] == 3
    u = c.post(f"{A}/promotion/batches/{r['batch_id']}/undo", headers=a).json()
    assert u["restored"] == 3
    s = _students(c, a)
    assert s["S001"]["classroom_id"] == ids["r1"] and s["S003"]["classroom_id"] == ids["r2"]
    assert c.post(f"{A}/promotion/batches/{r['batch_id']}/undo", headers=a).status_code == 409


def test_graduate_hides_student(env):
    c, ids = env
    a = login(c, "admin")
    r = c.post(f"{A}/promotion", headers=a, json={"rows": [
        {"from_classroom_id": ids["r2"], "action": "GRADUATE"}]}).json()
    assert r["graduated"] == 1
    assert "S003" not in _students(c, a)
    assert _students(c, a, inactive=True)["S003"]["active"] is False
    c.post(f"{A}/promotion/batches/{r['batch_id']}/undo", headers=a)
    assert "S003" in _students(c, a)


def test_roll_conflict_with_staying_students(env):
    c, ids = env
    a = login(c, "admin")
    c.patch(f"{A}/students/{ids['s1']}", headers=a, json={"roll_no": 1})
    c.patch(f"{A}/students/{ids['s3']}", headers=a, json={"roll_no": 1})
    # ม.4/1 -> ม.5/1 แต่ ม.5/1 อยู่ที่เดิม -> เลขที่ 1 ชน
    r = c.post(f"{A}/promotion", headers=a, json={"rows": [
        {"from_classroom_id": ids["r1"], "action": "MOVE", "to_name": "ม.5/1"},
        {"from_classroom_id": ids["r2"], "action": "STAY"}]}).json()
    assert r["moved"] == 2 and len(r["warnings"]) == 1 and "S001" in r["warnings"][0]
    assert _students(c, a)["S001"]["roll_no"] is None


def test_promotion_validation(env):
    c, ids = env
    a = login(c, "admin")
    bad = [{"from_classroom_id": ids["r1"], "action": "MOVE", "to_name": "ม.4/1"}]
    assert c.post(f"{A}/promotion", headers=a, json={"rows": bad}).status_code == 422
    bad = [{"from_classroom_id": ids["r1"], "action": "MOVE"}]
    assert c.post(f"{A}/promotion", headers=a, json={"rows": bad}).status_code == 422
    t = login(c, "t41")
    assert c.get(f"{A}/promotion/plan", headers=t).status_code == 403


def test_move_single_student_and_history(env):
    c, ids = env
    a = login(c, "admin")
    c.patch(f"{A}/students/{ids['s3']}", headers=a, json={"roll_no": 4})
    assert c.post(f"{A}/students/move", headers=a, json={"student_ids": [ids["s1"]], "to_classroom_id": ids["r2"],
                                                        "roll_no": 4}).status_code == 409
    r = c.post(f"{A}/students/move", headers=a, json={"student_ids": [ids["s1"]], "to_classroom_id": ids["r2"],
                                                    "roll_no": 7}).json()
    assert r["moved"] == 1
    c.patch(f"{A}/students/{ids['s1']}", headers=a, json={"classroom_id": ids["r1"]})
    h = c.get(f"{A}/students/{ids['s1']}/moves", headers=a).json()
    assert [(x["from_name"], x["to_name"]) for x in h] == [("ม.5/1", "ม.4/1"), ("ม.4/1", "ม.5/1")]
    assert h[1]["to_roll_no"] == 7
