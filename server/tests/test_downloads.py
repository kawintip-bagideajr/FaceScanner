from __future__ import annotations

from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from app import db as dbm
from app.main import app
from app.models import Student
from app.routers import exports

from .conftest import login

L = "/api/v1/admin/downloads"


@pytest.fixture(autouse=True)
def _no_dns(monkeypatch):
    monkeypatch.setattr(exports, "resolve_hostname", lambda ip: {"10.0.0.10": "TEACHER-PC"}.get(ip))


def test_download_is_logged_with_who_what_when_where(env):
    c, _ = env
    pc = TestClient(app, client=("10.0.0.10", 5000),
                    headers={"user-agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/130 Safari/537 Edg/130"})
    r = pc.get("/api/v1/exports/daily.csv", headers=login(pc, "t41"))
    assert r.status_code == 200 and r.content.startswith(b"\xef\xbb\xbf")
    fname = unquote(r.headers["content-disposition"].split("''")[1])
    assert fname.startswith("เช็กชื่อ_") and fname.endswith("_ม.4-1.csv")
    d = c.get(L, headers=login(c, "admin")).json()
    assert d["total"] == 1
    row = d["rows"][0]
    assert (row["username"], row["kind"], row["filename"], row["row_count"]) == ("t41", "DAILY", fname, 2)
    assert (row["ip"], row["hostname"], row["browser"]) == ("10.0.0.10", "TEACHER-PC", "Edge บน Windows")
    assert row["at"]


def test_teacher_file_only_has_own_room(env):
    c, ids = env
    t = login(c, "t41")
    body = c.get("/api/v1/exports/term-summary.csv", headers=t).content.decode("utf-8-sig")
    assert "S001" in body and "S003" not in body
    assert c.get(f"/api/v1/exports/daily.csv?classroom_id={ids['r2']}", headers=t).status_code == 403


def test_denied_downloads_give_no_file(env):
    c, _ = env
    assert c.get("/api/v1/exports/daily.csv").status_code == 401
    assert c.get("/api/v1/exports/daily.csv", headers=login(c, "stu1")).status_code == 403
    assert c.get(L, headers=login(c, "admin")).json()["total"] == 0


def test_log_is_admin_only_and_read_only(env):
    c, _ = env
    assert c.get(L, headers=login(c, "t41")).status_code == 403
    a = login(c, "admin")
    c.get("/api/v1/exports/daily.csv", headers=a)
    rid = c.get(L, headers=a).json()["rows"][0]["id"]
    for m in ("delete", "put", "patch"):
        assert getattr(c, m)(f"{L}/{rid}", headers=a).status_code in (404, 405)
    assert c.delete(L, headers=a).status_code == 405


def test_no_log_no_file(env, monkeypatch):
    c, _ = env
    a = login(c, "admin")

    def boom(*_a, **_k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(exports, "DownloadLog", boom)
    safe = TestClient(app, raise_server_exceptions=False)
    assert safe.get("/api/v1/exports/daily.csv", headers=a).status_code == 500


def test_filters_by_day_and_user(env):
    c, _ = env
    a = login(c, "admin")
    c.get("/api/v1/exports/daily.csv", headers=a)
    c.get("/api/v1/exports/term-summary.csv", headers=login(c, "t41"))
    rows = c.get(L, headers=a).json()["rows"]
    t41 = next(r["user_id"] for r in rows if r["username"] == "t41")
    assert c.get(f"{L}?user_id={t41}", headers=a).json()["total"] == 1
    today = rows[0]["at"][:10]
    assert c.get(f"{L}?from_day={today}&to_day={today}", headers=a).json()["total"] == 2
    assert c.get(f"{L}?to_day=2000-01-01", headers=a).json()["total"] == 0


def test_formula_cells_are_neutralised(env):
    c, ids = env
    with dbm.SessionLocal() as db:
        db.get(Student, ids["s1"]).first_name = "=HYPERLINK(1)"
        db.commit()
    body = c.get("/api/v1/exports/daily.csv", headers=login(c, "admin")).content.decode("utf-8-sig")
    assert "\"'=HYPERLINK(1) ใจดี\"" in body
