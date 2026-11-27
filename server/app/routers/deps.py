from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from ..models import Role, Student, User


def get_student_or_404(db: Session, student_id: int) -> Student:
    s = db.get(Student, student_id)
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ไม่พบนักเรียน")
    return s


def ensure_can_access_student(user: User, student: Student) -> None:
    """ADMIN: ทุกคน, TEACHER: เฉพาะห้องที่ประจำชั้น, STUDENT: เฉพาะตัวเอง"""
    if user.role == Role.ADMIN:
        return
    if user.role == Role.TEACHER and user.classroom_id is not None and student.classroom_id == user.classroom_id:
        return
    if user.role == Role.STUDENT and user.student_id == student.id:
        return
    raise HTTPException(status.HTTP_403_FORBIDDEN, "ไม่มีสิทธิ์เข้าถึงข้อมูลนักเรียนคนนี้")


def scope_classroom(user: User, classroom_id: int | None) -> int | None:
    """ครูดูได้เฉพาะห้องตัวเอง - คืน classroom_id ที่ใช้กรองจริง"""
    if user.role == Role.ADMIN:
        return classroom_id
    if user.role == Role.TEACHER:
        if user.classroom_id is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "ยังไม่ได้กำหนดห้องประจำชั้น")
        if classroom_id is not None and classroom_id != user.classroom_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "ดูได้เฉพาะห้องประจำชั้นของตัวเอง")
        return user.classroom_id
    raise HTTPException(status.HTTP_403_FORBIDDEN, "ไม่มีสิทธิ์เข้าถึง")
