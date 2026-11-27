"""งานเบื้องหลังขณะเซิร์ฟเวอร์เปิดค้าง: ปิดยอดเมื่อข้ามวัน, สำรองข้อมูล, กันเครื่องหลับช่วงเช็กชื่อ"""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
from datetime import date, datetime

from . import db as dbm
from .config import settings
from .services import backup
from .services.attendance import finalize_days
from .services.common import get_config, is_school_day

log = logging.getLogger("facescanner")
TICK_S = 60

_ES_CONTINUOUS, _ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001


def should_stay_awake(now: datetime) -> bool:
    """วันเรียน ตั้งแต่เริ่มรับเช็กชื่อจนถึงเวลาที่ยังนับว่ามาทัน"""
    with dbm.SessionLocal() as db:
        cfg = get_config(db)
        return cfg.check_in_open <= now.time() <= cfg.on_time_until and is_school_day(db, now.date())


def keep_awake(on: bool) -> None:
    """กันเครื่องหลับเองเพราะไม่มีคนใช้ (ไม่แก้การตั้งค่าพลังงาน และกันการปิดฝา/กดปิดเครื่องไม่ได้)

    มีผลกับ thread ที่เรียก จึงต้องเรียกจาก thread ของ Maintenance ที่อยู่ตลอด
    """
    if sys.platform == "win32":
        ok = ctypes.windll.kernel32.SetThreadExecutionState(
            ctypes.c_uint(_ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if on else 0)))
        if not ok:
            raise OSError("SetThreadExecutionState ล้มเหลว")


class Maintenance:
    def __init__(self, today: date) -> None:
        self.day = today  # ปิดยอดก่อนวันนี้แล้ว (ตอนเปิดระบบปิดให้)
        self.awake = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="maintenance", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    def _run(self) -> None:
        while True:
            self.tick(datetime.now(settings.tz))
            if self._stop.wait(TICK_S):
                break

    def tick(self, now: datetime) -> None:
        # งานหนึ่งพังต้องไม่พางานอื่นหยุด
        for job in (self._finalize, self._backup, self._awake):
            try:
                job(now)
            except Exception:
                log.exception("งานเบื้องหลัง %s ล้มเหลว", job.__name__)

    def _finalize(self, now: datetime) -> None:
        if now.date() <= self.day:
            return
        with dbm.SessionLocal() as db:
            finalize_days(db, now.date())
        self.day = now.date()  # ตั้งหลังสำเร็จ ถ้าล้มเหลวรอบหน้าลองใหม่

    def _backup(self, now: datetime) -> None:
        if backup.is_due(now):
            b = backup.make_backup(now)
            log.info("สำรองข้อมูลแล้ว %s", b.path.name)

    def _awake(self, now: datetime) -> None:
        want = should_stay_awake(now)
        if want != self.awake:
            keep_awake(want)
            self.awake = want
