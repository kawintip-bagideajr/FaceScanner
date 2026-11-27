"""คำสั่งดูแลระบบ

  python -m app.cli create-admin --username admin
  python -m app.cli create-device --name gate-1
  python -m app.cli seed-demo        (ข้อมูลทดสอบ - ห้ามใช้บนเครื่องจริง)
  python -m app.cli make-cert        (ใบรับรอง https ของโรงเรียน สั่งใหม่ได้ถ้า IP เครื่องเปลี่ยน)
  python -m app.cli reset-data       (ล้างข้อมูลทั้งหมด เริ่มใหม่ ย้ายของเดิมไปเก็บใน data/backup ก่อน)
  python -m app.cli backup           (สำรองเดี๋ยวนี้ ทำได้ขณะเซิร์ฟเวอร์เปิด)
  python -m app.cli backup-to <โฟลเดอร์>   (เก็บสำเนาที่สองบน USB หรือไดรฟ์อื่น ใส่ off เพื่อเลิก)
  python -m app.cli restore <ไฟล์.zip>     (กู้คืน ต้องปิดเซิร์ฟเวอร์ก่อน)
"""
from __future__ import annotations

import argparse
import getpass
import sys
from datetime import date, timedelta

from sqlalchemy import select

from . import db as dbm
from .models import Classroom, Device, Role, Student, Term, User
from .security import hash_device_token, hash_password, new_device_token
from .services.common import get_config, local_today


def _session():
    dbm.init_engine()
    dbm.create_schema()
    return dbm.SessionLocal()


def create_admin(username: str, display_name: str) -> None:
    with _session() as db:
        if db.scalar(select(User).where(User.username == username)):
            sys.exit(f"[x] มีผู้ใช้ {username} แล้ว")
        from .security import password_problem

        pw = getpass.getpass("รหัสผ่าน (อย่างน้อย 10 ตัว ผสมตัวอักษรกับตัวเลขหรือสัญลักษณ์): ")
        if problem := password_problem(pw, username, display_name):
            sys.exit(f"[x] {problem}")
        if pw != getpass.getpass("ยืนยันรหัสผ่าน: "):
            sys.exit("[x] รหัสผ่านไม่ตรงกัน")
        db.add(User(username=username, password_hash=hash_password(pw), role=Role.ADMIN,
                    display_name=display_name))
        db.commit()
        print(f"[OK] สร้างผู้ดูแล {username}")


def reset_data(yes: bool) -> None:
    """ย้ายฐานข้อมูลและกุญแจลับไปเก็บใน data/backup/<เวลา> แล้วเริ่มระบบว่าง (ต้องปิดเซิร์ฟเวอร์ก่อน)

    เปลี่ยนกุญแจ jwt ด้วย: กันคนที่ยังเข้าระบบค้างไว้จากข้อมูลชุดเก่าใช้ต่อได้กับบัญชีใหม่ที่ได้เลข id เดียวกัน
    """
    import shutil
    from datetime import datetime

    from .config import settings

    d = settings.data_dir
    names = ["facescanner.db", "facescanner.db-wal", "facescanner.db-shm", "qr_secret", "jwt_secret"]
    found = [n for n in names if (d / n).exists()]
    if not found:
        print("[i] ไม่มีข้อมูลเดิม ระบบว่างอยู่แล้ว")
        return
    if not yes:
        print("จะล้างข้อมูลทั้งหมด: นักเรียน ผู้ใช้ ประวัติการมาเรียน ใบหน้า และบัตร QR (บัตรที่พิมพ์ไปแล้วจะใช้ไม่ได้)")
        print(f"ของเดิมจะถูกย้ายไปเก็บใน {d / 'backup'}")
        if input("พิมพ์ RESET เพื่อยืนยัน: ").strip() != "RESET":
            sys.exit("[x] ยกเลิก")
    dest = d / "backup" / f"before-reset-{datetime.now():%Y%m%d-%H%M%S}"
    dest.mkdir(parents=True)
    try:
        for n in found:
            shutil.move(str(d / n), str(dest / n))
    except PermissionError:
        for n in found:  # ย้ายกลับ ไม่ให้ข้อมูลค้างครึ่ง ๆ
            if (dest / n).exists() and not (d / n).exists():
                shutil.move(str(dest / n), str(d / n))
        sys.exit("[x] ไฟล์ถูกเปิดใช้อยู่ ปิดเซิร์ฟเวอร์ก่อนแล้วสั่งใหม่")
    print(f"[OK] ย้ายข้อมูลเดิมไปที่ {dest}")
    print("     เปิดเซิร์ฟเวอร์ แล้วเข้า http://localhost:8000 จากเครื่องนี้ เพื่อสร้างบัญชีผู้ดูแลคนแรก")


