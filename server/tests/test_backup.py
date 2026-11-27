from __future__ import annotations

import json
import sqlite3
import zipfile
from datetime import datetime, timedelta

import pytest

from app import db as dbm
from app import maintenance as mt
from app.config import settings
from app.models import AttendanceRecord, AttendanceStatus, CheckInMethod, DayClosure, Student
from app.services import backup

from .conftest import TZ, bkk, last_weekday, login

URL = "/api/v1/admin/backups"
NOW = datetime(2026, 11, 25, 12, 0, tzinfo=TZ)


@pytest.fixture()
def data(env, tmp_path, monkeypatch):
    """data_dir แยกต่อ test และฐานข้อมูลชื่อเดียวกับของจริง"""
    c, ids = env
    d = tmp_path / "data"
    d.mkdir()
    dbm.engine.dispose()
    (tmp_path / "t.db").rename(d / "facescanner.db")
    monkeypatch.setattr(settings, "data_dir", d)
    dbm.init_engine(f"sqlite:///{(d / 'facescanner.db').as_posix()}")
    (d / "qr_secret").write_text("qr-original")
    (d / "jwt_secret").write_text("jwt-original")
    (d / "tls").mkdir()
    (d / "tls" / "ca.key").write_text("PRIVATE")
    monkeypatch.setattr(backup, "last_error", None)
    monkeypatch.setattr(backup, "extra_error", None)
    yield c, ids, d
    dbm.engine.dispose()


def _rename(sid, name):
    with dbm.SessionLocal() as db:
        db.get(Student, sid).first_name = name
        db.commit()


def _name(sid):
    with dbm.SessionLocal() as db:
        return db.get(Student, sid).first_name


def test_backup_has_data_still_in_wal_and_no_server_keys(data):
    _, ids, d = data
    _rename(ids["s1"], "ล่าสุด")
    assert (d / "facescanner.db-wal").stat().st_size > 0  # ยังไม่ลงไฟล์หลัก
    b = backup.make_backup()
    with zipfile.ZipFile(b.path) as z:
        assert set(z.namelist()) == {"facescanner.db", "qr_secret", "manifest.json"}
        assert json.loads(z.read("manifest.json"))["rows"]["students"] == 3
        z.extract("facescanner.db", d / "out")
    con = sqlite3.connect(d / "out" / "facescanner.db")
    assert con.execute("select first_name from students where id=?", (ids["s1"],)).fetchone()[0] == "ล่าสุด"
    con.close()
    assert [p.name for p in backup.backup_dir().iterdir()] == [b.path.name]  # ไม่มีไฟล์ชั่วคราวค้าง


def test_restore_round_trip(data):
    _, ids, d = data
    b = backup.make_backup()
    _rename(ids["s1"], "เปลี่ยนหลังสำรอง")
    (d / "qr_secret").write_text("qr-new")
    dbm.engine.dispose()  # = ปิดเซิร์ฟเวอร์
    kept, counts = backup.restore(b.path)
    assert counts["students"] == 3
    assert _name(ids["s1"]) == "สมชาย"
    assert (d / "qr_secret").read_text() == "qr-original"
    assert not (d / "jwt_secret").exists()  # ทุกคนต้องเข้าระบบใหม่
    assert (kept / "qr_secret").read_text() == "qr-new" and (kept / "facescanner.db").exists()
    assert (d / "tls" / "ca.key").exists()


def test_restore_refuses_while_database_is_open(data):
    _, ids, d = data
    b = backup.make_backup()
    _rename(ids["s1"], "ปัจจุบัน")
    with dbm.SessionLocal() as db:
        db.get(Student, ids["s1"])
        with pytest.raises(backup.BackupError, match="ปิดเซิร์ฟเวอร์"):
            backup.restore(b.path)
    assert _name(ids["s1"]) == "ปัจจุบัน"
    assert (d / "jwt_secret").read_text() == "jwt-original"
    assert not list((d / "backup").glob("before-restore-*"))


@pytest.mark.parametrize("make", ["text", "wrong_zip", "bad_db"])
def test_restore_rejects_bad_file_and_keeps_data(data, make):
    _, ids, d = data
    f = d / "x.zip"
    if make == "text":
        f.write_text("hello")
    else:
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("facescanner.db" if make == "bad_db" else "other.txt", "not a database" * 100)
    dbm.engine.dispose()
    with pytest.raises(backup.BackupError):
        backup.restore(f)
    assert _name(ids["s1"]) == "สมชาย"


