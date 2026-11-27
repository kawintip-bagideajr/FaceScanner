"""สรุปความแม่นจากการทดลองเดินผ่าน (ใช้กับ data/scan_log.csv ที่ติดป้ายไว้ด้วยปุ่ม 1/2/3 ตอนเปิด debug)

  python accuracy_report.py                 อ่าน data/scan_log.csv
  python accuracy_report.py path/to/log.csv

นับเป็น "รอบ" (ผลที่เกิดห่างกันไม่เกิน 3 วินาทีถือเป็นการเดินผ่านรอบเดียวกัน) แล้วดูว่าแต่ละแบบได้ผลถูกไหม:
  1 คนที่ลงทะเบียนแล้ว   ควรผ่าน
  2 คนที่ยังไม่ลงทะเบียน  ต้องไม่ผ่าน
  3 รูปถ่าย/จอ           ต้องไม่ผ่าน
"""
from __future__ import annotations

import csv
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from facescan.config import DATA_DIR, load_config

GAP_S = 3.0
PASSED = {"ACCEPT", "COOLDOWN"}
NAMES = {"REAL": "คนที่ลงทะเบียนแล้ว", "STRANGER": "คนที่ยังไม่ลงทะเบียน", "PHOTO": "รูปถ่าย/จอ"}


@dataclass
class Pass:
    label: str
    rows: list[dict] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return any(r["result"] in PASSED for r in self.rows)

    def best(self, key: str) -> float | None:
        vals = [float(r[key]) for r in self.rows if r.get(key)]
        return max(vals) if vals else None


def load(path: Path) -> list[Pass]:
    with path.open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r.get("label")]
    passes: list[Pass] = []
    last: tuple[datetime, str] | None = None
    for r in rows:
        t = datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S")
        if last is None or r["label"] != last[1] or (t - last[0]).total_seconds() > GAP_S:
            passes.append(Pass(r["label"]))
        passes[-1].rows.append(r)
        last = (t, r["label"])
    return passes


def pct(a: int, b: int) -> str:
    return f"{a}/{b} ({100 * a / b:.0f}%)" if b else "-"


def spread(vals: list[float]) -> str:
    vals = sorted(v for v in vals if v is not None)
    return f"{vals[0]:.2f} ถึง {vals[-1]:.2f}" if vals else "-"


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DATA_DIR / "scan_log.csv"
    if not path.exists():
        sys.exit(f"[x] ไม่พบ {path}")
    passes = load(path)
    if not passes:
        sys.exit("[x] ยังไม่มีรอบที่ติดป้าย: เปิด run_scanner.py --debug แล้วกด 1/2/3 ก่อนเดินผ่านแต่ละแบบ")
    th = load_config().thresholds
    by = {k: [p for p in passes if p.label == k] for k in NAMES}

    print(f"\nสรุปความแม่น จาก {path.name}  ({len(passes)} รอบ)\n")
    real, stranger, photo = by["REAL"], by["STRANGER"], by["PHOTO"]
    ok = sum(p.passed for p in real)
    print(f"  คนที่ลงทะเบียนแล้ว ผ่าน        {pct(ok, len(real))}")
    print(f"  คนที่ยังไม่ลงทะเบียน ถูกปล่อยผ่าน {pct(sum(p.passed for p in stranger), len(stranger))}   ควรเป็น 0")
    print(f"  รูปถ่าย/จอ ถูกปล่อยผ่าน          {pct(sum(p.passed for p in photo), len(photo))}   ควรเป็น 0")
    noisy = sum(len([r for r in p.rows if r["result"] not in PASSED]) > 0 for p in real if p.passed)
    print(f"  ผ่านแล้วแต่จอขึ้นเตือนด้วย      {pct(noisy, ok)}")

    print("\nคะแนน (ยิ่งห่างกันยิ่งดี)")
    print(f"  จำหน้า: คนที่ลงทะเบียน {spread([p.best('top1') for p in real])}"
          f"   คนอื่น {spread([p.best('top1') for p in stranger])}   เกณฑ์ตอนนี้ {th.accept}")
    lives_real = [p.best("live") for p in real]
    lives_photo = [p.best("live") for p in photo]
    print(f"  หน้าจริง: คนจริง {spread(lives_real)}   รูป/จอ {spread(lives_photo)}   เกณฑ์ตอนนี้ {th.liveness_min}")

    print("\nคำแนะนำ")
    advice = []
    if len(real) < 20 or len(photo) < 10:
        advice.append("ข้อมูลยังน้อย ควรมีคนจริงอย่างน้อย 20 รอบ (หลายคน) และรูป/จออย่างน้อย 10 รอบ ก่อนเชื่อตัวเลขนี้")
    if any(p.passed for p in stranger):
        advice.append("มีคนที่ไม่ได้ลงทะเบียนผ่าน: ห้ามใช้จริงจนกว่าจะแก้ ให้ส่งไฟล์นี้ให้ผู้ดูแลระบบ")
    bad_photo = [p for p in photo if p.passed]
    if bad_photo:
        top = max(p.best("live") or 0 for p in bad_photo)
        advice.append(f"รูป/จอผ่านได้ (คะแนนหน้าจริงสูงสุด {top:.2f}): ขยับ liveness_min ขึ้นเหนือค่านี้"
                      " แล้วดูว่าคนจริงยังผ่านไหม")
    if real and ok / len(real) < 0.9:
        miss = [p for p in real if not p.passed]
        why: dict[str, int] = {}
        for p in miss:
            for r in p.rows:
                for item in (r.get("bad_frames") or "").split():
                    k, _, n = item.partition(":")
                    why[k] = why.get(k, 0) + int(n or 1)
                if r["result"] == "SPOOF":
                    why["live"] = why.get("live", 0) + 1
        text = {"turned": "หันหน้า", "blur": "ภาพเบลอ (เดินเร็ว/แสงน้อย)", "small": "หน้าเล็ก (ไกลกล้อง)",
                "dark": "มืด", "bright": "แสงจ้า/ย้อนแสง", "live": "ถูกสงสัยว่าเป็นรูป"}
        main_why = ", ".join(text.get(k, k) for k, _ in sorted(why.items(), key=lambda kv: -kv[1])[:3])
        advice.append(f"คนจริงผ่านน้อยกว่า 90% สาเหตุหลัก: {main_why or 'คะแนนจำหน้าต่ำ'}"
                      " ลองปรับแสง/มุมกล้อง หรือให้ลงทะเบียนใหม่ด้วยกล้องที่ประตู")
    if not advice:
        advice.append("ผลดี ใช้ค่านี้ต่อได้ แต่ควรวัดซ้ำเมื่อย้ายกล้องหรือเปลี่ยนฤดู (แสงเปลี่ยน)")
    for a in advice:
        print(f"  - {a}")
    print()


if __name__ == "__main__":
    main()
