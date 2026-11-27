"""ปรับค่ากันรูปปลอม (liveness) ที่จุดติดตั้งจริง

  python liveness_check.py              # ใช้กล้องตาม config.json (หรือค่าเริ่มต้นถ้ายังไม่มี config.json)
  python liveness_check.py --camera 1

วิธีใช้ (ทำที่ประตูจริง แสงจริง ช่วงเวลาเดียวกับตอนเช้า):
  1. กด r แล้วให้คนจริงเดินผ่านกล้องหลาย ๆ รอบ หลายคน (เก็บคะแนน "หน้าจริง")
  2. กด p แล้วถือรูปพิมพ์ของใบหน้า เดินผ่านกล้อง (เก็บคะแนน "รูปพิมพ์")
  3. กด m แล้วถือมือถือ/แท็บเล็ตที่เปิดรูปหน้าเพื่อน เดินผ่านกล้อง (เก็บคะแนน "จอ")
  4. กด s หยุดเก็บชั่วคราว, กด q จบ แล้วโปรแกรมจะสรุปตารางให้เลือกค่า liveness_min

ตัวเลขบนจอ = คะแนนว่าเป็นหน้าจริง (0-1) ของเฟรมนั้น เฉพาะเฟรมที่คุณภาพผ่านเกณฑ์เดียวกับเครื่องสแกน
"""
from __future__ import annotations

import argparse
import csv
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from facescan.camera import open_camera
from facescan.config import DATA_DIR, Config, load_config
from facescan.liveness import LivenessChecker
from facescan.vision import Detector, assess

LABELS = {ord("r"): "real", ord("p"): "print", ord("m"): "screen"}
TH_NAME = {"real": "หน้าจริง", "print": "รูปพิมพ์", "screen": "จอ"}


def summarize(scores: dict[str, list[float]]) -> None:
    print("\n" + "=" * 64)
    for k, v in scores.items():
        if v:
            a = np.array(v)
            print(f"{TH_NAME[k]:10s} {len(a):5d} เฟรม  เฉลี่ย {a.mean():.2f}  ต่ำสุด 5% = {np.percentile(a, 5):.2f}  "
                  f"สูงสุด 5% = {np.percentile(a, 95):.2f}")
    real = np.array(scores["real"])
    fakes = np.array(scores["print"] + scores["screen"])
    if not len(real):
        print("\nยังไม่มีคะแนนหน้าจริง กด r แล้วให้คนจริงเดินผ่านก่อน")
        return
    print("\nถ้าตั้ง liveness_min เป็น ...   หน้าจริงถูกปฏิเสธ   รูป/จอผ่าน")
    for th in np.arange(0.2, 0.95, 0.05):
        rej = (real < th).mean() * 100
        fa = f"{(fakes >= th).mean() * 100:5.1f}%" if len(fakes) else "   ยังไม่ได้ทดสอบ"
        print(f"   {th:.2f}                       {rej:5.1f}%          {fa}")
    print("\nเลือกค่าที่หน้าจริงถูกปฏิเสธไม่เกินประมาณ 2% และรูป/จอผ่านน้อยที่สุด")
    print("หมายเหตุ: เครื่องสแกนใช้ค่ากลางของหลายเฟรมต่อคน ผลจริงจึงนิ่งกว่าตารางนี้ (ซึ่งนับทีละเฟรม)")
    print("ใส่ค่าที่เลือกใน config.json -> thresholds -> liveness_min")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--camera", type=int)
    ap.add_argument("--config", type=Path)
    args = ap.parse_args()
    try:
        cfg = load_config(args.config)
    except SystemExit:
        cfg = Config()
    cam = cfg.camera if args.camera is None else args.camera

    det, live = Detector(cfg.det_width), LivenessChecker()
    cap = open_camera(cam, cfg.width, cfg.height, cfg.fps, cfg.backend)
    if not cap.isOpened():
        raise SystemExit(f"[x] เปิดกล้อง {cam} ไม่ได้")
    print(__doc__)

    scores: dict[str, list[float]] = {"real": [], "print": [], "screen": []}
    rows_out: list[tuple] = []
    mode: str | None = None
    win = "Liveness check"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(win, 1280, 720)
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.01)
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            for row in det.detect(frame):
                x, y, w, h = (int(v) for v in row[:4])
                q = assess(gray, row, cfg.thresholds)
                if not q.ok:
                    cv2.rectangle(frame, (x, y), (x + w, y + h), (150, 150, 150), 2)
                    cv2.putText(frame, ",".join(q.reasons), (x, max(20, y - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                                (150, 150, 150), 2, cv2.LINE_AA)
                    continue
                s = live.score(frame, row)
                if mode:
                    scores[mode].append(s)
                    rows_out.append((datetime.now().isoformat(timespec="milliseconds"), mode, round(s, 4), int(w)))
                color = (60, 200, 60) if s >= cfg.thresholds.liveness_min else (200, 40, 200)
                cv2.rectangle(frame, (x, y), (x + w, y + h), color, 3)
                cv2.putText(frame, f"{s:.2f}", (x, max(30, y - 10)), cv2.FONT_HERSHEY_SIMPLEX, 1.1, color, 3, cv2.LINE_AA)
            n = {k: len(v) for k, v in scores.items()}
            status = (f"recording: {mode or 'paused'}   real {n['real']}  print {n['print']}  screen {n['screen']}   "
                      f"threshold {cfg.thresholds.liveness_min}   [r]eal [p]rint [m]obile [s]top [q]uit")
            cv2.rectangle(frame, (0, 0), (frame.shape[1], 40), (0, 0, 0), -1)
            cv2.putText(frame, status, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2, cv2.LINE_AA)
            cv2.imshow(win, frame)
            k = cv2.waitKey(1) & 0xFF
            if k == ord("q") or cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                break
            if k in LABELS:
                mode = LABELS[k]
            elif k == ord("s"):
                mode = None
    finally:
        cap.release()
        cv2.destroyAllWindows()

    if rows_out:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        out = DATA_DIR / f"liveness_{datetime.now():%Y%m%d_%H%M%S}.csv"
        with out.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([("time", "label", "score", "face_px"), *rows_out])
        print(f"[i] บันทึกคะแนนไว้ที่ {out}")
    summarize(scores)


if __name__ == "__main__":
    main()
