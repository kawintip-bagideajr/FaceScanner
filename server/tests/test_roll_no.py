from __future__ import annotations

from .conftest import login

HEAD = "student_code,first_name,last_name,nickname,classroom,roll_no\n"


def _import(c, a, body):
    return c.post("/api/v1/admin/students/import", headers=a, json={"csv": body}).json()


def test_sort_by_room_then_roll(env):
    c, _ = env
    a = login(c, "admin")
    r = _import(c, a, HEAD + "S002,สมหญิง,รักเรียน,,ม.4/1,1\nS001,สมชาย,ใจดี,ชาย,ม.4/1,2\n"
                       "A1,ก,ข,,ม.4/10,1\nA2,ค,ง,,ม.4/2,1\n")
    assert r["errors"] == []
    codes = [x["student_code"] for x in c.get("/api/v1/attendance/daily?grade=4", headers=a).json()]
    assert codes == ["S002", "S001", "A2", "A1"]  # ม.4/1 (เลขที่ 1,2) -> ม.4/2 -> ม.4/10
    rows = c.get("/api/v1/reports/term-summary?grade=4", headers=a).json()
    assert [x["roll_no"] for x in rows] == [1, 2, 1, 1]


def test_thai_header_and_invalid_roll(env):
    c, _ = env
    a = login(c, "admin")
    r = _import(c, a, "student_code,first_name,last_name,classroom,เลขที่\nB1,ก,ข,ม.1/1,7\nB2,ค,ง,ม.1/1,abc\n")
    assert len(r["errors"]) == 1 and "abc" in r["errors"][0]
    s = {x["student_code"]: x["roll_no"] for x in c.get("/api/v1/admin/students", headers=a).json()}
    assert s["B1"] == 7 and s["B2"] is None


def test_duplicate_roll_rejected(env):
    c, ids = env
    a = login(c, "admin")
    _import(c, a, HEAD + "S001,สมชาย,ใจดี,ชาย,ม.4/1,5\n")
    # ไฟล์ใหม่ใช้เลขที่ 5 ให้คนอื่น โดย S001 ไม่ได้อยู่ในไฟล์ -> ซ้ำ
    r = _import(c, a, HEAD + "S002,สมหญิง,รักเรียน,,ม.4/1,5\n")
    assert len(r["errors"]) == 1 and "S001" in r["errors"][0]
    # สลับเลขที่กันในไฟล์เดียว -> ได้
    r = _import(c, a, HEAD + "S001,สมชาย,ใจดี,ชาย,ม.4/1,2\nS002,สมหญิง,รักเรียน,,ม.4/1,5\n")
    assert r["errors"] == []
    # แก้ทีละคนให้ซ้ำ -> 409
    assert c.patch(f"/api/v1/admin/students/{ids['s1']}", headers=a, json={"roll_no": 5}).status_code == 409
    assert c.patch(f"/api/v1/admin/students/{ids['s1']}", headers=a, json={"roll_no": 3}).status_code == 200
