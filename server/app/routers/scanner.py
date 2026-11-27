"""API สำหรับเครื่องสแกน (Face pipeline / QR) - ยืนยันตัวด้วย X-Device-Token"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import CheckInMethod, Classroom, Device
from ..schemas import CardHolder, CheckInIn, CheckInOut, StudentBrief
from ..security import current_device
from ..services.attendance import CheckInInput, check_in
from ..services.common import local_now

router = APIRouter(prefix="/scanner", tags=["scanner"])


@router.get("/ping")
def ping(device: Device = Depends(current_device)) -> dict:
    """เครื่องสแกนใช้เช็กการเชื่อมต่อ + เทียบนาฬิกา"""
    return {"device": device.name, "server_time": local_now().isoformat()}


@router.post("/checkins", response_model=CheckInOut)
def post_checkin(body: CheckInIn, device: Device = Depends(current_device),
                 db: Session = Depends(get_db)) -> CheckInOut:
    res = check_in(db, device, CheckInInput(**body.model_dump()))
    rec = res.record
    # ไม่ส่งชื่อกลับเมื่อไม่ได้บันทึก (เช่น UNCERTAIN) - จอหน้าประตูต้องไม่แสดงชื่อคนที่ "เดา" ไว้
    show = res.student is not None and res.result != "NOT_RECORDED"
    card = None
    if show and body.method == CheckInMethod.QR:
        s = res.student
        room = db.get(Classroom, s.classroom_id) if s.classroom_id else None
        card = CardHolder(full_name=f"{s.first_name} {s.last_name}", classroom=room.name if room else None,
                          roll_no=s.roll_no)
    return CheckInOut(
        result=res.result, code=res.code, replay=res.replay,
        student=StudentBrief(id=res.student.id, display_name=res.student.display_name) if show else None,
        status=rec.status if rec else None,
        school_date=rec.school_date if rec else None,
        check_in_at=rec.check_in_at if rec else None,
        term_late_count=res.term_late_count, late_absences=res.late_absences, card=card,
    )
