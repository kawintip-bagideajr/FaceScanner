"""ค่าตั้งค่าระบบ อ่านจาก environment variables (ขึ้นต้นด้วย FS_)"""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

SERVER_DIR = Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    data_dir: Path
    database_url: str
    jwt_secret: str
    jwt_ttl_minutes: int
    tz: ZoneInfo
    # เวลาเครื่องสแกนล้ำหน้าเซิร์ฟเวอร์ได้ไม่เกินกี่วินาที
    max_clock_skew_s: int
    # event จากคิวออฟไลน์เก่าได้ไม่เกินกี่วัน
    max_event_age_days: int
    finalize_on_startup: bool
    # งานเบื้องหลัง: ปิดยอดข้ามวัน, สำรองข้อมูล, กันเครื่องหลับ
    maintenance: bool


def _jwt_secret(data_dir: Path) -> str:
    env = os.getenv("FS_JWT_SECRET")
    if env:
        return env
    p = data_dir / "jwt_secret"
    if not p.exists():
        p.write_text(secrets.token_urlsafe(48), encoding="utf-8")
    return p.read_text(encoding="utf-8").strip()


def load_settings() -> Settings:
    data_dir = Path(os.getenv("FS_DATA_DIR", SERVER_DIR / "data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        data_dir=data_dir,
        database_url=os.getenv("FS_DATABASE_URL", f"sqlite:///{(data_dir / 'facescanner.db').as_posix()}"),
        jwt_secret=_jwt_secret(data_dir),
        jwt_ttl_minutes=int(os.getenv("FS_JWT_TTL_MIN", "480")),
        tz=ZoneInfo(os.getenv("FS_TIMEZONE", "Asia/Bangkok")),
        max_clock_skew_s=int(os.getenv("FS_MAX_CLOCK_SKEW_S", "120")),
        max_event_age_days=int(os.getenv("FS_MAX_EVENT_AGE_DAYS", "14")),
        finalize_on_startup=os.getenv("FS_FINALIZE_ON_STARTUP", "1") == "1",
        maintenance=os.getenv("FS_MAINTENANCE", "1") == "1",
    )


settings = load_settings()
