from __future__ import annotations

import base64

import numpy as np

from .conftest import DEVICE_TOKEN, login

MV = "sface_2021dec"
DEV = {"X-Device-Token": DEVICE_TOKEN}


def _emb(seed: int, n: int = 5, noise: float = 0.05) -> list[str]:
    rng = np.random.default_rng(seed)
    base = rng.normal(size=128).astype(np.float32)
    out = []
    for _ in range(n):
        v = base + rng.normal(scale=noise, size=128).astype(np.float32)
        out.append(base64.b64encode((v / np.linalg.norm(v)).astype(np.float32).tobytes()).decode())
    return out


def _gallery(c):
    return c.get(f"/api/v1/scanner/gallery?model_version={MV}", headers=DEV).json()


def test_upload_requires_consent(env):
    c, ids = env
    a = login(c, "admin")
    r = c.post(f"/api/v1/admin/students/{ids['s1']}/face-templates", headers=a,
               json={"model_version": MV, "embeddings": _emb(1)})
    assert r.status_code == 409


def test_enroll_gallery_and_withdraw(env):
    c, ids = env
    a = login(c, "admin")
    assert c.post(f"/api/v1/admin/students/{ids['s1']}/consent", headers=a,
                  json={"granted_by": "GUARDIAN", "document_ref": "F-001"}).status_code == 201
    r = c.post(f"/api/v1/admin/students/{ids['s1']}/face-templates", headers=a,
               json={"model_version": MV, "embeddings": _emb(1)}).json()
    assert r["stored"] == 5 and r["replaced"] == 0 and r["warnings"] == []

    g = _gallery(c)
    assert [s["student_id"] for s in g["students"]] == [ids["s1"]]
    assert g["students"][0]["display_name"] == "ชาย"
    assert len(g["students"][0]["embeddings"]) == 5
    rev1 = g["revision"]

    # ลงทะเบียนใหม่ = แทนที่ของเดิม
    r = c.post(f"/api/v1/admin/students/{ids['s1']}/face-templates", headers=a,
               json={"model_version": MV, "embeddings": _emb(2, n=3)}).json()
    assert r["stored"] == 3 and r["replaced"] == 5
    assert _gallery(c)["revision"] != rev1

    # รุ่นโมเดลอื่นไม่ปน
    assert c.get("/api/v1/scanner/gallery?model_version=other", headers=DEV).json()["students"] == []

    # ถอนความยินยอม -> ลบ embedding จริง
    out = c.delete(f"/api/v1/admin/students/{ids['s1']}/consent", headers=a).json()
    assert out["active"] is False and out["template_count"] == 0
    assert _gallery(c)["students"] == []


def test_similar_student_warning(env):
    c, ids = env
    a = login(c, "admin")
    for sid in (ids["s1"], ids["s2"]):
        c.post(f"/api/v1/admin/students/{sid}/consent", headers=a, json={"granted_by": "GUARDIAN"})
    c.post(f"/api/v1/admin/students/{ids['s1']}/face-templates", headers=a,
           json={"model_version": MV, "embeddings": _emb(7)})
    # s2 ใช้หน้าเดียวกับ s1 (ลงทะเบียนผิดคน) -> ต้องเตือน
    r = c.post(f"/api/v1/admin/students/{ids['s2']}/face-templates", headers=a,
               json={"model_version": MV, "embeddings": _emb(7)}).json()
    assert any("S001" in w for w in r["warnings"])


def test_inactive_student_excluded(env):
    c, ids = env
    a = login(c, "admin")
    c.post(f"/api/v1/admin/students/{ids['s1']}/consent", headers=a, json={"granted_by": "STUDENT"})
    c.post(f"/api/v1/admin/students/{ids['s1']}/face-templates", headers=a,
           json={"model_version": MV, "embeddings": _emb(3)})
    c.patch(f"/api/v1/admin/students/{ids['s1']}", headers=a, json={"active": False})
    assert _gallery(c)["students"] == []


def test_bad_embeddings_rejected(env):
    c, ids = env
    a = login(c, "admin")
    c.post(f"/api/v1/admin/students/{ids['s1']}/consent", headers=a, json={"granted_by": "GUARDIAN"})
    url = f"/api/v1/admin/students/{ids['s1']}/face-templates"
    assert c.post(url, headers=a, json={"model_version": MV, "embeddings": ["@@@"]}).status_code == 422
    zero = base64.b64encode(np.zeros(128, np.float32).tobytes()).decode()
    assert c.post(url, headers=a, json={"model_version": MV, "embeddings": [zero]}).status_code == 422
    mixed = _emb(1, n=1) + [base64.b64encode(np.ones(64, np.float32).tobytes()).decode()]
    assert c.post(url, headers=a, json={"model_version": MV, "embeddings": mixed}).status_code == 422


