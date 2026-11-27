from __future__ import annotations

from datetime import datetime, timedelta

from app.services.qr import BadToken, make_token, parse_token

from .conftest import TZ, bkk, last_weekday, login, qr_token, scan

A = "/api/v1/admin"


def _day():
    return last_weekday(datetime.now(TZ).date() + timedelta(days=1))


def test_token_roundtrip_and_tamper():
    t = make_token(42, 3)
    assert len(t) == 29 and t.startswith("FS1") and t.isalnum() and t == t.upper()
    assert parse_token(t) == (42, 3)
    assert parse_token(" " + t.lower() + "\n") == (42, 3)  # เครื่องอ่านบางรุ่นส่งตัวเล็ก/ช่องว่าง
    forged = make_token(43, 3)[:13] + t[13:]  # เปลี่ยนเลขนักเรียน แต่ใช้ลายมือชื่อเดิม
    for bad in (forged, t[:-1] + ("A" if t[-1] != "A" else "B"), "FS1", "", "hello"):
        try:
            parse_token(bad)
            raise AssertionError(bad)
        except BadToken:
            pass


def test_qr_checkin_records_and_returns_card_holder(env):
    c, ids = env
    r = scan(c, None, bkk(_day(), 7, 5), method="QR", qr=qr_token(ids["s1"])).json()
    assert r["result"] == "RECORDED" and r["code"] == "PRESENT"
    assert r["card"] == {"full_name": "สมชาย ใจดี", "classroom": "ม.4/1", "roll_no": None}
    assert r["student"]["display_name"] == "ชาย"


def test_qr_rejects_bare_student_id_and_forgery(env):
    c, ids = env
    d = _day()
    r = scan(c, ids["s1"], bkk(d, 7, 5), method="QR", qr="").json()  # ช่องโหว่เดิม: ส่งแค่ student_id
    assert r["result"] == "NOT_RECORDED" and r["code"] == "INVALID_QR" and r.get("student") is None
    fake = make_token(ids["s2"], 1)[:13] + qr_token(ids["s1"])[13:]
    assert scan(c, None, bkk(d, 7, 6), method="QR", qr=fake).json()["code"] == "INVALID_QR"
    # ลายมือชื่อถูกแต่ยังไม่เคยออกบัตร -> ไม่รับ
    assert scan(c, None, bkk(d, 7, 7), method="QR", qr=make_token(ids["s3"], 1)).json()["code"] == "INVALID_QR"


def test_reissue_revokes_old_card(env):
    c, ids = env
    a = login(c, "admin")
    old = qr_token(ids["s1"])
    card = c.post(f"{A}/students/{ids['s1']}/qr-card/reissue", headers=a).json()
    assert card["version"] == 2 and card["svg"].startswith("<svg")
    d = _day()
    assert scan(c, None, bkk(d, 7, 5), method="QR", qr=old).json()["code"] == "REVOKED_QR"
    assert scan(c, None, bkk(d, 7, 6), method="QR", qr=qr_token(ids["s1"])).json()["result"] == "RECORDED"


def test_list_cards_for_printing(env):
    c, ids = env
    a = login(c, "admin")
    cards = c.get(f"{A}/qr-cards?classroom_id={ids['r1']}", headers=a).json()
    assert [x["student_code"] for x in cards] == ["S001", "S002"]
    assert all(x["version"] == 1 and "<path" in x["svg"] for x in cards)
    assert "token" not in cards[0]
    assert c.get(f"{A}/qr-cards", headers=login(c, "t41")).status_code == 403


def test_inactive_student_card_not_recorded(env):
    c, ids = env
    a = login(c, "admin")
    tok = qr_token(ids["s3"])
    c.patch(f"{A}/students/{ids['s3']}", headers=a, json={"active": False})
    assert scan(c, None, bkk(_day(), 7, 5), method="QR", qr=tok).json()["code"] == "UNKNOWN_STUDENT"
