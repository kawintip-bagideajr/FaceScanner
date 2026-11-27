from __future__ import annotations

from datetime import date, datetime, time
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .models import AttendanceStatus, CheckInMethod, Decision, LeaveStatus, Role


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- auth
class LoginIn(BaseModel):
    username: str
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: Role
    display_name: str


# ---------------------------------------------------------------- scanner
class CheckInIn(BaseModel):
    idempotency_key: str = Field(min_length=8, max_length=64,
                                 description="เครื่องสแกนสร้างเอง (เช่น UUID) ส่งซ้ำได้โดยไม่บันทึกซ้ำ")
    method: Literal[CheckInMethod.FACE, CheckInMethod.QR]
    occurred_at: AwareDatetime = Field(description="เวลาที่เห็นนักเรียนจริง (ต้องมี timezone)")
    decision: Decision = Decision.ACCEPT
    student_id: int | None = None
    top1_score: float | None = None
    top2_score: float | None = None
    frames_used: int | None = None
    liveness_score: float | None = None
    qr_token: str | None = Field(default=None, max_length=64, description="รหัสที่อ่านจากบัตร QR (method=QR)")


class StudentBrief(ORM):
    id: int
    display_name: str


class CardHolder(BaseModel):
    full_name: str
    classroom: str | None
    roll_no: int | None


class CheckInOut(BaseModel):
    result: str
    code: str
    replay: bool
    student: StudentBrief | None = None
    status: AttendanceStatus | None = None
    school_date: date | None = None
    check_in_at: datetime | None = None
    term_late_count: int | None = None
    late_absences: int | None = None
    card: CardHolder | None = Field(default=None, description="method=QR: ชื่อเต็มและห้อง ให้เจ้าหน้าที่เทียบกับคนที่ถือบัตร")


# ---------------------------------------------------------------- admin
def grade_from_name(name: str) -> int | None:
    """'ม.4/1', 'ม 4/2', 'M4/1' -> 4  (มัธยม 1-6)"""
    import re

    m = re.search(r"(?:ม|m)\s*\.?\s*([1-6])(?!\d)", name.strip(), re.IGNORECASE)
    return int(m.group(1)) if m else None


class ClassroomIn(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    grade: int | None = Field(default=None, ge=1, le=6, description="ไม่ใส่ = อ่านจากชื่อห้อง เช่น ม.4/1 -> 4")

    @model_validator(mode="after")
    def _grade(self) -> ClassroomIn:
        if self.grade is None:
            self.grade = grade_from_name(self.name)
        return self


class ClassroomOut(ORM):
    id: int
    name: str
    grade: int | None


class StudentIn(BaseModel):
    student_code: str = Field(min_length=1, max_length=32)
    first_name: str
    last_name: str
    nickname: str | None = None
    classroom_id: int | None = None
    roll_no: int | None = Field(default=None, ge=1, le=99, description="เลขที่ในห้อง")
    enrolled_on: date | None = None


class StudentPatch(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    nickname: str | None = None
    classroom_id: int | None = None
    roll_no: int | None = Field(default=None, ge=1, le=99)
    active: bool | None = None


class StudentOut(ORM):
    id: int
    student_code: str
    first_name: str
    last_name: str
    nickname: str | None
    classroom_id: int | None
    roll_no: int | None
    active: bool
    enrolled_on: date | None


class StudentImportIn(BaseModel):
    csv: str = Field(description="หัวคอลัมน์: student_code,first_name,last_name,nickname,classroom,roll_no "
                                 "(หรือภาษาไทย: รหัสนักเรียน,ชื่อ,นามสกุล,ชื่อเล่น,ห้อง,เลขที่)")
    enrolled_on: date | None = None
    dry_run: bool = Field(default=False, description="ตรวจไฟล์อย่างเดียว ไม่บันทึก")


class ImportResult(BaseModel):
    created: int
    updated: int
    classrooms_created: int
    errors: list[str]
    dry_run: bool = False
    new_classrooms: list[str] = []


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    password: str = Field(max_length=128)
    role: Role
    display_name: str
    student_id: int | None = None
    classroom_id: int | None = None

    @model_validator(mode="after")
    def _check(self) -> UserIn:
        if self.role == Role.STUDENT and self.student_id is None:
            raise ValueError("บัญชีนักเรียนต้องระบุ student_id")
        return self


class UserPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    classroom_id: int | None = None
    clear_classroom: bool = False
    active: bool | None = None


class PasswordIn(BaseModel):
    password: str = Field(max_length=128)


class PasswordOut(BaseModel):
    access_token: str | None = Field(default=None, description="เปลี่ยนรหัสของตัวเอง: token ใหม่ (token เดิมใช้ไม่ได้แล้ว)")


class UserOut(ORM):
    id: int
    username: str
    role: Role
    display_name: str
    student_id: int | None
    classroom_id: int | None
    active: bool


class TermIn(BaseModel):
    name: str
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def _check(self) -> TermIn:
        if self.end_date < self.start_date:
            raise ValueError("end_date ต้องไม่ก่อน start_date")
        return self


class TermOut(ORM):
    id: int
    name: str
    start_date: date
    end_date: date


class CalendarExceptionIn(BaseModel):
    is_school_day: bool
    note: str | None = None


class CalendarExceptionOut(ORM):
    day: date
    is_school_day: bool
    note: str | None


class ConfigIO(ORM):
    check_in_open: time
    on_time_until: time
    late_per_absence: int = Field(ge=1)


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class DeviceOut(ORM):
    id: int
    name: str
    active: bool
    last_seen_at: datetime | None


class DeviceCreatedOut(DeviceOut):
    token: str = Field(description="แสดงครั้งเดียว เก็บไว้ในเครื่องสแกน")


class ClosureOut(ORM):
    school_date: date
    absent_created: int
    leave_created: int
    skipped: bool


# ---------------------------------------------------------------- attendance
class ManualIn(BaseModel):
    status: AttendanceStatus
    note: str | None = Field(default=None, max_length=255)


class AttendanceOut(ORM):
    id: int
    student_id: int
    school_date: date
    status: AttendanceStatus
    method: CheckInMethod
    check_in_at: datetime | None
    note: str | None


class DailyRow(BaseModel):
    student_id: int
    student_code: str
    name: str
    classroom: str | None
    grade: int | None
    roll_no: int | None
    status: str  # AttendanceStatus หรือ NOT_YET / NO_RECORD
    method: CheckInMethod | None
    check_in_at: datetime | None


class TermSummaryRow(BaseModel):
    student_id: int
    student_code: str
    name: str
    classroom: str | None
    grade: int | None
    roll_no: int | None
    present: int
    late: int
    absent: int
    leave: int
    late_as_absent: int
    total_absent: int


# ---------------------------------------------------------------- leave
class LeaveIn(BaseModel):
    student_id: int | None = None  # นักเรียนยื่นเองไม่ต้องใส่
    start_date: date
    end_date: date
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _check(self) -> LeaveIn:
        if self.end_date < self.start_date:
            raise ValueError("end_date ต้องไม่ก่อน start_date")
        return self


class LeaveOut(ORM):
    id: int
    student_id: int
    start_date: date
    end_date: date
    reason: str
    status: LeaveStatus
    reviewed_at: datetime | None
