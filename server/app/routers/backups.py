"""สถานะการสำรองข้อมูล (แอดมิน) ไม่มีปุ่มดาวน์โหลดหรือกู้คืนผ่านเว็บ เพราะไฟล์มีข้อมูลทั้งโรงเรียน"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Role, User
from ..security import require_roles
from ..services import backup
from ..services.common import audit

router = APIRouter(prefix="/admin/backups", tags=["backups"])
Admin = Depends(require_roles(Role.ADMIN))


class BackupStatus(BaseModel):
    count: int
    last_at: datetime | None
    last_size: int | None
    stale: bool  # เลยรอบมานานแล้วยังไม่ได้สำรอง
    error: str | None
    folder: str
    extra_folder: str | None
    extra_last_at: datetime | None
    extra_error: str | None
    every_hours: int
    keep_days: int


def _status() -> BackupStatus:
    got = backup.list_backups()
    extra = backup.extra_dir()
    ex_err, ex_got = backup.extra_error, []
    if extra is not None:
        try:
            if extra.is_dir():
                ex_got = backup.list_backups(extra)
            else:
                ex_err = f"ไม่พบ {extra} (อาจไม่ได้เสียบไดรฟ์)"
        except OSError as e:
            ex_err = str(e.strerror or e)
    now = datetime.now(settings.tz)
    return BackupStatus(
        count=len(got), last_at=got[0].at if got else None, last_size=got[0].size if got else None,
        stale=not got or now - got[0].at > 2 * backup.EVERY, error=backup.last_error,
        folder=str(backup.backup_dir()), extra_folder=str(extra) if extra else None,
        extra_last_at=ex_got[0].at if ex_got else None, extra_error=ex_err if extra else None,
        every_hours=int(backup.EVERY.total_seconds() // 3600), keep_days=backup.KEEP_DAYS)


@router.get("", response_model=BackupStatus)
def status(_: User = Admin):
    return _status()


@router.post("", response_model=BackupStatus, status_code=201)
def backup_now(db: Session = Depends(get_db), user: User = Admin):
    try:
        b = backup.make_backup()
    except (backup.BackupError, OSError) as e:
        raise HTTPException(500, f"สำรองไม่สำเร็จ: {e}") from e
    audit(db, "BACKUP_CREATED", "backup", b.path.name, user_id=user.id)
    db.commit()
    return _status()
