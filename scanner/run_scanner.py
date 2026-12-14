"""FaceScanner - เครื่องสแกนหน้าประตู

  python run_scanner.py                 # เปิดจอหน้าประตู
  python run_scanner.py --debug         # แสดงกรอบ + คะแนน (ใช้ตอนติดตั้ง/ปรับค่า)
  python run_scanner.py --headless 60   # ไม่เปิดจอ ทำงาน 60 วินาที แล้วสรุปความเร็ว (วัดคอม i3)

ปุ่ม: q = ออก, d = เปิด/ปิด debug
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import queue
import statistics
import sys
import threading
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from facescan.camera import FrameGrabber, open_camera
from facescan.config import DATA_DIR, Config, load_config
from facescan.lang import t
from facescan.display import BLUE, GRAY, GREEN, MISS, NAVY, ORANGE, PURPLE, RED, WHITE, GateDisplay
from facescan.engine import Outcome, ScanEngine
from facescan.liveness import LivenessChecker
from facescan.matching import Gallery
from facescan.power import set_keep_awake
from facescan.uplink import Uplink
from facescan.vision import Detector, Recognizer

GALLERY_CACHE = DATA_DIR / "gallery_cache.json"
SHOW_SERVER_RESULT_MAX_AGE_S = 15


def load_gallery(uplink: Uplink, model_version: str) -> Gallery | None:
    data = uplink.fetch_gallery(model_version)
    if data is not None:
        GALLERY_CACHE.parent.mkdir(parents=True, exist_ok=True)
        GALLERY_CACHE.write_text(json.dumps(data), encoding="utf-8")
        return Gallery.from_api(data)
    return None


def initial_gallery(uplink: Uplink, model_version: str) -> Gallery:
    g = load_gallery(uplink, model_version)
    if g is not None:
        print(t(f"[i] ใบหน้าจากเซิร์ฟเวอร์: {len(g)} คน", f"[i] Faces from server: {len(g)} students"))
        return g
    if GALLERY_CACHE.exists():
        data = json.loads(GALLERY_CACHE.read_text(encoding="utf-8"))
        if data.get("model_version") == model_version:
            g = Gallery.from_api(data)
            print(t(f"[!] เชื่อมเซิร์ฟเวอร์ไม่ได้ ใช้ใบหน้าที่เก็บไว้: {len(g)} คน", f"[!] Server not reachable, using saved faces: {len(g)} students"))
            return g
    print(t("[!] ยังไม่มีใบหน้าที่ลงทะเบียน จะจำใครไม่ได้จนกว่าจะลงทะเบียนใบหน้า (enroll.bat)",
              "[!] No enrolled faces yet: nobody will be recognised until faces are enrolled (enroll.bat)"))
    return Gallery([])


class GalleryRefresher(threading.Thread):
    def __init__(self, uplink: Uplink, engine: ScanEngine, model_version: str, every_s: float):
        super().__init__(daemon=True)
        self.uplink, self.engine, self.mv, self.every = uplink, engine, model_version, every_s

    def run(self) -> None:
        while True:
            time.sleep(self.every)
            g = load_gallery(self.uplink, self.mv)
            if g is not None and g.revision != self.engine.gallery.revision:
                self.engine.gallery = g
                print(t(f"[i] อัปเดตใบหน้า: {len(g)} คน", f"[i] Faces updated: {len(g)} students"))


def local_banner(display: GateDisplay, o: Outcome, online: bool | None) -> None:
    name = o.decision.display_name or ""
    if o.kind == "ACCEPT":
        sub = "กำลังบันทึก รอสักครู่" if online is not False else "บันทึกในเครื่องแล้ว จะส่งเมื่อเชื่อมต่อได้"
        display.show_result(name, sub, GREEN if online is False else NAVY, key=o.payload["idempotency_key"],
                            icon="ok" if online is False else "face")
    elif o.kind == "COOLDOWN":
        display.show_result(name, "เช็กชื่อแล้ว เข้าได้เลย", GREEN, 2.0, key=o.decision.student_id, icon="ok")
    elif o.kind == "SPOOF":
        # ไม่แสดงชื่อ และไม่บอกว่าจับได้ว่าเป็นรูป (ไม่ให้คนลองหาวิธีหลบ) ให้เจ้าหน้าที่ประจำจุดดูแทน
        display.show_result("ไม่สำเร็จ", "กรุณาแจ้งเจ้าหน้าที่ที่จุดนี้", RED, 5.0, icon="no")
    elif o.kind == "MISSED":
        display.show_result("ลองอีกครั้ง", "กล้องมองไม่ชัด เดินผ่านช้า ๆ แล้วมองกล้อง", BLUE, 2.5, level=MISS, icon="retry")
    else:
        display.show_result("จำไม่ได้", "กรุณาสแกน QR ด้านข้าง หรือแจ้งเจ้าหน้าที่", RED, 4.0, level=MISS, icon="no")


def server_banner(display: GateDisplay, payload: dict, resp: dict | None, names: dict[str, str]) -> None:
    if payload.get("decision") != "ACCEPT":
        return
    k = payload["idempotency_key"]
    name = names.get(k, "")
    if resp is None:
        display.show_result("บันทึกไม่สำเร็จ", "กรุณาแจ้งเจ้าหน้าที่", RED, 4.0, key=k, icon="no")
        return
    hhmm = datetime.fromisoformat(payload["occurred_at"]).astimezone().strftime("%H:%M")
    result, code = resp.get("result"), resp.get("code")
    if result == "RECORDED" and code == "PRESENT":
        display.show_result(name, f"มาเรียน {hhmm} น.", GREEN, key=k, icon="ok")
        display.add_recent(name, hhmm, GREEN)
    elif result == "RECORDED" and code == "LATE":
        late = resp.get("term_late_count")
        extra = f"  สายเทอมนี้ {late} ครั้ง" if late else ""
        display.show_result(name, f"มาสาย {hhmm} น.{extra}", ORANGE, 4.0, key=k, icon="ok")
        display.add_recent(name, hhmm, ORANGE)
    elif result == "ALREADY_CHECKED_IN":
        display.show_result(name, "เช็กชื่อแล้ววันนี้ เข้าได้เลย", GREEN, 2.0, key=k, icon="ok")
    elif code == "TOO_EARLY":
        display.show_result(name, "ยังไม่เปิดเช็กชื่อ ยังไม่บันทึก", GRAY, key=k, icon="warn")
    elif code == "NOT_SCHOOL_DAY":
        display.show_result(name, "วันนี้ไม่ใช่วันเรียน ไม่บันทึก", GRAY, key=k, icon="warn")
    else:
        display.show_result("บันทึกไม่สำเร็จ", f"กรุณาแจ้งเจ้าหน้าที่ ({code})", RED, 4.0, key=k, icon="no")


BOX_COLORS = {"ACCEPT": GREEN, "UNCERTAIN": RED, "MISSED": BLUE, "SPOOF": PURPLE}


def boxes_for(engine: ScanEngine, tracks, t: float, frame_w: int, mirror: bool, debug: bool) -> list[tuple]:
    out = []
    for tr in tracks:
        x, y, w, h = (float(v) for v in tr.box)
        if mirror:  # ภาพที่แสดงถูกพลิกแล้ว ย้ายกรอบตาม
            x = frame_w - x - w
        # คนที่เดินผ่านไกล ๆ ยังไม่ต้องบอกอะไร
        near = tr.decided or tr.max_width >= 0.6 * engine.th.face_min_px
        color = BOX_COLORS.get(tr.outcome, WHITE)
        # จอจริงไม่แสดงกรอบม่วง: คนที่ลองหลอกจะได้ไม่รู้ว่าเพราะอะไร
        if color == PURPLE and not debug:
            color = RED
        dbg = f"#{tr.id} n{len(tr.samples)} {int(w)}px {tr.note}" if debug else ""
        progress = None if tr.decided or tr.reasons else len(tr.samples) / engine.th.min_frames
        out.append((x, y, w, h, color, engine.hint(tr, t) if near else "", dbg, progress if near else None))
    return out


def status_text(uplink: Uplink, engine: ScanEngine, now: datetime, debug: bool, fps: float) -> tuple[str, bool]:
    q, bad = uplink.pending(), uplink.online is False
    if bad:
        net = "ออฟไลน์ ยังสแกนได้ " + (f"รอส่ง {q} รายการ" if q else "จะส่งให้เมื่อเชื่อมต่อได้")
    else:
        net = "เชื่อมต่อแล้ว" if uplink.online else "พร้อม"
    text = f"{net}   ใบหน้า {len(engine.gallery)} คน"
    if not len(engine.gallery):
        text, bad = text + "  ยังไม่มีใบหน้าให้เทียบ", True
    if debug:
        text += f"   DEBUG {fps:.0f} fps" + (f" {uplink.last_error}" if bad and uplink.last_error else "")
    return text, bad


# โหมดวัดความแม่น (กด 1/2/3/0 ตอนเปิด debug): บอกระบบว่าคนที่กำลังจะเดินผ่านคือใคร แล้วใช้ accuracy_report.py สรุป
LABELS = {ord("1"): ("REAL", "คนที่ลงทะเบียนแล้ว"), ord("2"): ("STRANGER", "คนที่ยังไม่ลงทะเบียน"),
          ord("3"): ("PHOTO", "รูปถ่าย/จอ"), ord("0"): ("", "")}
LOG_HEADER = ["time", "result", "student_id", "top1", "top2", "frames", "vote", "reason", "live", "seconds", "max_px",
              "bad_frames", "label"]


class ScanLog:
    """บันทึกตัวเลขของแต่ละครั้ง (ไม่มีรูป ไม่มีข้อมูลใบหน้า) ใช้หาสาเหตุที่สแกนไม่ผ่านและปรับค่า"""

    def __init__(self, path):
        self.f = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and (path.stat().st_size > 5_000_000 or self._header(path) != LOG_HEADER):
                path.replace(path.with_suffix(".old.csv"))
            new = not path.exists()
            self.f = path.open("a", newline="", encoding="utf-8-sig" if new else "utf-8")
        except OSError as e:  # เช่น เปิดค้างอยู่ใน Excel: สแกนต่อได้ แค่ไม่มี log
            print(f"[!] เขียน {path.name} ไม่ได้ ({e}) จะสแกนโดยไม่บันทึกตัวเลข")
            return
        self.w = csv.writer(self.f)
        if new:
            self.w.writerow(LOG_HEADER)

    @staticmethod
    def _header(path) -> list[str]:
        with path.open(encoding="utf-8-sig") as f:
            return next(csv.reader(f), [])

    def add(self, now: datetime, o: Outcome, label: str = "") -> None:
        if self.f is None:
            return
        d, tr = o.decision, o.track
        num = lambda v: "" if v is None else round(v, 3)  # noqa: E731
        self.w.writerow([f"{now:%Y-%m-%d %H:%M:%S}", o.kind, d.student_id or "", num(d.top1), num(d.top2), d.frames,
                         round(d.vote, 2), d.reason, num(o.live), round(tr.last_t - tr.first_t, 1), int(tr.max_width),
                         " ".join(f"{k}:{v}" for k, v in tr.rejects.most_common()), label])
        try:
            self.f.flush()
        except OSError:
            self.f = None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", type=Path)
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--headless", type=float, metavar="SEC")
    args = ap.parse_args()
    cfg: Config = load_config(args.config)
    if not cfg.device_token:
        sys.exit(t("[x] ยังไม่ได้ตั้งค่าเครื่อง รันตัวติดตั้งอีกครั้ง", "[x] Scanner not set up yet: run the installer again"))

    detector, recognizer = Detector(cfg.det_width), Recognizer()
    results: queue.Queue = queue.Queue()
    uplink = Uplink(cfg.api_url, cfg.device_token, DATA_DIR / "queue.db", lambda p, r: results.put((p, r)),
                    verify=cfg.http_verify())
    uplink.start()
    liveness = LivenessChecker() if cfg.liveness != "off" else None
    print(t(f"[i] กันรูปปลอม (liveness): {cfg.liveness}  เกณฑ์ {cfg.thresholds.liveness_min}", f"[i] Liveness: {cfg.liveness}  threshold {cfg.thresholds.liveness_min}"))
    engine = ScanEngine(cfg, detector, recognizer, initial_gallery(uplink, Recognizer.MODEL_VERSION), liveness)
    GalleryRefresher(uplink, engine, Recognizer.MODEL_VERSION, cfg.gallery_refresh_s).start()
    if uplink.pending():
        print(t(f"[i] มีรายการค้างส่ง {uplink.pending()} รายการ จะส่งเมื่อเชื่อมต่อได้", f"[i] {uplink.pending()} records waiting, they will be sent when the server is reachable"))

    cap = open_camera(cfg.camera, cfg.width, cfg.height, cfg.fps, cfg.backend)
    if not cap.isOpened():
        sys.exit(t(f"[x] เปิดกล้อง {cfg.camera} ไม่ได้ ตรวจสายกล้อง หรือปิดโปรแกรมอื่นที่ใช้กล้องอยู่", f"[x] Cannot open camera {cfg.camera}: check the cable or close other programs using the camera"))
    grabber = FrameGrabber(cap, lambda: open_camera(cfg.camera, cfg.width, cfg.height, cfg.fps, cfg.backend))
    grabber.start()

    display = None if args.headless else GateDisplay(fullscreen=cfg.fullscreen)
    debug = args.debug
    names: dict[str, str] = {}
    proc_ms: list[float] = []
    stamps: list[float] = []
    counts = {"ACCEPT": 0, "UNCERTAIN": 0, "SPOOF": 0, "COOLDOWN": 0, "MISSED": 0}
    log = ScanLog(DATA_DIR / "scan_log.csv")
    errors = 0
    label = LABELS[ord("0")]
    awake = None
    last_seq = -1
    start = time.monotonic()

    try:
        while True:
            t = time.monotonic()
            if args.headless and t - start > args.headless:
                break
            now = datetime.now().astimezone()
            want_awake = cfg.open_time <= now.time() <= cfg.awake_until
            if want_awake != awake:
                set_keep_awake(want_awake)
                awake = want_awake

            seq, frame = grabber.latest()
            if frame is None or seq == last_seq:
                time.sleep(0.003)
                if display and grabber.lost:
                    text, _ = status_text(uplink, engine, now, debug, 0)
                    if display.render(None, (), text, "", True, ("กล้องไม่ตอบสนอง", "กำลังเชื่อมต่อใหม่ ตรวจสายกล้อง หรือใช้ QR ด้านข้าง")) == ord("q"):
                        break
                elif display and (cv2.waitKey(1) & 0xFF) == ord("q"):
                    break
                if display and display.closed():
                    break
                continue
            last_seq = seq
            frame = frame.copy()

            before_open = now.time() < cfg.open_time
            tracks = []
            if not before_open:  # ก่อน 06:00 ไม่ประมวลผลใบหน้าเลย
                t0 = time.perf_counter()
                try:
                    outcomes, tracks = engine.process(frame, t, now)
                    errors = 0
                except Exception:  # noqa: BLE001  เฟรมเสียเฟรมเดียวต้องไม่ทำให้จอประตูปิด
                    outcomes, tracks = [], []
                    errors += 1
                    traceback.print_exc()
                    if errors >= 30:  # พังต่อเนื่อง ไม่ใช่เฟรมเสีย: ให้เห็นแทนที่จะทำงานหลอก ๆ
                        raise
                proc_ms.append((time.perf_counter() - t0) * 1000)
                stamps.append(t)
                stamps = stamps[-30:]
                for o in outcomes:
                    counts[o.kind] += 1
                    log.add(now, o, label[0])
                    if o.learn is not None and o.decision.student_id is not None:
                        uplink.submit({"idempotency_key": f"learn-{uuid.uuid4().hex}", "_path": "face-updates",
                                       "student_id": o.decision.student_id, "model_version": Recognizer.MODEL_VERSION,
                                       "embedding": base64.b64encode(o.learn.astype(np.float32).tobytes()).decode()})
                    if o.payload:
                        names[o.payload["idempotency_key"]] = o.decision.display_name or ""
                        uplink.submit(o.payload)
                    if display:
                        local_banner(display, o, uplink.online)
                    if args.headless or debug:
                        d = o.decision
                        print(f"[{now:%H:%M:%S}] {o.kind:9s} id={d.student_id} top1={d.top1} top2={d.top2} "
                              f"frames={d.frames} reason={d.reason} live={o.live if o.live is None else round(o.live, 2)}")

            while not results.empty():
                payload, resp = results.get()
                age = (datetime.now().astimezone() - datetime.fromisoformat(payload["occurred_at"])).total_seconds()
                if display and age < SHOW_SERVER_RESULT_MAX_AGE_S:
                    server_banner(display, payload, resp, names)
                names.pop(payload["idempotency_key"], None)

            if display:
                boxes = boxes_for(engine, tracks, t, frame.shape[1], cfg.mirror, debug)
                if cfg.mirror:
                    frame = cv2.flip(frame, 1)
                fps = (len(stamps) - 1) / (stamps[-1] - stamps[0]) if len(stamps) > 1 else 0
                text, bad = status_text(uplink, engine, now, debug, fps)
                if debug:
                    text += f"   ทดสอบ: {label[1] or 'ไม่ระบุ'} (กด 1 ลงทะเบียน 2 ไม่ลงทะเบียน 3 รูป 0 ไม่ระบุ)"
                idle = (("ยังไม่เปิดเช็กชื่อ", f"เปิด {cfg.check_in_open} น.") if before_open
                        else ("มองกล้อง แล้วเดินผ่านช้า ๆ", "รอให้ชื่อตัวเองขึ้นก่อนเดินต่อ"))
                key = display.render(frame, boxes, text, idle, bad)
                if key == ord("q") or display.closed():
                    break
                if debug and key in LABELS:
                    label = LABELS[key]
                if key == ord("d"):
                    debug = not debug
    finally:
        set_keep_awake(False)
        grabber.stop()
        if display:
            display.close()
        # ให้คิวส่งที่ค้างอยู่สักครู่ (ไม่ส่งทันก็ยังอยู่ในคิว ส่งรอบหน้า)
        deadline = time.monotonic() + 3
        while uplink.pending() and time.monotonic() < deadline:
            time.sleep(0.1)
        uplink.running = False

    if proc_ms:
        el = time.monotonic() - start
        print(f"\nสรุป {el:.0f} วินาที: ประมวลผล {len(proc_ms)} เฟรม ({len(proc_ms) / el:.1f} fps), "
              f"เฉลี่ย {statistics.mean(proc_ms):.0f} ms/เฟรม, p95 {sorted(proc_ms)[int(len(proc_ms) * .95)]:.0f} ms, "
              f"embedding {engine.embed_count} ครั้ง")
        print(f"ผล: {counts}  |  คิวค้าง {uplink.pending()}  |  เชื่อมต่อ {uplink.online}  {uplink.last_error}")


if __name__ == "__main__":
    main()