def make_cert(hosts: list[str]) -> None:
    from .config import settings
    from .tls import make_certs

    r = make_certs(settings.data_dir, hosts)
    print(f"[OK] สร้างใบรับรองแล้ว ใช้ได้ถึง {r['expires']} (เก็บที่ {r['dir']})")
    print("     ใช้ได้กับชื่อและ IP เหล่านี้: " + ", ".join(r["hosts"]))
    if r["new_ca"]:
        print("     สร้างผู้ออกใบรับรองของโรงเรียนใหม่ (ca.crt) -> ต้องติดตั้งในเครื่องครูทุกเครื่อง ดูขั้นตอนใน README")
    else:
        print("     ใช้ผู้ออกใบรับรองเดิม เครื่องครูที่ติดตั้งไว้แล้วไม่ต้องทำอะไรเพิ่ม")
    print("     เปิดเซิร์ฟเวอร์ใหม่ด้วย  python -m app.serve")


def backup_now() -> None:
    from .services import backup

    dbm.init_engine()
    try:
        b = backup.make_backup()
    except (backup.BackupError, OSError) as e:
        sys.exit(f"[x] สำรองไม่สำเร็จ: {e}")
    print(f"[OK] {b.path} ({b.size / 1024:.0f} KB)")
    if backup.extra_error:
        sys.exit(f"[!] สำเนาที่สอง: {backup.extra_error}")
    if backup.extra_dir() is None:
        print("[!] ยังไม่มีสำเนานอกเครื่อง ถ้าดิสก์เสียไฟล์สำรองจะหายไปด้วย ตั้งด้วย  backup-to <โฟลเดอร์>")


def backup_to(folder: str) -> None:
    from pathlib import Path

    from .config import settings
    from .services import backup

    if folder.lower() == "off":
        backup.set_extra_dir(None)
        print("[OK] เลิกเก็บสำเนาที่สอง (ไฟล์ที่คัดลอกไปแล้วไม่ถูกลบ)")
        return
    p = Path(folder).resolve()
    if p.is_relative_to(settings.data_dir.resolve()):
        sys.exit("[x] ต้องเป็นโฟลเดอร์นอก data")
    if not p.is_dir():
        sys.exit(f"[x] ไม่พบโฟลเดอร์ {p} สร้างโฟลเดอร์ก่อนแล้วสั่งใหม่")
    backup.set_extra_dir(p)
    print(f"[OK] จะคัดลอกไฟล์สำรองไปที่ {p} ทุกครั้งที่สำรอง")
    if p.drive.lower() == settings.data_dir.resolve().drive.lower():
        print("[!] อยู่ไดรฟ์เดียวกับข้อมูลหลัก ถ้าดิสก์เสียจะหายทั้งคู่ ควรใช้ USB หรือไดรฟ์อื่น")
    print("[!] ไฟล์มีข้อมูลนักเรียนและใบหน้าทั้งโรงเรียน และไม่ได้เข้ารหัส เก็บ USB ให้ปลอดภัยหรือเปิด BitLocker To Go")
    backup_now()


