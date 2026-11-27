from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import LeaveRequest, LeaveStatus, Role, Student, User, utcnow
from ..schemas import LeaveIn, LeaveOut
from ..security import current_user, require_roles
from ..services.attendance import apply_approved_leave
from ..services.common import audit
from .deps import ensure_can_access_student, get_student_or_404, scope_classroom

router = APIRouter(prefix="/leaves", tags=["leaves"])


@router.post("", response_model=LeaveOut, status_code=201)
def create_leave(body: LeaveIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    sid = user.student_id if user.role == Role.STUDENT else body.student_id
    if sid is None:
        raise HTTPException(422, "ต้องระบุ student_id")
    ensure_can_access_student(user, get_student_or_404(db, sid))
    lv = LeaveRequest(student_id=sid, start_date=body.start_date, end_date=body.end_date,
                      reason=body.reason, requested_by=user.id)
    db.add(lv)
    db.flush()
    audit(db, "CREATE", "leave_request", lv.id, user_id=user.id)
    db.commit()
    return lv


@router.get("", response_model=list[LeaveOut])
def list_leaves(status: LeaveStatus | None = None, classroom_id: int | None = None,
                db: Session = Depends(get_db), user: User = Depends(current_user)):
    q = select(LeaveRequest).order_by(LeaveRequest.id.desc())
    if user.role == Role.STUDENT:
        q = q.where(LeaveRequest.student_id == user.student_id)
    else:
        cid = scope_classroom(user, classroom_id)
        if cid is not None:
            q = q.join(Student, Student.id == LeaveRequest.student_id).where(Student.classroom_id == cid)
    if status is not None:
        q = q.where(LeaveRequest.status == status)
    return db.scalars(q).all()


def _review(leave_id: int, new_status: LeaveStatus, db: Session, user: User) -> LeaveRequest:
    lv = db.get(LeaveRequest, leave_id)
    if lv is None:
        raise HTTPException(404, "ไม่พบใบลา")
    ensure_can_access_student(user, get_student_or_404(db, lv.student_id))
    if lv.status != LeaveStatus.PENDING:
        raise HTTPException(409, "ใบลานี้พิจารณาแล้ว")
    lv.status, lv.reviewed_by, lv.reviewed_at = new_status, user.id, utcnow()
    changed = apply_approved_leave(db, lv, user) if new_status == LeaveStatus.APPROVED else 0
    audit(db, new_status.value, "leave_request", lv.id, user_id=user.id, absent_converted=changed)
    db.commit()
    return lv


@router.post("/{leave_id}/approve", response_model=LeaveOut)
def approve(leave_id: int, db: Session = Depends(get_db),
            user: User = Depends(require_roles(Role.ADMIN, Role.TEACHER))):
    return _review(leave_id, LeaveStatus.APPROVED, db, user)


@router.post("/{leave_id}/reject", response_model=LeaveOut)
def reject(leave_id: int, db: Session = Depends(get_db),
           user: User = Depends(require_roles(Role.ADMIN, Role.TEACHER))):
    return _review(leave_id, LeaveStatus.REJECTED, db, user)
