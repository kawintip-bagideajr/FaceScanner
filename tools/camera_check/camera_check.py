"""FaceScanner - Camera Check

เครื่องมือทดสอบกล้องและตำแหน่งติดตั้งก่อนพัฒนาระบบจริง
- ดูความละเอียด / fps จริงของกล้อง
- ตรวจจับใบหน้าแบบสด (YuNet) แล้ววัดขนาดใบหน้า (px), ความคม, ความสว่าง, ความตรงของหน้า
- วัดความเร็วประมวลผลของเครื่อง (ใช้ประเมินคอม i3)
- คำนวณมุมรับภาพ (HFOV) จากการวัดจริง

ไม่บันทึกภาพใดๆ เว้นแต่กด 's' เอง  (ถ่ายเฉพาะทีมที่ยินยอมแล้วเท่านั้น)
CSV log เก็บเฉพาะตัวเลข ไม่มีภาพ

ตัวอย่าง:
  python camera_check.py --list                 # หากล้องที่ต่ออยู่
  python camera_check.py                        # เปิดกล้อง 0 แบบสด
  python camera_check.py --camera 1 --hfov 72   # ระบุกล้อง และมุมกล้อง (ประเมินระยะได้)
  python camera_check.py --bench 30             # วัดความเร็วเครื่อง 30 วินาที ไม่เปิดหน้าต่าง
  python camera_check.py --fov 2.0 3.1          # ห่างผนัง 2 ม. เห็นกว้าง 3.1 ม. -> คำนวณ HFOV
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import statistics
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")  # ซ่อน WARN ตอนลองเปิดกล้อง index ที่ไม่มี
import cv2  # noqa: E402
import numpy as np

HERE = Path(__file__).resolve().parent
MODEL_DIR = HERE / "models"
MODEL_PATH = MODEL_DIR / "face_detection_yunet_2023mar.onnx"
MODEL_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_detection_yunet/face_detection_yunet_2023mar.onnx"
)
REPORT_DIR = HERE / "reports"
SNAPSHOT_DIR = HERE / "snapshots"

# เกณฑ์ (ปรับได้หลังทดสอบหน้างานจริง) - ดู docs/walkthrough-face-design.md ข้อ 2.1, 3.3
FACE_PX_MIN = 80        # ความกว้างใบหน้าขั้นต่ำ
FACE_PX_GOOD = 112      # ความกว้างใบหน้าที่แนะนำ
SHARP_MIN_DEFAULT = 60  # Laplacian variance บน crop 112x112 (ต้อง calibrate)
BRIGHT_RANGE = (70, 200)
FRONTAL_MAX = 0.18      # |nose offset| / ระยะตา  (0 = หน้าตรง)
FACE_REAL_IOD_M = 0.062  # ระยะระหว่างตาเฉลี่ยวัยรุ่น ~62 มม. (ใช้ประเมินระยะ)
FACE_REAL_WIDTH_M = 0.14

GREEN, YELLOW, RED, WHITE, BLACK = (60, 200, 60), (0, 210, 255), (60, 60, 230), (255, 255, 255), (0, 0, 0)


# --------------------------------------------------------------------------- utils

def ensure_model() -> Path:
    if MODEL_PATH.exists() and MODEL_PATH.stat().st_size > 100_000:
        return MODEL_PATH
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[i] กำลังดาวน์โหลดโมเดล YuNet -> {MODEL_PATH}")
    tmp = MODEL_PATH.with_suffix(".part")
    try:
        urllib.request.urlretrieve(MODEL_URL, tmp)
    except Exception as e:  # noqa: BLE001
        sys.exit(
            f"[x] ดาวน์โหลดโมเดลไม่สำเร็จ: {e}\n"
            f"    ดาวน์โหลดเองจาก {MODEL_URL}\n    แล้ววางไว้ที่ {MODEL_PATH}"
        )
    data = tmp.read_bytes()
    if len(data) < 100_000 or data[:40].startswith(b"version https://git-lfs"):
        tmp.unlink(missing_ok=True)
        sys.exit("[x] ไฟล์โมเดลที่ได้ไม่ถูกต้อง (อาจเป็น Git LFS pointer) - ดาวน์โหลดเองตาม URL ข้างบน")
    tmp.replace(MODEL_PATH)
    return MODEL_PATH


def open_camera(index: int, width: int, height: int, fps: int, backend: str) -> cv2.VideoCapture:
    api = {"dshow": cv2.CAP_DSHOW, "msmf": cv2.CAP_MSMF, "any": cv2.CAP_ANY}[backend]
    cap = cv2.VideoCapture(index, api)
    if not cap.isOpened():
        return cap
    # MJPG มักจำเป็นสำหรับ 1080p@30 บน Webcam USB
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    cap.set(cv2.CAP_PROP_FPS, fps)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


def fourcc_str(cap: cv2.VideoCapture) -> str:
    v = int(cap.get(cv2.CAP_PROP_FOURCC))
    s = "".join(chr((v >> 8 * i) & 0xFF) for i in range(4))
    return s if s.isascii() and s.isprintable() and s.strip() else "?"


def exposure_label(v: float) -> str:
    # DirectShow: ค่าเป็น log2(วินาที) เช่น -8 = 1/256 s
    if v < 0:
        return f"{v:g} (~1/{round(2 ** -v)} s)"
    return f"{v:g}"


def pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    k = min(len(s) - 1, max(0, int(round(p / 100 * (len(s) - 1)))))
    return s[k]


class FrameGrabber(threading.Thread):
    """อ่านเฟรมจากกล้องตลอดเวลาในเธรดแยก -> วัด fps กล้องจริงแยกจาก fps ประมวลผล"""

    def __init__(self, cap: cv2.VideoCapture):
        super().__init__(daemon=True)
        self.cap = cap
        self.lock = threading.Lock()
        self.frame: np.ndarray | None = None
        self.seq = 0
        self.stamps: list[float] = []
        self.running = True
        self.failures = 0

    def run(self) -> None:
        while self.running:
            ok, f = self.cap.read()
            if not ok:
                self.failures += 1
                time.sleep(0.01)
                continue
            now = time.perf_counter()
            with self.lock:
                self.frame = f
                self.seq += 1
                self.stamps.append(now)
                if len(self.stamps) > 120:
                    self.stamps = self.stamps[-120:]

    def latest(self) -> tuple[int, np.ndarray | None]:
        with self.lock:
            return self.seq, self.frame

    def fps(self) -> float:
        with self.lock:
            st = self.stamps[-60:]
        if len(st) < 2:
            return 0.0
        return (len(st) - 1) / (st[-1] - st[0])


# --------------------------------------------------------------------------- analysis

@dataclass
class FaceInfo:
    box: tuple[int, int, int, int]  # x, y, w, h ในพิกัดภาพเต็ม
    landmarks: np.ndarray           # 5x2 ในพิกัดภาพเต็ม
    score: float
    width_px: float
    iod_px: float
    sharpness: float
    brightness: float
    frontal: float
    distance_m: float | None
    verdict: str
    reasons: list[str]


def analyze_face(row: np.ndarray, scale: float, gray_full: np.ndarray,
                 focal_px: float | None, sharp_min: float) -> FaceInfo:
    x, y, w, h = (row[:4] * scale).tolist()
    lm = (row[4:14].reshape(5, 2) * scale)
    score = float(row[14])
    r_eye, l_eye, nose = lm[0], lm[1], lm[2]
    iod = float(np.linalg.norm(l_eye - r_eye))
    eye_mid = (l_eye + r_eye) / 2
    frontal = float((nose[0] - eye_mid[0]) / iod) if iod > 1 else 9.9

    H, W = gray_full.shape
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(W, int(x + w)), min(H, int(y + h))
    crop = gray_full[y0:y1, x0:x1]
    if crop.size == 0:
        sharp, bright = 0.0, 0.0
    else:
        c = cv2.resize(crop, (112, 112), interpolation=cv2.INTER_AREA)
        sharp = float(cv2.Laplacian(c, cv2.CV_64F).var())
        bright = float(c.mean())

    dist = (FACE_REAL_IOD_M * focal_px / iod) if (focal_px and iod > 1) else None

    reasons: list[str] = []
    if w < FACE_PX_MIN:
        reasons.append("small")
    if sharp < sharp_min:
        reasons.append("blur")
    if not BRIGHT_RANGE[0] <= bright <= BRIGHT_RANGE[1]:
        reasons.append("dark" if bright < BRIGHT_RANGE[0] else "bright")
    if abs(frontal) > FRONTAL_MAX:
        reasons.append("turned")
    if not reasons:
        verdict = "GOOD" if w >= FACE_PX_GOOD else "OK"
    else:
        verdict = "BAD"

    return FaceInfo((int(x), int(y), int(w), int(h)), lm, score, w, iod, sharp, bright,
                    frontal, dist, verdict, reasons)


def put(img, text, org, color=WHITE, scale=0.6, thick=1):
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, BLACK, thick + 2, cv2.LINE_AA)
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


def draw(img: np.ndarray, faces: list[FaceInfo], hud: list[str], logging_on: bool) -> None:
    for f in faces:
        x, y, w, h = f.box
        color = {"GOOD": GREEN, "OK": YELLOW, "BAD": RED}[f.verdict]
        cv2.rectangle(img, (x, y), (x + w, y + h), color, 2)
        for p in f.landmarks.astype(int):
            cv2.circle(img, tuple(p), 2, color, -1)
        lines = [
            f"{f.verdict} {int(f.width_px)}px  iod {int(f.iod_px)}px",
            f"sharp {f.sharpness:.0f}  bright {f.brightness:.0f}  yaw {f.frontal:+.2f}",
        ]
        if f.distance_m:
            lines.append(f"~{f.distance_m:.2f} m")
        if f.reasons:
            lines.append(",".join(f.reasons))
        for i, t in enumerate(lines):
            put(img, t, (x, max(18, y - 8 - 20 * (len(lines) - 1 - i))), color, 0.55)

    pad = 8
    box_h = 22 * len(hud) + pad * 2
    overlay = img.copy()
    cv2.rectangle(overlay, (0, 0), (520, box_h), BLACK, -1)
    cv2.addWeighted(overlay, 0.5, img, 0.5, 0, img)
    for i, t in enumerate(hud):
        put(img, t, (pad, pad + 16 + 22 * i), WHITE, 0.55)
    if logging_on:
        cv2.circle(img, (img.shape[1] - 25, 25), 10, RED, -1)
        put(img, "LOG", (img.shape[1] - 75, 31), RED, 0.55)


# --------------------------------------------------------------------------- modes

def cmd_fov(distance: float, width: float, res_w: int) -> None:
    hfov = math.degrees(2 * math.atan(width / 2 / distance))
    print(f"HFOV ≈ {hfov:.1f}°  (ห่าง {distance} ม. เห็นกว้าง {width} ม.)")
    print(f"\nขนาดใบหน้าโดยประมาณที่ความกว้างภาพ {res_w}px (ใบหน้ากว้าง {FACE_REAL_WIDTH_M*100:.0f} ซม.):")
    print("  ระยะ(ม.)  หน้ากว้าง(px)  ประเมิน")
    for d in (1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0):
        scene_w = 2 * d * math.tan(math.radians(hfov / 2))
        px = FACE_REAL_WIDTH_M * res_w / scene_w
        tag = "ดี" if px >= FACE_PX_GOOD else ("พอใช้" if px >= FACE_PX_MIN else "เล็กเกินไป")
        print(f"  {d:6.1f}    {px:8.0f}       {tag}")
    print(f"\nใช้ต่อ: python camera_check.py --hfov {hfov:.0f}")


def cmd_list(backend: str) -> None:
    print("กำลังตรวจกล้อง index 0-5 ...")
    found = False
    for i in range(6):
        cap = open_camera(i, 1920, 1080, 30, backend)
        if cap.isOpened():
            ok, f = cap.read()
            if ok:
                found = True
                print(f"  [{i}] {f.shape[1]}x{f.shape[0]}  fourcc={fourcc_str(cap)}  "
                      f"fps(รายงาน)={cap.get(cv2.CAP_PROP_FPS):.0f}")
        cap.release()
    if not found:
        print("  ไม่พบกล้อง - ลองเสียบใหม่ หรือใช้ --backend msmf")


def run(args: argparse.Namespace) -> None:
    detector = cv2.FaceDetectorYN.create(str(ensure_model()), "", (320, 320),
                                         score_threshold=args.score, nms_threshold=0.3, top_k=20)
    cap = open_camera(args.camera, args.width, args.height, args.fps, args.backend)
    if not cap.isOpened():
        sys.exit(f"[x] เปิดกล้อง {args.camera} ไม่ได้ - ลอง --list หรือ --backend msmf")

    grabber = FrameGrabber(cap)
    grabber.start()
    t0 = time.perf_counter()
    while grabber.latest()[1] is None:
        if time.perf_counter() - t0 > 5:
            sys.exit("[x] กล้องเปิดได้แต่ไม่ส่งภาพภายใน 5 วินาที")
        time.sleep(0.05)

    _, first = grabber.latest()
    full_h, full_w = first.shape[:2]
    det_w = min(args.det_width, full_w)
    det_h = int(round(full_h * det_w / full_w))
    scale = full_w / det_w
    detector.setInputSize((det_w, det_h))
    focal_px = (full_w / 2) / math.tan(math.radians(args.hfov / 2)) if args.hfov else None

    REPORT_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_file = None
    writer = None
    logging_on = args.log

    def open_log():
        nonlocal csv_file, writer
        if csv_file is None:
            p = REPORT_DIR / f"faces_{stamp}.csv"
            csv_file = open(p, "w", newline="", encoding="utf-8")
            writer = csv.writer(csv_file)
            writer.writerow(["time", "frame", "face_w_px", "iod_px", "sharpness", "brightness",
                             "yaw_ratio", "det_score", "distance_m", "verdict", "reasons"])
            print(f"[i] บันทึก CSV -> {p}")

    if logging_on:
        open_log()

    auto_exp = True
    exposure = cap.get(cv2.CAP_PROP_EXPOSURE)
    det_ms: list[float] = []
    proc_stamps: list[float] = []
    totals = {"GOOD": 0, "OK": 0, "BAD": 0}
    max_face = 0.0
    last_seq = -1
    frames_done = 0
    start = time.perf_counter()
    bench_end = start + args.bench if args.bench else None
    window = "FaceScanner Camera Check (h = help)"
    if not args.bench:
        cv2.namedWindow(window, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(window, 1280, 720)

    cam_fourcc = fourcc_str(cap)
    print(f"[i] กล้อง {full_w}x{full_h} fourcc={cam_fourcc} | detect ที่ {det_w}x{det_h}")
    if (full_w, full_h) != (args.width, args.height):
        print(f"[!] กล้องไม่ได้ให้ {args.width}x{args.height} ตามที่ขอ")

    try:
        while True:
            seq, frame = grabber.latest()
            if frame is None or seq == last_seq:
                if bench_end and time.perf_counter() > bench_end:
                    break
                time.sleep(0.002)
                if not args.bench and (cv2.waitKey(1) & 0xFF) in (ord("q"), 27):
                    break
                continue
            last_seq = seq
            frame = frame.copy()

            t1 = time.perf_counter()
            small = cv2.resize(frame, (det_w, det_h), interpolation=cv2.INTER_AREA)
            _, rows = detector.detect(small)
            det_ms.append((time.perf_counter() - t1) * 1000)
            if len(det_ms) > 5000:
                det_ms = det_ms[-5000:]

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = [analyze_face(r, scale, gray, focal_px, args.sharp_min)
                     for r in (rows if rows is not None else [])]
            frames_done += 1
            now = time.perf_counter()
            proc_stamps.append(now)
            proc_stamps = proc_stamps[-60:]

            for f in faces:
                totals[f.verdict] += 1
                max_face = max(max_face, f.width_px)
                if logging_on and writer:
                    writer.writerow([f"{now - start:.3f}", frames_done, f"{f.width_px:.0f}",
                                     f"{f.iod_px:.0f}", f"{f.sharpness:.1f}", f"{f.brightness:.0f}",
                                     f"{f.frontal:.3f}", f"{f.score:.3f}",
                                     f"{f.distance_m:.2f}" if f.distance_m else "",
                                     f.verdict, "|".join(f.reasons)])

            if bench_end:
                if now > bench_end:
                    break
                continue

            proc_fps = (len(proc_stamps) - 1) / (proc_stamps[-1] - proc_stamps[0]) if len(proc_stamps) > 1 else 0
            recent = det_ms[-30:]
            hud = [
                f"Camera {full_w}x{full_h} {cam_fourcc} | cam {grabber.fps():.1f} fps",
                f"Process {proc_fps:.1f} fps | detect {statistics.mean(recent):.0f} ms @ {det_w}px",
                f"Exposure: {'AUTO' if auto_exp else 'MANUAL ' + exposure_label(exposure)}",
                f"Faces {len(faces)} | GOOD>={FACE_PX_GOOD}px OK>={FACE_PX_MIN}px",
            ]
            draw(frame, faces, hud, logging_on)
            cv2.imshow(window, frame)

            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break
            if cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
                break
            if key == ord("h"):
                print(HELP_KEYS)
            elif key == ord("e"):
                auto_exp = not auto_exp
                cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.75 if auto_exp else 0.25)
                if not auto_exp:
                    cap.set(cv2.CAP_PROP_EXPOSURE, exposure)
                exposure = cap.get(cv2.CAP_PROP_EXPOSURE)
                print(f"[i] exposure {'AUTO' if auto_exp else 'MANUAL'} -> กล้องรายงาน {exposure_label(exposure)}")
            elif key in (ord("["), ord("]")) and not auto_exp:
                target = exposure + (-1 if key == ord("[") else 1)
                cap.set(cv2.CAP_PROP_EXPOSURE, target)
                exposure = cap.get(cv2.CAP_PROP_EXPOSURE)
                note = "" if abs(exposure - target) < 0.01 else "  (กล้องไม่รับค่านี้)"
                print(f"[i] exposure ขอ {exposure_label(target)} -> ได้ {exposure_label(exposure)}{note}")
            elif key == ord("l"):
                logging_on = not logging_on
                if logging_on:
                    open_log()
                print(f"[i] CSV log {'ON' if logging_on else 'OFF'}")
            elif key == ord("s"):
                SNAPSHOT_DIR.mkdir(exist_ok=True)
                p = SNAPSHOT_DIR / f"snap_{datetime.now():%Y%m%d_%H%M%S}.jpg"
                _, raw = grabber.latest()
                cv2.imwrite(str(p), raw)
                print(f"[i] บันทึกภาพ -> {p}  (ลบเมื่อใช้เสร็จ)")
    finally:
        grabber.running = False
        grabber.join(timeout=1)
        cap.release()
        cv2.destroyAllWindows()
        if csv_file:
            csv_file.close()

    elapsed = time.perf_counter() - start
    total_faces = sum(totals.values())
    report = [
        f"FaceScanner Camera Check - {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"กล้อง index {args.camera} backend {args.backend}: {full_w}x{full_h} fourcc={cam_fourcc}",
        f"ระยะเวลา {elapsed:.1f} วินาที, ประมวลผล {frames_done} เฟรม ({frames_done / elapsed:.1f} fps เฉลี่ย)",
        f"Detect ที่ {det_w}x{det_h}: เฉลี่ย {statistics.mean(det_ms) if det_ms else float('nan'):.1f} ms, "
        f"p95 {pct(det_ms, 95):.1f} ms",
        f"ใบหน้าที่ตรวจพบ (นับต่อเฟรม): {total_faces}  "
        + (f"GOOD {totals['GOOD'] / total_faces:.0%} / OK {totals['OK'] / total_faces:.0%} / "
           f"BAD {totals['BAD'] / total_faces:.0%}" if total_faces else ""),
        f"ใบหน้าใหญ่สุดที่เห็น: {max_face:.0f} px",
        f"อ่านเฟรมจากกล้องล้มเหลว: {grabber.failures} ครั้ง",
    ]
    text = "\n".join(report)
    print("\n" + text)
    rp = REPORT_DIR / f"summary_{stamp}.txt"
    rp.write_text(text + "\n", encoding="utf-8")
    print(f"\n[i] บันทึกสรุป -> {rp}")


HELP_KEYS = """
ปุ่มควบคุม:
  q / Esc  ออก
  e        สลับ exposure AUTO / MANUAL
  [ / ]    ลด / เพิ่ม exposure (โหมด MANUAL, DirectShow: -8 ≈ 1/256 s)
  l        เปิด/ปิด บันทึก CSV (ตัวเลขเท่านั้น ไม่มีภาพ)
  s        บันทึกภาพ 1 ภาพ (เฉพาะทีมที่ยินยอม - ลบเมื่อใช้เสร็จ)
  h        แสดงความช่วยเหลือ
