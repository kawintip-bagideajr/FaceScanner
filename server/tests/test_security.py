from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.security import password_problem

from .conftest import login

A = "/api/v1/admin"


def test_password_policy():
    for bad in ("short1", "password123", "Password123!", "1234567890", "aaaaaaaaaaaa", "abcdefghijk",
                "somchai2024x", "สมชายใจดีมาก"):
        assert password_problem(bad, "somchai", "สมชาย ใจดี") is not None, bad
    for ok in ("k7m2p-xq9rt", "ครูประจำชั้น4/1", "Blue-Horse-42", "correct horse 9"):
        assert password_problem(ok, "somchai", "สมชาย ใจดี") is None, ok


def test_weak_password_rejected_everywhere(env):
    c, _ = env
    a = login(c, "admin")
    r = c.post(f"{A}/users", headers=a, json={"username": "newt", "password": "12345678901", "role": "TEACHER",
                                               "display_name": "ครูใหม่"})
    assert r.status_code == 422 and "เรียงกัน" in r.json()["detail"]
    users = {u["username"]: u["id"] for u in c.get(f"{A}/users", headers=a).json()}
    r = c.post(f"{A}/users/{users['t41']}/password", headers=a, json={"password": "t41t41t41t41"})
    assert r.status_code == 422


def test_password_reset_kicks_out_existing_sessions(env):
    c, _ = env
    a = login(c, "admin")
    t = login(c, "t41")
    assert c.get("/api/v1/auth/me", headers=t).status_code == 200
    users = {u["username"]: u["id"] for u in c.get(f"{A}/users", headers=a).json()}
    assert c.post(f"{A}/users/{users['t41']}/password", headers=a, json={"password": "x7-new-pass-k"}).status_code == 200
    r = c.get("/api/v1/auth/me", headers=t)
    assert r.status_code == 401 and "เข้าสู่ระบบใหม่" in r.json()["detail"]
    assert c.get("/api/v1/auth/me", headers=a).status_code == 200  # คนอื่นไม่หลุด


def test_own_password_change_returns_fresh_token(env):
    c, _ = env
    a = login(c, "admin")
    me = c.get("/api/v1/auth/me", headers=a).json()
    r = c.post(f"{A}/users/{me['id']}/password", headers=a, json={"password": "q8-boss-pass-z"}).json()
    assert c.get("/api/v1/auth/me", headers=a).status_code == 401
    assert c.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {r['access_token']}"}).status_code == 200


def test_deactivate_then_reactivate_does_not_revive_old_token(env):
    c, _ = env
    a = login(c, "admin")
    t = login(c, "t41")
    uid = {u["username"]: u["id"] for u in c.get(f"{A}/users", headers=a).json()}["t41"]
    c.patch(f"{A}/users/{uid}", headers=a, json={"active": False})
    c.patch(f"{A}/users/{uid}", headers=a, json={"active": True})
    assert c.get("/api/v1/auth/me", headers=t).status_code == 401
    assert c.get("/api/v1/auth/me", headers=login(c, "t41")).status_code == 200


def test_lockout_is_per_computer_not_per_account(env):
    c, _ = env
    prank = TestClient(app, client=("10.0.0.66", 5000))
    for _ in range(5):
        prank.post("/api/v1/auth/login", json={"username": "t41", "password": "wrong-wrong"})
    assert prank.post("/api/v1/auth/login", json={"username": "t41", "password": "password123"}).status_code == 429
    teacher_pc = TestClient(app, client=("10.0.0.10", 5000))
    assert teacher_pc.post("/api/v1/auth/login", json={"username": "t41", "password": "password123"}).status_code == 200


def test_lockout_per_computer_across_accounts(env):
    c, _ = env
    bot = TestClient(app, client=("10.0.0.77", 5000))
    for i in range(20):
        bot.post("/api/v1/auth/login", json={"username": f"guess{i % 6}", "password": "wrong-wrong"})
    r = bot.post("/api/v1/auth/login", json={"username": "admin", "password": "password123"})
    assert r.status_code == 429 and "เครื่องนี้" in r.json()["detail"]
