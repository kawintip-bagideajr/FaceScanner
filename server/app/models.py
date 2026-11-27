"""โครงสร้างฐานข้อมูล - ดู docs/walkthrough-face-design.md ข้อ 7 และ 0.8

หลักการ:
- เวลาทั้งหมดเก็บเป็น UTC (UTCDateTime) แปลงเป็นเวลาไทยตอนคำนวณ/แสดงผล
- attendance_records: 1 คน 1 วัน 1 แถว (unique) กันเช็กชื่อซ้ำทุกกรณี
- recognition_events: ทุก event จากเครื่องสแกน (รวมที่ไม่บันทึก) ใช้ตรวจย้อนหลัง/ปรับ threshold
"""
from __future__ import annotations

import enum
from datetime import date, datetime, time, timezone

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    Time,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """เก็บเป็น UTC แบบ naive ในฐานข้อมูล (ใช้ได้ทั้ง SQLite/PostgreSQL) คืนค่าเป็น aware UTC"""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):  # noqa: ANN001
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("ต้องใช้ datetime ที่มี timezone")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):  # noqa: ANN001
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc)


def _enum(e: type[enum.Enum]) -> Enum:
    return Enum(e, native_enum=False, length=20, validate_strings=True)


class Role(str, enum.Enum):
    ADMIN = "ADMIN"
    TEACHER = "TEACHER"
    STUDENT = "STUDENT"


class AttendanceStatus(str, enum.Enum):
    PRESENT = "PRESENT"
    LATE = "LATE"
    ABSENT = "ABSENT"
    LEAVE = "LEAVE"


class CheckInMethod(str, enum.Enum):
    FACE = "FACE"
    QR = "QR"
    MANUAL = "MANUAL"   # ครู/แอดมินบันทึกเอง
    SYSTEM = "SYSTEM"   # ระบบสร้างตอนปิดยอดวัน (ABSENT/LEAVE)


class Decision(str, enum.Enum):
    ACCEPT = "ACCEPT"
    UNCERTAIN = "UNCERTAIN"
    SPOOF_SUSPECT = "SPOOF_SUSPECT"


class LeaveStatus(str, enum.Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class Base(DeclarativeBase):
    pass


class Classroom(Base):
    __tablename__ = "classrooms"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(32), unique=True)  # เช่น "ม.4/1"
    grade: Mapped[int | None] = mapped_column(Integer)


class Student(Base):
    __tablename__ = "students"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_code: Mapped[str] = mapped_column(String(32), unique=True)
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    nickname: Mapped[str | None] = mapped_column(String(50))
    classroom_id: Mapped[int | None] = mapped_column(ForeignKey("classrooms.id"))
    roll_no: Mapped[int | None] = mapped_column(Integer)  # เลขที่ในห้อง
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    enrolled_on: Mapped[date | None] = mapped_column(Date)  # ไม่นับขาดก่อนวันนี้
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    classroom: Mapped[Classroom | None] = relationship()

    @property
    def display_name(self) -> str:
        """ชื่อที่แสดงบนจอหน้าประตู - ไม่แสดงชื่อเต็ม/รหัส"""
        return self.nickname or self.first_name


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(_enum(Role))
    display_name: Mapped[str] = mapped_column(String(120))
    student_id: Mapped[int | None] = mapped_column(ForeignKey("students.id"), unique=True)
    classroom_id: Mapped[int | None] = mapped_column(ForeignKey("classrooms.id"))  # ครูประจำชั้น
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Term(Base):
    """ภาคเรียน - การนับ 'สาย 3 = ขาด 1' รีเซ็ตทุกภาคเรียน"""

    __tablename__ = "terms"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(32), unique=True)  # เช่น "2/2569"
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)


class CalendarException(Base):
    """ยกเว้นจากกฎปกติ (จันทร์-ศุกร์ในภาคเรียน = วันเรียน) เช่น วันหยุดนักขัตฤกษ์ หรือเรียนชดเชยวันเสาร์"""

    __tablename__ = "calendar_exceptions"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    is_school_day: Mapped[bool] = mapped_column(Boolean)
    note: Mapped[str | None] = mapped_column(String(200))


class AttendanceConfig(Base):
    """ค่าตั้งเวลา (มีแถวเดียว id=1)"""

    __tablename__ = "attendance_config"
    id: Mapped[int] = mapped_column(primary_key=True)
    check_in_open: Mapped[time] = mapped_column(Time, default=time(6, 0))
    # ถึงนาทีนี้ (รวม) = PRESENT, หลังจากนั้น = LATE  -> 08:20:59 ยังปกติ, 08:21:00 สาย
    on_time_until: Mapped[time] = mapped_column(Time, default=time(8, 20))
    late_per_absence: Mapped[int] = mapped_column(Integer, default=3)