def test_gallery_requires_device(env):
    c, _ = env
    assert c.get(f"/api/v1/scanner/gallery?model_version={MV}").status_code == 401
    t = login(c, "t41")
    assert c.get("/api/v1/admin/face-enrollment", headers=t).status_code == 403


# ------------------------------------------------------------------ เก็บหน้าจากกล้องประตูเพิ่มเอง
def _vec(seed: int, noise: float, base_seed: int | None = None) -> str:
    rng = np.random.default_rng(base_seed if base_seed is not None else seed)
    base = rng.normal(size=128)
    v = base / np.linalg.norm(base) + np.random.default_rng(seed + 1000).normal(scale=noise / np.sqrt(128), size=128)
    return base64.b64encode((v / np.linalg.norm(v)).astype(np.float32).tobytes()).decode()


def _auto(c, sid, emb):
    return c.post("/api/v1/scanner/face-updates", headers=DEV,
                  json={"student_id": sid, "model_version": MV, "embedding": emb}).json()


def _enrolled(c, sid, seed):
    a = login(c, "admin")
    c.post(f"/api/v1/admin/students/{sid}/consent", headers=a, json={"granted_by": "GUARDIAN"})
    c.post(f"/api/v1/admin/students/{sid}/face-templates", headers=a,
           json={"model_version": MV, "embeddings": [_vec(seed * 10 + i, 0.3, seed) for i in range(3)]})
    return a


def test_auto_update_stores_new_angle_once_a_day(env):
    c, ids = env
    a = _enrolled(c, ids["s1"], 7)
    rev = _gallery(c)["revision"]
    assert _auto(c, ids["s1"], _vec(1, 0.8, 7)) == {"stored": True, "reason": "OK"}
    g = _gallery(c)
    assert g["revision"] != rev and len(g["students"][0]["embeddings"]) == 4
    assert _auto(c, ids["s1"], _vec(2, 0.8, 7))["reason"] == "TODAY_DONE"
    # ลงทะเบียนใหม่ / ถอนความยินยอม: ภาพที่เก็บเพิ่มหายไปด้วย
    c.post(f"/api/v1/admin/students/{ids['s1']}/face-templates", headers=a,
           json={"model_version": MV, "embeddings": [_vec(70, 0.3, 7)]})
    assert len(_gallery(c)["students"][0]["embeddings"]) == 1
    c.delete(f"/api/v1/admin/students/{ids['s1']}/consent", headers=a)
    assert _auto(c, ids["s1"], _vec(3, 0.8, 7))["reason"] == "NOT_ELIGIBLE"


def test_auto_update_refuses_other_faces_and_duplicates(env):
    c, ids = env
    _enrolled(c, ids["s1"], 7)
    _enrolled(c, ids["s2"], 8)
    assert _auto(c, ids["s1"], _vec(5, 0.8, 8))["reason"] == "NOT_CONFIDENT"   # หน้า s2 อ้างว่าเป็น s1
    assert _auto(c, ids["s1"], _vec(5, 3.0, 7))["reason"] == "NOT_CONFIDENT"   # คล้ายแค่นิดเดียว
    assert _auto(c, ids["s1"], _vec(70, 0.0, 7))["reason"] == "NOTHING_NEW"
    assert _auto(c, ids["s3"], _vec(5, 0.8, 9))["reason"] == "NOT_ELIGIBLE"    # ไม่มีความยินยอม
    assert c.post("/api/v1/scanner/face-updates", json={"student_id": ids["s1"], "model_version": MV,
                                                         "embedding": _vec(1, 0.8, 7)}).status_code == 401


def test_auto_update_keeps_at_most_four(env):
    from datetime import timedelta

    from app import db as dbm
    from app.models import FaceTemplate
    c, ids = env
    _enrolled(c, ids["s1"], 7)
    for i in range(6):
        assert _auto(c, ids["s1"], _vec(20 + i, 0.8, 7))["stored"]
        with dbm.SessionLocal() as db:  # เลื่อนเวลาให้เหมือนผ่านไปหนึ่งวัน
            for t in db.query(FaceTemplate).filter_by(source="AUTO_UPDATE"):
                t.created_at = t.created_at - timedelta(days=1)
            db.commit()
    with dbm.SessionLocal() as db:
        assert db.query(FaceTemplate).filter_by(source="AUTO_UPDATE").count() == 4
        assert db.query(FaceTemplate).filter_by(source="ENROLL").count() == 3
