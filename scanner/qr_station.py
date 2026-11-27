"""จุดเช็กชื่อด้วยบัตร QR (ข้างประตู) สำหรับคนที่ไม่ได้ใช้ใบหน้า หรือสแกนหน้าไม่ผ่าน

  python qr_station.py                   # ใช้เครื่องอ่านบาร์โค้ด USB (ทำตัวเหมือนคีย์บอร์ด)
  python qr_station.py --camera 1        # ใช้เว็บแคมอ่าน QR (ไม่มีเครื่องอ่านบาร์โค้ด)
  python qr_station.py --fullscreen

ใช้ device_token และ api_url จาก config.json เดียวกับเครื่องสแกนหน้า มีคิวออฟไลน์ของตัวเอง (data/qr_queue.db)
จอแสดงชื่อเต็มและห้องตัวใหญ่ ให้สภานักเรียนที่ประจำจุดเทียบว่าคนที่ถือบัตรเป็นเจ้าของบัตรจริง
ปุ่ม Esc = ออก
"""
from __future__ import annotations

import argparse
import threading
import time
import tkinter as tk
import uuid
from datetime import datetime
from pathlib import Path

from facescan.config import DATA_DIR, load_config
from facescan.qrscan import looks_like_token, normalize
from facescan.uplink import Uplink

GREEN, ORANGE, RED, GRAY, BLUE, AMBER = "#1d7f45", "#c46a00", "#c0362c", "#5b6373", "#23386b", "#8a6d00"
SHOW_S = 4.0
DUP_S = 10.0          # บัตรเดิมสแกนซ้ำภายในกี่วินาที = ไม่ส่งซ้ำ (เครื่องอ่านยิงซ้ำ/มือค้าง)
OFFLINE_AFTER_MS = 2500

REASON = {
    "INVALID_QR": ("บัตรนี้ใช้ไม่ได้", "แจ้งเจ้าหน้าที่ที่จุดนี้"),
    "REVOKED_QR": ("บัตรนี้ถูกยกเลิกแล้ว", "ใช้บัตรใบใหม่ หรือแจ้งเจ้าหน้าที่"),
    "UNKNOWN_STUDENT": ("ไม่พบนักเรียนเจ้าของบัตร", "แจ้งเจ้าหน้าที่ที่จุดนี้"),
    "TOO_EARLY": ("ยังไม่เปิดเช็กชื่อ", "รอถึงเวลาเปิดแล้วสแกนใหม่"),
    "NOT_SCHOOL_DAY": ("วันนี้ไม่ใช่วันเรียน", "ระบบไม่ได้บันทึก"),
    "BAD_TIME": ("เวลาเครื่องไม่ถูกต้อง", "แจ้งเจ้าหน้าที่ให้ตั้งเวลาเครื่อง"),
}


