"""สำรองและกู้คืนข้อมูล

ใช้ SQLite backup API จึงทำได้ขณะเซิร์ฟเวอร์ทำงาน และได้ข้อมูลที่ยังค้างในไฟล์ -wal ครบ
(copy ไฟล์ facescanner.db เฉย ๆ อาจได้ไฟล์ว่าง)

ในไฟล์ zip มี: facescanner.db และ qr_secret (ถ้าหายต้องพิมพ์บัตรใหม่ทั้งหมด)
จงใจไม่ใส่: jwt_secret (สร้างใหม่ได้) และกุญแจ ca.key (ใครได้ไปปลอมเว็บในเครื่องครูทุกเครื่องได้)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.engine import make_url

from .. import db as dbm
from ..config import settings

EVERY = timedelta(hours=4)
KEEP_ALL_DAYS = 2
KEEP_DAYS = 30
KEEP_MIN = 7  # ไม่ลบจนเหลือน้อยกว่านี้ แม้ไฟล์จะเก่า (เช่น ปิดเทอมไม่ได้เปิดเครื่อง)

_NAME = re.compile(r"^facescanner-(\d{8}-\d{6})\.zip$")
_lock = threading.Lock()
last_error: str | None = None
extra_error: str | None = None


class BackupError(Exception):
    pass


@dataclass(frozen=True)
class BackupFile:
    path: Path
    at: datetime  # เวลาท้องถิ่นของโรงเรียน
    size: int


def backup_dir() -> Path:
    return settings.data_dir / "backup" / "auto"


def _extra_conf() -> Path:
    return settings.data_dir / "backup_dir"


def extra_dir() -> Path | None:
    """ที่เก็บสำเนาที่สอง ตั้งจากเครื่องเซิร์ฟเวอร์เท่านั้น (ไม่ให้ตั้งจากหน้าเว็บ)"""
    p = _extra_conf()
    text = p.read_text(encoding="utf-8").strip() if p.exists() else ""
    return Path(text) if text else None


def set_extra_dir(path: Path | None) -> None:
    if path is None:
        _extra_conf().unlink(missing_ok=True)
    else:
        _extra_conf().write_text(str(path), encoding="utf-8")


def list_backups(d: Path | None = None) -> list[BackupFile]:
    """ใหม่สุดก่อน"""
    d = d or backup_dir()
    out = []
    if d.is_dir():
        for p in d.iterdir():
            m = _NAME.match(p.name)
            if not m:
                continue
            try:
                at = datetime.strptime(m[1], "%Y%m%d-%H%M%S").replace(tzinfo=settings.tz)
            except ValueError:
                continue
            out.append(BackupFile(p, at, p.stat().st_size))
    return sorted(out, key=lambda b: b.at, reverse=True)


def is_due(now: datetime) -> bool:
    got = list_backups()
    # ไฟล์ล่าสุด "อยู่ในอนาคต" = นาฬิกาเครื่องเคยเพี้ยน อย่ารอ
    return not got or not timedelta(0) <= now - got[0].at < EVERY


def to_delete(files: list[BackupFile], now: datetime) -> list[BackupFile]:
    out, seen = [], set()
    for i, b in enumerate(sorted(files, key=lambda b: b.at, reverse=True)):
        age = (now.date() - b.at.date()).days
        newest_of_day = b.at.date() not in seen
        seen.add(b.at.date())
        if i < KEEP_MIN or age < KEEP_ALL_DAYS or (age <= KEEP_DAYS and newest_of_day):
            continue
        out.append(b)
    return out


def _db_path() -> Path:
    url = dbm.engine.url if dbm.engine is not None else make_url(settings.database_url)
    if not url.drivername.startswith("sqlite") or not url.database:
        raise BackupError("สำรองอัตโนมัติรองรับเฉพาะ SQLite ถ้าใช้ PostgreSQL ให้ใช้ pg_dump")
    return Path(url.database)


def _check(db_file: Path) -> dict[str, int]:
    con = sqlite3.connect(db_file)
    try:
        res = con.execute("PRAGMA integrity_check").fetchone()[0]
        if res != "ok":
            raise BackupError(f"ฐานข้อมูลเสียหาย: {res[:200]}")
        con.execute("PRAGMA journal_mode=DELETE")
        return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("users", "students", "attendance_records")}
    except sqlite3.DatabaseError as e:
        raise BackupError(f"ฐานข้อมูลเปิดไม่ได้: {e}") from e
    finally:
        con.close()


def _copy_db(src: Path, dst: Path) -> None:
    if not src.exists():
        raise BackupError(f"ไม่พบฐานข้อมูล {src}")
    a = sqlite3.connect(src, timeout=15)
    b = sqlite3.connect(dst)
    try:
        a.backup(b)
    except sqlite3.DatabaseError as e:
        raise BackupError(f"อ่านฐานข้อมูลไม่ได้: {e}") from e
    finally:
        b.close()
        a.close()


def make_backup(now: datetime | None = None) -> BackupFile:
    """สร้างไฟล์สำรอง ตรวจว่าเปิดได้ แล้วลบของเก่าและคัดลอกไปที่สอง"""
    global last_error, extra_error
    now = now or datetime.now(settings.tz)
    with _lock:
        try:
            final = _write_zip(now)
            for old in to_delete(list_backups(), now):
                old.path.unlink(missing_ok=True)
            last_error = None
        except Exception as e:
            last_error = str(e)
            raise
        # ที่เก็บที่สองเสียบอยู่หรือไม่ ไม่ควรทำให้ไฟล์สำรองหลักล้มเหลว
        try:
            _sync_extra(now)
            extra_error = None
        except OSError as e:
            extra_error = f"คัดลอกไม่สำเร็จ: {e.strerror or e}"
        return BackupFile(final, now.replace(microsecond=0), final.stat().st_size)


def _write_zip(now: datetime) -> Path:
    d = backup_dir()
    d.mkdir(parents=True, exist_ok=True)
    final = d / f"facescanner-{now:%Y%m%d-%H%M%S}.zip"
    part = final.with_suffix(".part")
    with tempfile.TemporaryDirectory(dir=d, prefix="tmp-") as t:
        copy = Path(t) / "facescanner.db"
        _copy_db(_db_path(), copy)
        counts = _check(copy)
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(copy, "facescanner.db")
                qr = settings.data_dir / "qr_secret"
                if qr.exists():
                    z.write(qr, "qr_secret")
                z.writestr("manifest.json", json.dumps({"created_at": now.isoformat(), "rows": counts}))
            with zipfile.ZipFile(part) as z:
                if z.testzip() is not None:
                    raise BackupError("ไฟล์สำรองที่เขียนลงดิสก์เสียหาย")
            os.replace(part, final)
        finally:
            part.unlink(missing_ok=True)
    return final


def _sync_extra(now: datetime) -> None:
    dest = extra_dir()
    if dest is None:
        return
    if not dest.is_dir():  # ไม่สร้างให้เอง: ไดรฟ์หลุดแล้วไปสร้างโฟลเดอร์ผิดที่จะดูเหมือนสำรองสำเร็จ
        raise OSError(f"ไม่พบ {dest} (อาจไม่ได้เสียบไดรฟ์)")
    have = {b.path.name: b.size for b in list_backups(dest)}
    for b in list_backups():
        if have.get(b.path.name) != b.size:
            tmp = dest / (b.path.name + ".part")
            shutil.copyfile(b.path, tmp)
            os.replace(tmp, dest / b.path.name)
    for old in to_delete(list_backups(dest), now):
        old.path.unlink(missing_ok=True)


def restore(zip_path: Path, now: datetime | None = None) -> tuple[Path | None, dict[str, int]]:
    """กู้คืน (ต้องปิดเซิร์ฟเวอร์ก่อน) คืนโฟลเดอร์ที่เก็บของเดิม และจำนวนแถวที่กู้ได้

    ย้าย jwt_secret ออกด้วย: ฐานข้อมูลเก่าจำไม่ได้ว่าใครถูกบังคับออกจากระบบหลังวันสำรอง ทุกคนจึงต้องเข้าระบบใหม่
    """
    now = now or datetime.now(settings.tz)
    data = settings.data_dir
    target = _db_path()
    if target.parent.resolve() != data.resolve() or target.name != "facescanner.db":
        raise BackupError("กู้คืนได้เฉพาะฐานข้อมูลที่อยู่ในโฟลเดอร์ data")
    with tempfile.TemporaryDirectory(dir=data, prefix="restore-") as t:
        tmp = Path(t)
        try:
            with zipfile.ZipFile(zip_path) as z:
                names = set(z.namelist())
                if "facescanner.db" not in names:
                    raise BackupError("ไฟล์นี้ไม่ใช่ไฟล์สำรองของ FaceScanner")
                for n in ("facescanner.db", "qr_secret"):  # อ่านเฉพาะชื่อที่รู้จัก
                    if n in names:
                        (tmp / n).write_bytes(z.read(n))
        except (OSError, zipfile.BadZipFile) as e:
            raise BackupError(f"เปิดไฟล์สำรองไม่ได้: {e}") from e
        counts = _check(tmp / "facescanner.db")
        return _swap_in(tmp, data, now), counts


def _swap_in(tmp: Path, data: Path, now: datetime) -> Path | None:
    moving = [n for n in ("facescanner.db", "facescanner.db-wal", "facescanner.db-shm", "jwt_secret")
              if (data / n).exists()]
    if (tmp / "qr_secret").exists() and (data / "qr_secret").exists():
        moving.append("qr_secret")
    kept = data / "backup" / f"before-restore-{now:%Y%m%d-%H%M%S}" if moving else None
    done: list[str] = []
    try:
        if kept:
            kept.mkdir(parents=True)
            for n in moving:
                os.rename(data / n, kept / n)
                done.append(n)
        for n in ("qr_secret", "facescanner.db"):
            if (tmp / n).exists():
                os.rename(tmp / n, data / n)
    except OSError as e:
        for n in done:
            os.replace(kept / n, data / n)
        if kept and kept.is_dir() and not any(kept.iterdir()):
            kept.rmdir()
        raise BackupError("ไฟล์ถูกเปิดใช้อยู่ ปิดเซิร์ฟเวอร์ก่อนแล้วสั่งใหม่ (ข้อมูลเดิมยังอยู่ครบ)") from e
    return kept
