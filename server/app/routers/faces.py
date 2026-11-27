"""ความยินยอม (PDPA) + ข้อมูลใบหน้า (embedding เท่านั้น ไม่เก็บรูป) + gallery ให้เครื่องสแกน

กติกา:
- อัปโหลด embedding ได้เฉพาะนักเรียนที่มีความยินยอมที่ยังไม่ถอน
- ถอนความยินยอม = ลบ embedding ทั้งหมดของนักเรียนคนนั้นทันที (ลบจริง ไม่ใช่ซ่อน)
- gallery ส่งเฉพาะนักเรียนที่ active + ยินยอม + มี template ของรุ่นโมเดลที่ขอ
"""
from __future__ import annotations

import base64
import hashlib
from datetime import timedelta
from typing import Literal

import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import BiometricConsent, Device, FaceTemplate, Role, Student, User, utcnow
from ..security import current_device, require_roles
from ..services.common import audit
from .deps import get_student_or_404

router = APIRouter(tags=["faces"])
Admin = Depends(require_roles(Role.ADMIN))

MAX_TEMPLATES = 20
MAX_DIM = 2048
# ถ้า embedding ใหม่คล้ายนักเรียนคนอื่นเกินค่านี้ -> เตือน (อาจลงทะเบียนผิดคน หรือเป็นพี่น้อง/ฝาแฝด)
SIMILAR_WARN = 0.5


class ConsentIn(BaseModel):
    granted_by: Literal["GUARDIAN", "STUDENT"]
    document_ref: str | None = Field(default=None, max_length=200, description="เลขที่/ที่เก็บแบบฟอร์ม")


class ConsentOut(BaseModel):
    student_id: int
    active: bool
    granted_by: str | None = None
    granted_at: str | None = None
    template_count: int


class TemplatesIn(BaseModel):
    model_version: str = Field(min_length=1, max_length=64)
    embeddings: list[str] = Field(min_length=1, max_length=MAX_TEMPLATES, description="base64 ของ float32")
    quality_scores: list[float] | None = None


class TemplatesOut(BaseModel):
    student_id: int
    model_version: str
    stored: int
    replaced: int
    warnings: list[str]


def _active_consent(db: Session, student_id: int) -> BiometricConsent | None:
    return db.scalar(select(BiometricConsent).where(
        BiometricConsent.student_id == student_id, BiometricConsent.withdrawn_at.is_(None))
        .order_by(BiometricConsent.id.desc()))


def _template_count(db: Session, student_id: int) -> int:
    return len(db.scalars(select(FaceTemplate.id).where(FaceTemplate.student_id == student_id)).all())


def _consent_out(db: Session, student_id: int) -> ConsentOut:
    c = _active_consent(db, student_id)
    return ConsentOut(student_id=student_id, active=c is not None,
                      granted_by=c.granted_by if c else None,
                      granted_at=c.granted_at.isoformat() if c else None,
                      template_count=_template_count(db, student_id))


def _decode(b64: str) -> np.ndarray:
    try:
        raw = base64.b64decode(b64, validate=True)
    except ValueError:
        raise HTTPException(422, "embedding ไม่ใช่ base64") from None
    if not raw or len(raw) % 4 or len(raw) // 4 > MAX_DIM:
        raise HTTPException(422, "ขนาด embedding ไม่ถูกต้อง")
    v = np.frombuffer(raw, dtype=np.float32)
    if not np.all(np.isfinite(v)):
        raise HTTPException(422, "embedding มีค่าไม่ถูกต้อง")
    n = float(np.linalg.norm(v))
    if n < 1e-6:
        raise HTTPException(422, "embedding เป็นศูนย์")
    return v / n


# ---------------------------------------------------------------- consent
@router.get("/admin/students/{student_id}/consent", response_model=ConsentOut)
def get_consent(student_id: int, db: Session = Depends(get_db), _: User = Admin):
    get_student_or_404(db, student_id)
    return _consent_out(db, student_id)


@router.post("/admin/students/{student_id}/consent", response_model=ConsentOut, status_code=201)
def grant_consent(student_id: int, body: ConsentIn, db: Session = Depends(get_db), user: User = Admin):
    get_student_or_404(db, student_id)
    if _active_consent(db, student_id) is None:
        db.add(BiometricConsent(student_id=student_id, granted_by=body.granted_by,
                                document_ref=body.document_ref))
        audit(db, "CONSENT_GRANTED", "student", student_id, user_id=user.id, by=body.granted_by)
        db.commit()
    return _consent_out(db, student_id)