def restore_backup(path: str, yes: bool) -> None:
    from pathlib import Path

    from .services import backup
    from .services.common import audit

    if not yes:
        print(f"จะแทนที่ข้อมูลปัจจุบันทั้งหมดด้วย {path} (ของเดิมย้ายไปเก็บใน data/backup)")
        print("สิ่งที่ทำหลังวันสำรองจะย้อนกลับ เช่น บัญชีที่ปิด, รหัสผ่านที่เปลี่ยน, เครื่องสแกนที่ปิดใช้งาน,")
        print("บัตร QR ที่ยกเลิก และใบหน้าที่ลบหรือถอนความยินยอม ต้องตรวจและทำซ้ำหลังกู้คืน")
        if input("พิมพ์ RESTORE เพื่อยืนยัน: ").strip() != "RESTORE":
            sys.exit("[x] ยกเลิก")
    try:
        kept, counts = backup.restore(Path(path))
    except backup.BackupError as e:
        sys.exit(f"[x] {e}")
    with _session() as db:  # เพิ่มตารางใหม่ให้ไฟล์สำรองรุ่นเก่า
        audit(db, "DATA_RESTORED", "backup", Path(path).name)
        db.commit()
    print(f"[OK] กู้คืนแล้ว: นักเรียน {counts['students']} คน บัญชี {counts['users']} บัญชี "
          f"บันทึกเวลา {counts['attendance_records']} แถว")
    if kept:
        print(f"     ข้อมูลก่อนกู้คืนอยู่ที่ {kept}")
    print("     ทุกคนต้องเข้าระบบใหม่")


def create_device(name: str) -> None:
    with _session() as db:
        token = new_device_token()
        db.add(Device(name=name, token_hash=hash_device_token(token)))
        db.commit()
        print(f"[OK] เครื่อง {name}\n     X-Device-Token: {token}\n     (แสดงครั้งเดียว - เก็บไว้ในการตั้งค่าเครื่องสแกน)")


def _demo_history(db, dev: Device, days_back: int) -> None:
    """สุ่มประวัติเข้าเรียนย้อนหลัง + วันนี้ (เพื่อดูหน้าเว็บ)"""
    import random
    from datetime import datetime, time as dtime

    from .models import AttendanceRecord, AttendanceStatus, BiometricConsent, CheckInMethod, LeaveRequest
    from .services.attendance import close_day
    from .services.common import local_now, school_days
    from .config import settings

    rnd = random.Random(42)
    students = db.scalars(select(Student)).all()
    admin = db.scalar(select(User).where(User.role == Role.ADMIN))
    today = local_today()
    habit = {s.id: rnd.choice([0.02, 0.05, 0.1, 0.25]) for s in students}  # บางคนสายบ่อย

    def rec(s, d, minutes_after_six, method=CheckInMethod.FACE):
        at = datetime.combine(d, dtime(6, 0), tzinfo=settings.tz) + timedelta(minutes=minutes_after_six)
        st = AttendanceStatus.PRESENT if at.time() < dtime(8, 21) else AttendanceStatus.LATE
        db.add(AttendanceRecord(student_id=s.id, school_date=d, status=st, method=method, check_in_at=at,
                                device_id=dev.id, confidence=round(rnd.uniform(0.5, 0.75), 3)))

    for d in school_days(db, today - timedelta(days=days_back), today - timedelta(days=1)):
        for s in students:
            r = rnd.random()
            if r < 0.06:
                continue  # ขาด -> ปิดยอดจะใส่ให้
            if r < 0.06 + habit[s.id]:
                rec(s, d, rnd.randint(141, 200))  # 08:21-09:20
            else:
                rec(s, d, rnd.randint(40, 139), CheckInMethod.QR if rnd.random() < 0.1 else CheckInMethod.FACE)
        db.flush()
        close_day(db, d, force=True)
        db.commit()

    now = local_now()
    mins_now = (now.hour - 6) * 60 + now.minute
    if mins_now > 0 and today.weekday() < 5:
        for s in students:
            if rnd.random() < 0.7:
                rec(s, today, min(mins_now, rnd.randint(40, 200)))
    for s in students[:20]:
        db.add(BiometricConsent(student_id=s.id, granted_by="GUARDIAN", document_ref="DEMO"))
    db.add(LeaveRequest(student_id=students[12].id, start_date=today, end_date=today + timedelta(days=1),
                        reason="ป่วย ไข้หวัด", requested_by=admin.id))
    db.add(LeaveRequest(student_id=students[13].id, start_date=today + timedelta(days=3),
                        end_date=today + timedelta(days=3), reason="ไปงานศพญาติ", requested_by=admin.id))
    db.commit()
    print(f"[OK] ประวัติย้อนหลัง {days_back} วัน + ใบลารออนุมัติ 2 ใบ")