class Device(Base):
    __tablename__ = "devices"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AttendanceRecord(Base):
    __tablename__ = "attendance_records"
    __table_args__ = (UniqueConstraint("student_id", "school_date", name="uq_attendance_student_day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    school_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[AttendanceStatus] = mapped_column(_enum(AttendanceStatus))
    method: Mapped[CheckInMethod] = mapped_column(_enum(CheckInMethod))
    check_in_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"))
    confidence: Mapped[float | None] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    student: Mapped[Student] = relationship()


class RecognitionEvent(Base):
    __tablename__ = "recognition_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"))
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    method: Mapped[CheckInMethod] = mapped_column(_enum(CheckInMethod))
    decision: Mapped[Decision] = mapped_column(_enum(Decision))
    student_id: Mapped[int | None] = mapped_column(ForeignKey("students.id"))
    top1_score: Mapped[float | None] = mapped_column(Float)
    top2_score: Mapped[float | None] = mapped_column(Float)
    frames_used: Mapped[int | None] = mapped_column(Integer)
    liveness_score: Mapped[float | None] = mapped_column(Float)
    result_code: Mapped[str] = mapped_column(String(32), default="PENDING")
    attendance_record_id: Mapped[int | None] = mapped_column(ForeignKey("attendance_records.id"))


class LeaveRequest(Base):
    __tablename__ = "leave_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[LeaveStatus] = mapped_column(_enum(LeaveStatus), default=LeaveStatus.PENDING)
    requested_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class DayClosure(Base):
    """วันที่ปิดยอดแล้ว (สร้าง ABSENT/LEAVE ให้คนที่ไม่มีบันทึก)"""

    __tablename__ = "day_closures"
    school_date: Mapped[date] = mapped_column(Date, primary_key=True)
    closed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    absent_created: Mapped[int] = mapped_column(Integer, default=0)
    leave_created: Mapped[int] = mapped_column(Integer, default=0)
    # True = วันนั้นไม่มีการเช็กชื่อเลย (น่าจะเพราะระบบไม่ได้เปิด) -> ไม่สร้าง ABSENT รอแอดมินตัดสินใจ
    skipped: Mapped[bool] = mapped_column(Boolean, default=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    actor_device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"))
    action: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[str | None] = mapped_column(Text)  # JSON


class BiometricConsent(Base):
    __tablename__ = "biometric_consents"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    granted_by: Mapped[str] = mapped_column(String(20))  # GUARDIAN / STUDENT
    granted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    withdrawn_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    document_ref: Mapped[str | None] = mapped_column(String(200))


class FaceTemplate(Base):
    """embedding เท่านั้น ไม่เก็บรูป - ผูกรุ่นโมเดลเพราะต่างรุ่นเทียบกันไม่ได้"""

    __tablename__ = "face_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    embedding: Mapped[bytes] = mapped_column(LargeBinary)
    model_version: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(20), default="ENROLL")  # ENROLL / AUTO_UPDATE
    quality_score: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ClassroomMove(Base):
    """ประวัติย้ายห้อง/เลื่อนชั้น - ใบหน้าผูกกับ student_id จึงไม่ต้องลงทะเบียนใหม่

    kind: PROMOTE (เลื่อนชั้นทั้งโรงเรียน), GRADUATE (จบ -> ปิดใช้งาน), TRANSFER (ย้ายห้องรายคน)
    batch_id: การเลื่อนชั้นครั้งเดียวกันใช้ id เดียวกัน -> ยกเลิกทั้งชุดได้
    """

    __tablename__ = "classroom_moves"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    from_classroom_id: Mapped[int | None] = mapped_column(ForeignKey("classrooms.id"))
    to_classroom_id: Mapped[int | None] = mapped_column(ForeignKey("classrooms.id"))
    from_roll_no: Mapped[int | None] = mapped_column(Integer)
    to_roll_no: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))
    batch_id: Mapped[str | None] = mapped_column(String(36), index=True)
    moved_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    moved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    undone_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class QrCard(Base):
    """บัตร QR ของนักเรียน (ใช้ที่จุดเช็กชื่อสำรองข้างประตู)

    รหัสบนบัตรลงลายมือชื่อด้วยกุญแจลับของเซิร์ฟเวอร์ (HMAC) ปลอมไม่ได้
    version เพิ่มเมื่อออกบัตรใหม่ (บัตรหาย/ถูกเอาไปให้คนอื่นใช้) บัตรรุ่นเก่าใช้ไม่ได้ทันที
    """

    __tablename__ = "qr_cards"
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    issued_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    issued_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class UserCredential(Base):
    """รุ่นของการเข้าระบบ: เพิ่มทุกครั้งที่เปลี่ยนรหัสผ่านหรือปิดบัญชี token ที่ออกด้วยรุ่นเก่าใช้ไม่ได้ทันที"""

    __tablename__ = "user_credentials"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    generation: Mapped[int] = mapped_column(Integer, default=0)
    changed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class DownloadLog(Base):
    """ใครโหลดไฟล์อะไร เมื่อไหร่ จากเครื่องไหน (ไม่มี API ให้แก้หรือลบ)

    เก็บชื่อผู้ใช้ ณ ตอนโหลดไว้ในแถว ประวัติจึงไม่เปลี่ยนตามเมื่อแก้ชื่อบัญชีภายหลัง
    """

    __tablename__ = "download_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    username: Mapped[str] = mapped_column(String(64))
    display_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(32))  # DAILY / TERM_SUMMARY
    filename: Mapped[str] = mapped_column(String(200))
    row_count: Mapped[int] = mapped_column(Integer)
    ip: Mapped[str] = mapped_column(String(64))
    hostname: Mapped[str | None] = mapped_column(String(120))  # หาทีหลังจาก IP อาจหาไม่ได้
    user_agent: Mapped[str | None] = mapped_column(String(300))