@router.delete("/admin/students/{student_id}/consent", response_model=ConsentOut)
def withdraw_consent(student_id: int, db: Session = Depends(get_db), user: User = Admin):
    get_student_or_404(db, student_id)
    c = _active_consent(db, student_id)
    if c is not None:
        c.withdrawn_at = utcnow()
    n = db.execute(delete(FaceTemplate).where(FaceTemplate.student_id == student_id)).rowcount
    audit(db, "CONSENT_WITHDRAWN", "student", student_id, user_id=user.id, templates_deleted=n)
    db.commit()
    return _consent_out(db, student_id)


# ---------------------------------------------------------------- templates
@router.post("/admin/students/{student_id}/face-templates", response_model=TemplatesOut, status_code=201)
def upload_templates(student_id: int, body: TemplatesIn, db: Session = Depends(get_db), user: User = Admin):
    s = get_student_or_404(db, student_id)
    if not s.active:
        raise HTTPException(409, "นักเรียนคนนี้ถูกปิดใช้งาน")
    if _active_consent(db, student_id) is None:
        raise HTTPException(409, "ยังไม่มีความยินยอมให้ใช้ข้อมูลใบหน้า - บันทึกความยินยอมก่อน")
    vecs = [_decode(e) for e in body.embeddings]
    if len({v.shape[0] for v in vecs}) != 1:
        raise HTTPException(422, "embedding ต้องมีขนาดเท่ากันทั้งหมด")
    if body.quality_scores is not None and len(body.quality_scores) != len(vecs):
        raise HTTPException(422, "quality_scores ต้องมีจำนวนเท่ากับ embeddings")

    warnings: list[str] = []
    new = np.stack(vecs)
    # ความสอดคล้องกันเอง: ถ้าต่ำมาก อาจมีคนอื่นปนในเฟรมตอนลงทะเบียน
    if len(vecs) > 1:
        sim = new @ new.T
        mean_sim = float((sim.sum() - len(vecs)) / (len(vecs) * (len(vecs) - 1)))
        if mean_sim < 0.4:
            warnings.append(f"ภาพที่ลงทะเบียนไม่ค่อยเหมือนกันเอง (เฉลี่ย {mean_sim:.2f}) อาจมีคนอื่นปน")
    # คล้ายนักเรียนคนอื่น?
    others = db.execute(select(FaceTemplate.student_id, FaceTemplate.embedding).where(
        FaceTemplate.model_version == body.model_version, FaceTemplate.student_id != student_id)).all()
    if others:
        mat = np.stack([np.frombuffer(e, dtype=np.float32) for _, e in others])
        if mat.shape[1] == new.shape[1]:
            best = (new @ mat.T).max(axis=0)
            per_student: dict[int, float] = {}
            for (sid, _), v in zip(others, best):
                per_student[sid] = max(per_student.get(sid, -1.0), float(v))
            for sid, v in sorted(per_student.items(), key=lambda kv: -kv[1])[:3]:
                if v >= SIMILAR_WARN:
                    other = db.get(Student, sid)
                    warnings.append(f"คล้ายนักเรียน {other.student_code if other else sid} (คะแนน {v:.2f})")

    replaced = db.execute(delete(FaceTemplate).where(
        FaceTemplate.student_id == student_id, FaceTemplate.model_version == body.model_version)).rowcount
    for i, v in enumerate(vecs):
        db.add(FaceTemplate(student_id=student_id, embedding=v.astype(np.float32).tobytes(),
                            model_version=body.model_version, source="ENROLL",
                            quality_score=body.quality_scores[i] if body.quality_scores else None))
    audit(db, "FACE_ENROLLED", "student", student_id, user_id=user.id, model=body.model_version,
          count=len(vecs), replaced=replaced, warnings=warnings)
    db.commit()
    return TemplatesOut(student_id=student_id, model_version=body.model_version, stored=len(vecs),
                        replaced=replaced, warnings=warnings)


@router.delete("/admin/students/{student_id}/face-templates", status_code=204)
def delete_templates(student_id: int, db: Session = Depends(get_db), user: User = Admin):
    get_student_or_404(db, student_id)
    n = db.execute(delete(FaceTemplate).where(FaceTemplate.student_id == student_id)).rowcount
    audit(db, "FACE_DELETED", "student", student_id, user_id=user.id, count=n)
    db.commit()


@router.get("/admin/face-enrollment")
def enrollment_overview(db: Session = Depends(get_db), _: User = Admin):
    """ภาพรวม: ใครยินยอมแล้ว ใครลงทะเบียนหน้าแล้ว"""
    students = db.scalars(select(Student).where(Student.active.is_(True)).order_by(Student.student_code)).all()
    consented = set(db.scalars(select(BiometricConsent.student_id).where(BiometricConsent.withdrawn_at.is_(None))))
    counts: dict[int, int] = {}
    for sid in db.scalars(select(FaceTemplate.student_id)):
        counts[sid] = counts.get(sid, 0) + 1
    return [{"student_id": s.id, "student_code": s.student_code, "name": f"{s.first_name} {s.last_name}",
             "consent": s.id in consented, "templates": counts.get(s.id, 0)} for s in students]