def test_failed_backup_keeps_old_files_and_reports(data, monkeypatch):
    c, _, _ = data
    old = backup.make_backup(NOW - timedelta(days=1))

    def boom(*_a):
        raise backup.BackupError("ดิสก์เต็ม")

    monkeypatch.setattr(backup, "_copy_db", boom)
    a = login(c, "admin")
    r = c.post(URL, headers=a)
    assert r.status_code == 500 and "ดิสก์เต็ม" in r.json()["detail"]
    s = c.get(URL, headers=a).json()
    assert s["error"] == "ดิสก์เต็ม" and s["count"] == 1 and old.path.exists()


def _fake(days, hour):
    return backup.BackupFile(None, NOW.replace(hour=hour) - timedelta(days=days), 1)


def test_retention():
    files = [_fake(d, h) for d in range(0, 40) for h in (6, 10)]
    gone = {(b.at.date(), b.at.hour) for b in backup.to_delete(files, NOW)}
    by_age = {}
    for b in files:
        if (b.at.date(), b.at.hour) not in gone:
            by_age.setdefault((NOW.date() - b.at.date()).days, []).append(b.at.hour)
    assert by_age[0] == [6, 10] and by_age[1] == [6, 10]
    assert by_age[20] == [10]  # เก็บอันล่าสุดของวัน
    assert max(by_age) == 30
    ancient = [_fake(d, 6) for d in range(100, 110)]
    assert len(ancient) - len(backup.to_delete(ancient, NOW)) == backup.KEEP_MIN


def test_second_copy_and_missing_drive(data, tmp_path):
    usb = tmp_path / "usb"
    usb.mkdir()
    (usb / "ของครู.zip").write_text("อย่าลบ", encoding="utf-8")
    backup.set_extra_dir(usb)
    first = backup.make_backup(NOW)
    assert (usb / first.path.name).exists() and backup.extra_error is None
    backup.set_extra_dir(tmp_path / "unplugged")
    second = backup.make_backup(NOW + timedelta(hours=4))
    assert second.path.exists() and "ไม่พบ" in backup.extra_error  # หลักสำเร็จ รองเตือน
    assert not (tmp_path / "unplugged").exists()
    backup.set_extra_dir(usb)
    backup.make_backup(NOW + timedelta(hours=8))
    assert (usb / second.path.name).exists()  # ตามเก็บที่ตกหล่น
    assert (usb / "ของครู.zip").read_text(encoding="utf-8") == "อย่าลบ"


def test_due(data):
    assert backup.is_due(NOW)
    backup.make_backup(NOW)
    assert not backup.is_due(NOW + timedelta(hours=3, minutes=59))
    assert backup.is_due(NOW + timedelta(hours=4))
    assert backup.is_due(NOW - timedelta(days=2))  # นาฬิกาเคยเดินล้ำหน้า


def test_admin_only(data):
    c, _, _ = data
    for u in ("t41", "stu1"):
        h = login(c, u)
        assert c.get(URL, headers=h).status_code == 403 and c.post(URL, headers=h).status_code == 403
    assert c.get(URL).status_code == 401
    a = login(c, "admin")
    assert c.get(URL, headers=a).json()["stale"] is True
    r = c.post(URL, headers=a)
    assert r.status_code == 201 and r.json()["count"] == 1 and r.json()["stale"] is False


def test_day_is_closed_when_server_stays_open_past_midnight(data):
    _, ids, _ = data
    d = last_weekday(datetime.now(TZ).date())
    with dbm.SessionLocal() as db:
        db.add(AttendanceRecord(student_id=ids["s1"], school_date=d, status=AttendanceStatus.PRESENT,
                                method=CheckInMethod.QR, check_in_at=bkk(d, 7, 0)))
        db.commit()
    m = mt.Maintenance(d)
    m.tick(bkk(d, 23, 59))
    with dbm.SessionLocal() as db:
        assert db.get(DayClosure, d) is None
    m.tick(bkk(d + timedelta(days=1), 0, 1))
    with dbm.SessionLocal() as db:
        assert db.get(DayClosure, d).absent_created == 2


def test_one_failing_job_does_not_stop_others(data, monkeypatch):
    def boom(*_a):
        raise RuntimeError("x")

    monkeypatch.setattr(mt, "finalize_days", boom)
    m = mt.Maintenance(NOW.date() - timedelta(days=1))
    m.tick(NOW)
    assert len(backup.list_backups()) == 1
    assert m.day == NOW.date() - timedelta(days=1)  # ยังไม่สำเร็จ รอบหน้าลองใหม่


def test_stay_awake_only_in_check_in_window(env):
    d = last_weekday(datetime.now(TZ).date())
    assert mt.should_stay_awake(bkk(d, 7, 0)) and mt.should_stay_awake(bkk(d, 8, 20))
    assert not mt.should_stay_awake(bkk(d, 9, 0)) and not mt.should_stay_awake(bkk(d, 3, 0))
    sat = d + timedelta(days=(5 - d.weekday()) % 7)
    assert not mt.should_stay_awake(bkk(sat, 7, 0))
