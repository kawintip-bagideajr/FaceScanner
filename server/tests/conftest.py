from __future__ import annotations

import os
import sys
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="facescanner_test_")
os.environ["FS_DATA_DIR"] = _TMP
os.environ["FS_FINALIZE_ON_STARTUP"] = "0"
os.environ["FS_MAINTENANCE"] = "0"
os.environ["FS_JWT_SECRET"] = "test-secret-" + "x" * 32
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import db as dbm  # noqa: E402
from app.config import settings  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Classroom, Device, Role, Student, Term, User  # noqa: E402
from app.security import hash_device_token, hash_password  # noqa: E402

DEVICE_TOKEN = "dev_test_token_123456"
TZ = settings.tz


def bkk(d: date, hh: int, mm: int, ss: int = 0) -> datetime:
    return datetime.combine(d, time(hh, mm, ss), tzinfo=TZ)


def last_weekday(before: date) -> date:
    d = before - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


@pytest.fixture()
def env(tmp_path):
    """ฐานข้อมูลใหม่ทุก test + ข้อมูลพื้นฐาน"""
    from app.routers import auth as auth_router

    auth_router._pair_fails.clear(); auth_router._ip_fails.clear()
    dbm.init_engine(f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    dbm.create_schema()
    today = datetime.now(TZ).date()
    with dbm.SessionLocal() as db:
        db.add(Term(name="T", start_date=today - timedelta(days=60), end_date=today + timedelta(days=60)))
        r1, r2 = Classroom(name="ม.4/1", grade=4), Classroom(name="ม.5/1", grade=5)
        db.add_all([r1, r2])
        db.flush()
        s1 = Student(student_code="S001", first_name="สมชาย", last_name="ใจดี", nickname="ชาย",
                     classroom_id=r1.id, enrolled_on=today - timedelta(days=60))
        s2 = Student(student_code="S002", first_name="สมหญิง", last_name="รักเรียน",
                     classroom_id=r1.id, enrolled_on=today - timedelta(days=60))
        s3 = Student(student_code="S003", first_name="มานะ", last_name="อดทน",
                     classroom_id=r2.id, enrolled_on=today - timedelta(days=60))
        db.add_all([s1, s2, s3])
        db.flush()
        pw = hash_password("password123")
        db.add_all([
            User(username="admin", password_hash=pw, role=Role.ADMIN, display_name="Admin"),
            User(username="t41", password_hash=pw, role=Role.TEACHER, display_name="ครู 4/1", classroom_id=r1.id),
            User(username="stu1", password_hash=pw, role=Role.STUDENT, display_name="ชาย", student_id=s1.id),
        ])
        db.add(Device(name="gate", token_hash=hash_device_token(DEVICE_TOKEN)))
        db.commit()
        ids = {"s1": s1.id, "s2": s2.id, "s3": s3.id, "r1": r1.id, "r2": r2.id}
    with TestClient(app) as client:
        yield client, ids


def login(client, username: str) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": "password123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


_counter = [0]


def qr_token(student_id: int) -> str:
    """รหัสบัตร QR ที่ถูกต้องของนักเรียน (สร้างบัตรใบแรกให้ถ้ายังไม่มี)"""
    from app.models import Student as S
    from app.services.qr import card_for, make_token

    with dbm.SessionLocal() as db:
        card = card_for(db, db.get(S, student_id))
        db.commit()
        return make_token(student_id, card.version)


def scan(client, student_id, when: datetime, *, key: str | None = None, method="FACE", decision="ACCEPT",
         token: str = DEVICE_TOKEN, qr: str | None = None):
    _counter[0] += 1
    body = {"idempotency_key": key or f"key-{_counter[0]:08d}", "method": method,
            "occurred_at": when.isoformat(), "decision": decision, "student_id": student_id,
            "top1_score": 0.6, "top2_score": 0.3}
    if method == "QR":
        body["qr_token"] = qr if qr is not None else qr_token(student_id)
    return client.post("/api/v1/scanner/checkins", json=body, headers={"X-Device-Token": token})