# ---------------------------------------------------------------- gallery (เครื่องสแกน)
@router.get("/scanner/gallery")
def gallery(model_version: str, device: Device = Depends(current_device), db: Session = Depends(get_db)):
    consented = select(BiometricConsent.student_id).where(BiometricConsent.withdrawn_at.is_(None))
    rows = db.execute(
        select(Student.id, Student.nickname, Student.first_name, FaceTemplate.embedding)
        .join(FaceTemplate, FaceTemplate.student_id == Student.id)
        .where(Student.active.is_(True), FaceTemplate.model_version == model_version,
               FaceTemplate.revoked_at.is_(None), Student.id.in_(consented))
        .order_by(Student.id, FaceTemplate.id)).all()
    out: dict[int, dict] = {}
    h = hashlib.sha256(model_version.encode())
    for sid, nick, first, emb in rows:
        e = out.setdefault(sid, {"student_id": sid, "display_name": nick or first, "embeddings": []})
        e["embeddings"].append(base64.b64encode(emb).decode())
        h.update(sid.to_bytes(8, "little"))
        h.update(emb)
    return {"model_version": model_version, "revision": h.hexdigest()[:16], "students": list(out.values())}


# ---------------------------------------------------------------- เก็บหน้าจากกล้องประตูเพิ่มเอง
AUTO_MAX = 4             # เก็บเพิ่มได้สูงสุดกี่ภาพต่อคน (เก่าสุดถูกแทน)
AUTO_ANCHOR_MIN = 0.55   # ต้องเหมือนภาพตอนลงทะเบียน (ไม่เทียบกับภาพที่เก็บเพิ่มเอง จึงไม่ค่อย ๆ เพี้ยนไปเป็นคนอื่น)
AUTO_OTHER_GAP = 0.15    # ต้องห่างจากคนอื่นอย่างน้อยเท่านี้
AUTO_DUP_MAX = 0.92      # เหมือนภาพที่มีอยู่แล้วเกินนี้ = ไม่มีข้อมูลใหม่
AUTO_EVERY = timedelta(hours=20)


class AutoUpdateIn(BaseModel):
    student_id: int
    model_version: str = Field(min_length=1, max_length=64)
    embedding: str = Field(max_length=12000)


@router.post("/scanner/face-updates")
def auto_update(body: AutoUpdateIn, device: Device = Depends(current_device), db: Session = Depends(get_db)) -> dict:
    """เครื่องสแกนส่งใบหน้าของคนที่เพิ่งผ่านแบบมั่นใจมาก เซิร์ฟเวอร์ตรวจซ้ำเองก่อนเก็บ"""
    v = _decode(body.embedding)
    s = db.get(Student, body.student_id)
    if s is None or not s.active or _active_consent(db, s.id) is None:
        return {"stored": False, "reason": "NOT_ELIGIBLE"}
    rows = db.scalars(select(FaceTemplate).where(
        FaceTemplate.model_version == body.model_version, FaceTemplate.revoked_at.is_(None))).all()
    mine = [t for t in rows if t.student_id == s.id]
    anchors = [t for t in mine if t.source == "ENROLL"]
    if not anchors:
        return {"stored": False, "reason": "NOT_ENROLLED"}
    if any(len(t.embedding) != v.nbytes for t in anchors):
        raise HTTPException(422, "ขนาด embedding ไม่ตรงกับที่ลงทะเบียน")
    sim = lambda t: float(np.frombuffer(t.embedding, np.float32) @ v)  # noqa: E731
    anchor = max(sim(t) for t in anchors)
    other = max((sim(t) for t in rows if t.student_id != s.id and len(t.embedding) == v.nbytes), default=-1.0)
    if anchor < AUTO_ANCHOR_MIN or anchor - other < AUTO_OTHER_GAP:
        return {"stored": False, "reason": "NOT_CONFIDENT"}
    if max(sim(t) for t in mine) >= AUTO_DUP_MAX:
        return {"stored": False, "reason": "NOTHING_NEW"}
    autos = sorted((t for t in mine if t.source == "AUTO_UPDATE"), key=lambda t: t.created_at)
    if autos and utcnow() - autos[-1].created_at < AUTO_EVERY:
        return {"stored": False, "reason": "TODAY_DONE"}
    for t in autos[:max(0, len(autos) - AUTO_MAX + 1)]:
        db.delete(t)
    db.add(FaceTemplate(student_id=s.id, embedding=v.astype(np.float32).tobytes(), model_version=body.model_version,
                        source="AUTO_UPDATE", quality_score=round(anchor, 4)))
    audit(db, "FACE_AUTO_UPDATE", "student", s.id, device_id=device.id, score=round(anchor, 3))
    db.commit()
    return {"stored": True, "reason": "OK"}