def seed_demo(history: int = 0) -> None:
    with _session() as db:
        if db.scalar(select(Student)):
            sys.exit("[x] มีข้อมูลนักเรียนแล้ว - seed-demo ใช้กับฐานข้อมูลว่างเท่านั้น")
        get_config(db)
        today = local_today()
        db.add(Term(name="DEMO", start_date=today - timedelta(days=30), end_date=today + timedelta(days=90)))
        rooms = [Classroom(name=f"ม.{g}/1", grade=g) for g in range(1, 7)]
        db.add_all(rooms)
        db.flush()
        for i in range(1, 31):
            room = rooms[(i - 1) // 5]  # ห้องละ 5 คน
            db.add(Student(student_code=f"{room.grade}{i:04d}", first_name=f"นักเรียน{i}", last_name="ทดสอบ",
                           nickname=f"เด็ก{i}", classroom_id=room.id, roll_no=(i - 1) % 5 + 1, enrolled_on=today))
        for u, role, room in (("admin", Role.ADMIN, None), ("teacher4", Role.TEACHER, rooms[3])):
            db.add(User(username=u, password_hash=hash_password("demo1234"), role=role,
                        display_name=u, classroom_id=room.id if room else None))
        token = new_device_token()
        dev = Device(name="demo-gate", token_hash=hash_device_token(token))
        db.add(dev)
        db.commit()
        if history:
            _demo_history(db, dev, history)
        print("[OK] ข้อมูลทดสอบ: นักเรียน 30 คน, ม.1-ม.6 ชั้นละ 1 ห้อง, admin/teacher4 (ครู ม.4/1) รหัส demo1234")
        print(f"     X-Device-Token (demo-gate): {token}")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # console Windows (cp1252) พิมพ์ภาษาไทยไม่ได้
    ap = argparse.ArgumentParser(prog="python -m app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("create-admin")
    a.add_argument("--username", required=True)
    a.add_argument("--display-name", default="ผู้ดูแลระบบ")
    d = sub.add_parser("create-device")
    d.add_argument("--name", required=True)
    mc = sub.add_parser("make-cert", help="สร้างใบรับรอง https")
    mc.add_argument("--host", action="append", default=[], help="ชื่อหรือ IP เพิ่มเติม (ใส่ซ้ำได้)")
    r = sub.add_parser("reset-data", help="ล้างข้อมูลทั้งหมด (สำรองไว้ใน data/backup)")
    r.add_argument("--yes", action="store_true", help="ไม่ต้องถามยืนยัน")
    sub.add_parser("backup", help="สำรองข้อมูลเดี๋ยวนี้")
    bt = sub.add_parser("backup-to", help="ตั้งที่เก็บสำเนาที่สอง")
    bt.add_argument("folder", help="โฟลเดอร์ที่มีอยู่แล้ว หรือ off")
    rs = sub.add_parser("restore", help="กู้คืนจากไฟล์สำรอง (ปิดเซิร์ฟเวอร์ก่อน)")
    rs.add_argument("file")
    rs.add_argument("--yes", action="store_true", help="ไม่ต้องถามยืนยัน")
    s = sub.add_parser("seed-demo")
    s.add_argument("--history", type=int, default=0, metavar="DAYS", help="สุ่มประวัติย้อนหลังกี่วัน")
    args = ap.parse_args()
    if args.cmd == "create-admin":
        create_admin(args.username, args.display_name)
    elif args.cmd == "make-cert":
        make_cert(args.host)
    elif args.cmd == "reset-data":
        reset_data(args.yes)
    elif args.cmd == "backup":
        backup_now()
    elif args.cmd == "backup-to":
        backup_to(args.folder)
    elif args.cmd == "restore":
        restore_backup(args.file, args.yes)
    elif args.cmd == "create-device":
        create_device(args.name)
    else:
        seed_demo(args.history)


if __name__ == "__main__":
    main()
