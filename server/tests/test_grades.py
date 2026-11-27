from __future__ import annotations

from app.schemas import grade_from_name

from .conftest import login


def test_grade_from_name():
    assert grade_from_name("ม.4/1") == 4
    assert grade_from_name("ม 6/12") == 6
    assert grade_from_name("M1/3") == 1
    assert grade_from_name("ม.7/1") is None
    assert grade_from_name("ห้องสมุด") is None


def test_classroom_grade_auto_and_validation(env):
    c, _ = env
    a = login(c, "admin")
    r = c.post("/api/v1/admin/classrooms", headers=a, json={"name": "ม.2/3"}).json()
    assert r["grade"] == 2
    assert c.post("/api/v1/admin/classrooms", headers=a, json={"name": "x", "grade": 7}).status_code == 422


def test_filter_by_grade(env):
    c, ids = env
    a = login(c, "admin")
    daily = c.get("/api/v1/attendance/daily?grade=5", headers=a).json()
    assert [r["student_id"] for r in daily] == [ids["s3"]] and daily[0]["grade"] == 5
    summ = c.get("/api/v1/reports/term-summary?grade=4", headers=a).json()
    assert {r["student_id"] for r in summ} == {ids["s1"], ids["s2"]}
    assert c.get("/api/v1/attendance/daily?grade=9", headers=a).status_code == 422
    assert len(c.get("/api/v1/admin/students?grade=4", headers=a).json()) == 2


def test_teacher_grade_filter_stays_in_own_room(env):
    c, _ = env
    t = login(c, "t41")  # ครู ม.4/1
    assert c.get("/api/v1/attendance/daily?grade=5", headers=t).json() == []


def test_import_sets_grade(env):
    c, _ = env
    a = login(c, "admin")
    c.post("/api/v1/admin/students/import", headers=a,
           json={"csv": "student_code,first_name,last_name,nickname,classroom\nX1,ก,ข,,ม.3/2\n"})
    rooms = {r["name"]: r["grade"] for r in c.get("/api/v1/admin/classrooms", headers=a).json()}
    assert rooms["ม.3/2"] == 3
