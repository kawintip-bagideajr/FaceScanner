"""ตั้งค่าเครื่องสแกน: อ่านจาก config.json (คัดลอกจาก config.example.json)"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from datetime import time
from pathlib import Path
from .lang import t

ROOT = Path(__file__).resolve().parent.parent
# FS_SCANNER_DATA / FS_SCANNER_CONFIG: แยกข้อมูลชุดทดสอบออกจากเครื่องจริง
DATA_DIR = Path(os.getenv("FS_SCANNER_DATA") or ROOT / "data")
MODEL_DIR = ROOT / "models"
LIVENESS_MODES = ("enforce", "monitor", "off")


@dataclass
class Thresholds:
    # คุณภาพเฟรม (docs/walkthrough-face-design.md ข้อ 3.3)
    track_min_px: float = 50       # เล็กกว่านี้ไม่ติดตาม
    face_min_px: float = 80        # เล็กกว่านี้ไม่ใช้จดจำ
    sharp_min: float = 60
    bright_min: float = 60
    bright_max: float = 210
    yaw_max: float = 0.20
    # การตัดสินใจ (ข้อ 3.5) - ต้องปรับจากข้อมูล pilot
    accept: float = 0.45           # top1 ขั้นต่ำ (cosine, SFace)
    margin: float = 0.07           # top1 - top2 ขั้นต่ำ
    min_frames: int = 3            # จำนวนเฟรมคุณภาพผ่านขั้นต่ำ
    vote_ratio: float = 0.8        # สัดส่วนเฟรมที่ชี้คนเดียวกัน และคะแนนของเฟรมนั้นเองถึง frame_min
    frame_min: float = 0.35        # คะแนนขั้นต่ำของแต่ละเฟรม (กันเฟรมดีไม่กี่เฟรมดึงค่าเฉลี่ยให้ผ่าน)
    same_person: float = 0.40      # เฟรมใหม่ใน track ต้องเหมือนเฟรมก่อนหน้าอย่างน้อยเท่านี้ ไม่อย่างนั้นถือว่าเปลี่ยนคน
    top_k: int = 5                 # เก็บเฟรมดีที่สุดกี่เฟรมต่อ track
    # กันรูปปลอม (ข้อ 4): ค่ากลางของคะแนนหน้าจริงจากเฟรมที่ใช้จดจำ ต่ำกว่านี้ = SPOOF_SUSPECT
    liveness_min: float = 0.8


@dataclass
class Config:
    api_url: str = "https://127.0.0.1:8000"
    device_token: str = ""
    # ไฟล์ผู้ออกใบรับรองของโรงเรียน (ดาวน์โหลดจาก https://<เซิร์ฟเวอร์>:8000/ca.crt) ว่าง = ใช้ data/server-ca.crt ถ้ามี
    ca_cert: str = ""
    camera: int = 0
    backend: str = "dshow"
    width: int = 1920
    height: int = 1080
    fps: int = 30
    det_width: int = 640
    fullscreen: bool = False
    mirror: bool = True
    # ช่วงห้ามคอม sleep (ช่วงเช็กชื่อ) - ตรงกับค่าในเซิร์ฟเวอร์
    check_in_open: str = "06:00"
    keep_awake_until: str = "08:20"
    cooldown_s: float = 300          # คนเดิมไม่ส่ง event ซ้ำภายในกี่วินาที
    track_timeout_s: float = 0.7     # ไม่เห็นหน้านานเท่านี้ = ออกจากโซน
    gallery_refresh_s: float = 300
    # กันรูปปลอม: enforce = ไม่บันทึกถ้าสงสัยว่าเป็นรูป, monitor = บันทึกตามปกติแต่ส่งคะแนนไปเก็บ (ใช้ช่วง pilot), off = ปิด
    liveness: str = "enforce"
    # ผ่านแบบมั่นใจมาก ส่งใบหน้าจากกล้องประตูไปเก็บเพิ่ม (วันละไม่เกิน 1 ภาพต่อคน รวมไม่เกิน 4) ช่วยให้จำแม่นขึ้นตามแสงจริง
    learn: bool = True
    thresholds: Thresholds = field(default_factory=Thresholds)

    def ca_file(self) -> str | None:
        """ไฟล์ CA ที่จะใช้ตรวจใบรับรองของเซิร์ฟเวอร์ (None = ไม่มี)"""
        if self.ca_cert:
            p = Path(self.ca_cert)
            p = p if p.is_absolute() else ROOT / p
            if not p.exists():
                raise SystemExit(f"[x] ไม่พบไฟล์ ca_cert: {p}")
            return str(p)
        p = DATA_DIR / "server-ca.crt"
        return str(p) if p.exists() else None

    def http_verify(self) -> str | bool:
        """ค่าสำหรับ httpx verify=: ไฟล์ CA ของโรงเรียน หรือ True (ใบรับรองทั่วไป)"""
        return self.ca_file() or True

    @property
    def open_time(self) -> time:
        return time.fromisoformat(self.check_in_open)

    @property
    def awake_until(self) -> time:
        return time.fromisoformat(self.keep_awake_until)


def load_config(path: Path | None = None) -> Config:
    path = path or Path(os.getenv("FS_SCANNER_CONFIG") or ROOT / "config.json")
    if not path.exists():
        raise SystemExit(t(f"[x] ไม่พบ {path} รันตัวติดตั้งก่อน", f"[x] {path} not found: run the installer first"))
    raw = json.loads(path.read_text(encoding="utf-8"))
    th = Thresholds(**{k: v for k, v in raw.pop("thresholds", {}).items()
                       if k in {f.name for f in fields(Thresholds)}})
    known = {f.name for f in fields(Config)}
    unknown = set(raw) - known
    if unknown:
        print(f"[!] config.json มีค่าที่ไม่รู้จัก: {sorted(unknown)}")
    cfg = Config(**{k: v for k, v in raw.items() if k in known}, thresholds=th)
    if cfg.api_url.startswith("https://") and not cfg.ca_file():
        print(t("[!] ไม่พบใบรับรองของเซิร์ฟเวอร์ รันตัวติดตั้งอีกครั้ง", "[!] Server certificate missing: run the installer again") + f" ({DATA_DIR / 'server-ca.crt'})")
    if cfg.api_url.startswith("http://") and not cfg.api_url.startswith(("http://127.0.0.1", "http://localhost")):
        print("[!] api_url เป็น http: รหัสเครื่องสแกนส่งผ่านเครือข่ายแบบไม่เข้ารหัส ควรใช้ https")
    if cfg.liveness not in LIVENESS_MODES:
        raise SystemExit(f"[x] liveness ต้องเป็นหนึ่งใน {LIVENESS_MODES} (ตอนนี้: {cfg.liveness!r})")
    return cfg


def example_json() -> str:
    return json.dumps(asdict(Config()), ensure_ascii=False, indent=2)