class Station:
    def __init__(self, root: tk.Tk, uplink: Uplink):
        self.root, self.uplink = root, uplink
        self.recent: dict[str, float] = {}
        self.waiting: dict[str, str] = {}  # idempotency_key -> token
        self.reset_job = None

        root.title("FaceScanner จุดสแกนบัตร QR")
        root.configure(bg=BLUE)
        self.panel = tk.Frame(root, bg=BLUE)
        self.panel.pack(fill="both", expand=True)
        self.title = tk.Label(self.panel, font=("Leelawadee UI", 54, "bold"), fg="white", bg=BLUE, wraplength=1100)
        self.title.pack(expand=True, pady=(40, 0))
        self.sub = tk.Label(self.panel, font=("Leelawadee UI", 30), fg="white", bg=BLUE, wraplength=1100)
        self.sub.pack(expand=True, pady=(0, 40))
        self.status = tk.Label(root, font=("Segoe UI", 11), fg="#d0d6e2", bg="#11151d", anchor="w", padx=12)
        self.status.pack(fill="x", side="bottom")
        # ช่องรับข้อความจากเครื่องอ่านบาร์โค้ด (ซ่อนไว้ แต่ต้องมี focus ตลอด)
        self.entry = tk.Entry(root)
        self.entry.place(x=-500, y=-500)
        self.entry.bind("<Return>", self._on_enter)
        root.bind("<Escape>", lambda e: root.destroy())
        root.bind("<FocusIn>", lambda e: self.entry.focus_set())
        self.idle()
        self._tick()

    # ------------------------------------------------------------ แสดงผล
    def show(self, title: str, sub: str, color: str, seconds: float = SHOW_S) -> None:
        for w in (self.root, self.panel, self.title, self.sub):
            w.configure(bg=color)
        self.title.configure(text=title)
        self.sub.configure(text=sub)
        if self.reset_job:
            self.root.after_cancel(self.reset_job)
        self.reset_job = self.root.after(int(seconds * 1000), self.idle) if seconds else None

    def idle(self) -> None:
        self.show("แตะบัตร QR ที่เครื่องอ่าน", "ใช้บัตรของตัวเองเท่านั้น", BLUE, 0)

    def _tick(self) -> None:
        net = {True: "ออนไลน์", False: "ออฟไลน์ (เก็บไว้ในเครื่อง)", None: "กำลังเชื่อมต่อ"}[self.uplink.online]
        self.status.configure(text=f"{datetime.now():%H:%M:%S}    เซิร์ฟเวอร์: {net}    รอส่ง {self.uplink.pending()} รายการ"
                                   f"    {self.uplink.last_error if self.uplink.online is False else ''}")
        self.entry.focus_set()
        self.root.after(1000, self._tick)

    # ------------------------------------------------------------ รับบัตร
    def _on_enter(self, _e=None) -> None:
        raw = self.entry.get()
        self.entry.delete(0, "end")
        self.handle(raw)

    def handle(self, raw: str) -> None:
        token = normalize(raw)
        if not token:
            return
        if not looks_like_token(token):
            self.show("อ่านบัตรไม่ได้", "ใช้บัตร QR ของโรงเรียน แล้วลองใหม่", RED)
            return
        now = time.monotonic()
        if now - self.recent.get(token, -1e9) < DUP_S:
            return
        self.recent = {k: v for k, v in self.recent.items() if now - v < DUP_S}
        self.recent[token] = now
        payload = {"idempotency_key": uuid.uuid4().hex, "method": "QR",
                   "occurred_at": datetime.now().astimezone().isoformat(), "decision": "ACCEPT",
                   "student_id": None, "qr_token": token}
        self.waiting[payload["idempotency_key"]] = token
        self.uplink.submit(payload)
        self.show("กำลังตรวจบัตร", "", GRAY, 0)
        self.root.after(OFFLINE_AFTER_MS, lambda k=payload["idempotency_key"]: self._maybe_offline(k))

    def _maybe_offline(self, key: str) -> None:
        if self.waiting.pop(key, None) is not None:
            # ยังไม่ได้คำตอบ: เก็บในคิวแล้ว ส่งเองเมื่อเชื่อมต่อได้ (ตรวจบัตรที่เซิร์ฟเวอร์ภายหลัง)
            self.show("บันทึกไว้ในเครื่องแล้ว", "ระบบจะส่งเมื่อเชื่อมต่อได้ ถ้าบัตรมีปัญหาครูจะเห็นภายหลัง", AMBER)

    def on_result(self, payload: dict, resp: dict | None) -> None:
        """เรียกจาก thread ของ uplink -> ส่งต่อให้ thread ของ Tk"""
        self.root.after(0, self._show_result, payload, resp)

    def _show_result(self, payload: dict, resp: dict | None) -> None:
        if self.waiting.pop(payload["idempotency_key"], None) is None:
            return  # ผลของรายการเก่าจากคิวออฟไลน์ ไม่ต้องขึ้นจอ
        if resp is None:
            self.show("บันทึกไม่สำเร็จ", "แจ้งเจ้าหน้าที่ที่จุดนี้", RED)
            return
        card = resp.get("card") or {}
        who = card.get("full_name") or ""
        room = " ".join(x for x in (card.get("classroom"), f"เลขที่ {card['roll_no']}" if card.get("roll_no") else "") if x)
        hhmm = datetime.fromisoformat(payload["occurred_at"]).strftime("%H:%M")
        result, code = resp.get("result"), resp.get("code")
        if result == "RECORDED" and code == "PRESENT":
            self.show(who, f"{room}    มาเรียน {hhmm}", GREEN)
        elif result == "RECORDED" and code == "LATE":
            late = resp.get("term_late_count")
            self.show(who, f"{room}    มาสาย {hhmm}" + (f"  (สายเทอมนี้ {late} ครั้ง)" if late else ""), ORANGE)
        elif result == "ALREADY_CHECKED_IN":
            self.show(who, f"{room}    เช็กชื่อแล้ววันนี้", GREEN, 2.5)
        else:
            title, sub = REASON.get(code, ("บันทึกไม่สำเร็จ", f"แจ้งเจ้าหน้าที่ ({code})"))
            self.show(title, sub, RED if code not in ("TOO_EARLY", "NOT_SCHOOL_DAY") else GRAY)


def camera_reader(station: Station, index: int, backend: str, stop: threading.Event) -> None:
    """อ่าน QR จากเว็บแคม แล้วส่งให้ station เหมือนเครื่องอ่านบาร์โค้ด"""
    import cv2

    from facescan.camera import open_camera

    cap = open_camera(index, 1280, 720, 30, backend)
    if not cap.isOpened():
        station.root.after(0, station.show, "เปิดกล้องไม่ได้", f"ตรวจเลขกล้อง ({index})", RED, 0)
        return
    det = cv2.QRCodeDetector()
    while not stop.is_set():
        ok, frame = cap.read()
        if not ok:
            time.sleep(0.05)
            continue
        text, _, _ = det.detectAndDecode(frame)
        if text:
            station.root.after(0, station.handle, text)
        time.sleep(0.03)
    cap.release()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", type=Path)
    ap.add_argument("--camera", type=int, help="ใช้เว็บแคมอ่าน QR แทนเครื่องอ่านบาร์โค้ด")
    ap.add_argument("--fullscreen", action="store_true")
    args = ap.parse_args()
    cfg = load_config(args.config)
    if not cfg.device_token:
        raise SystemExit("[x] ใส่ device_token ใน config.json ก่อน")

    root = tk.Tk()
    root.geometry("1280x720")
    if args.fullscreen:
        root.attributes("-fullscreen", True)
    holder: dict = {}
    uplink = Uplink(cfg.api_url, cfg.device_token, DATA_DIR / "qr_queue.db",
                    lambda p, r: holder["s"].on_result(p, r), verify=cfg.http_verify())
    station = Station(root, uplink)
    holder["s"] = station
    uplink.start()
    stop = threading.Event()
    if args.camera is not None:
        threading.Thread(target=camera_reader, args=(station, args.camera, cfg.backend, stop), daemon=True).start()
    try:
        root.mainloop()
    finally:
        stop.set()
        deadline = time.monotonic() + 3
        while uplink.pending() and time.monotonic() < deadline:
            time.sleep(0.1)
        uplink.running = False


if __name__ == "__main__":
    main()