สีกรอบ: เขียว = GOOD, เหลือง = OK, แดง = BAD (small/blur/dark/bright/turned)
"""


def main() -> None:
    ap = argparse.ArgumentParser(description="FaceScanner camera & placement check")
    ap.add_argument("--camera", type=int, default=0, help="index กล้อง (ดูจาก --list)")
    ap.add_argument("--backend", choices=["dshow", "msmf", "any"],
                    default="dshow" if sys.platform == "win32" else "any")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--det-width", type=int, default=640,
                    help="ความกว้างภาพที่ใช้ detect (เล็ก = เร็ว แต่เจอหน้าไกลได้น้อยลง)")
    ap.add_argument("--score", type=float, default=0.7, help="เกณฑ์ความมั่นใจของ detector")
    ap.add_argument("--sharp-min", type=float, default=SHARP_MIN_DEFAULT)
    ap.add_argument("--hfov", type=float, help="มุมรับภาพแนวนอนของกล้อง (องศา) เพื่อประเมินระยะ")
    ap.add_argument("--log", action="store_true", help="เริ่มบันทึก CSV ทันที")
    ap.add_argument("--bench", type=float, metavar="SEC", help="วัดความเร็วโดยไม่เปิดหน้าต่าง")
    ap.add_argument("--list", action="store_true", help="หากล้องที่ต่ออยู่")
    ap.add_argument("--fov", nargs=2, type=float, metavar=("DIST_M", "WIDTH_M"),
                    help="คำนวณ HFOV จากระยะถึงผนัง และความกว้างที่เห็นในภาพ")
    args = ap.parse_args()

    if args.fov:
        cmd_fov(args.fov[0], args.fov[1], args.width)
    elif args.list:
        cmd_list(args.backend)
    else:
        if not args.bench:
            print(HELP_KEYS)
        run(args)


if __name__ == "__main__":
    main()
