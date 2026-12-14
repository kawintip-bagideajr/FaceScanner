"""ลงทะเบียนใบหน้านักเรียน (ทำโดยแอดมิน ต่อหน้านักเรียน หลังได้แบบฟอร์มยินยอมแล้ว)

  python enroll.py --student-code 12345
  python enroll.py --student-code 12345 --record-consent GUARDIAN --consent-doc "แบบฟอร์ม 2569/012"

หน้าจอบอกทีละขั้นว่าให้มองตรง หันซ้าย หันขวา ถอยหลัง ระบบเก็บเฉพาะภาพที่คมและตรงมุม แล้วส่ง "embedding" ไปเซิร์ฟเวอร์
ใช้กล้องตัวจริงที่ประตูได้ผลดีที่สุด (ข้อ 5 ของเอกสารออกแบบ) ไม่มีการบันทึกรูปภาพ

ปุ่ม: Enter = ส่ง (เมื่อครบ หรือได้อย่างน้อย --min-samples ภาพ), n = ข้ามขั้นนี้, r = เริ่มใหม่, q = ยกเลิก
"""
from __future__ import annotations

import argparse
import base64
import getpass
import sys
import time
from dataclasses import replace

import cv2
import httpx

from facescan.lang import t
import numpy as np

from facescan.camera import FrameGrabber, open_camera
from facescan.config import load_config
from facescan.display import BLUE, GREEN, ORANGE, RED, WHITE, GateDisplay
from facescan.enroll_guide import STEPS, YAW_MAX, EnrollGuide
from facescan.vision import Detector, Recognizer, assess

STEP_NAME = {"front": "มองตรง", "left": "หันซ้าย", "right": "หันขวา", "far": "ถอยหลัง"}
STEP_ICON = {"front": "face", "left": "left", "right": "right", "far": "back"}
HELP = {"small": "เข้ามาใกล้อีกนิด", "turned": "หันมากไป หันกลับมาเล็กน้อย", "blur": "อยู่นิ่ง ๆ",
        "dark": "แสงน้อยไป เพิ่มไฟหน้า", "bright": "แสงจ้าไป"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--student-code", required=True)
    ap.add_argument("--username", default="admin")
    ap.add_argument("--min-samples", type=int, default=5)
    ap.add_argument("--record-consent", choices=["GUARDIAN", "STUDENT"])
    ap.add_argument("--consent-doc")
    args = ap.parse_args()
    cfg = load_config()
    th = cfg.thresholds
    api = cfg.api_url.rstrip("/") + "/api/v1"
    http = httpx.Client(timeout=10, verify=cfg.http_verify())

    for left in (2, 1, 0):  # เซิร์ฟเวอร์ล็อกเองถ้าผิด 5 ครั้ง
        r = http.post(f"{api}/auth/login", json={"username": args.username,
                                                   "password": getpass.getpass(t(f"รหัสผ่าน {args.username} (พิมพ์แล้วไม่แสดงบนจอ): ", f"Password for {args.username} (hidden while typing): "))})
        if r.status_code == 200:
            break
        if r.status_code != 401 or not left:
            sys.exit(t(f"[x] เข้าสู่ระบบไม่ได้: {r.text}", f"[x] Login failed: {r.text}"))
        print(t(f"[!] ชื่อผู้ใช้หรือรหัสผ่านไม่ถูก ลองใหม่ได้อีก {left} ครั้ง", f"[!] Wrong username or password, {left} tries left"))
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    students = http.get(f"{api}/admin/students", headers=h).json()
    st = next((s for s in students if s["student_code"] == args.student_code), None)
    if st is None:
        sys.exit(t(f"[x] ไม่พบนักเรียนรหัส {args.student_code}", f"[x] No student with code {args.student_code}"))
    sid = st["id"]
    print(t("[i] นักเรียน: ", "[i] Student: ") + f"{st['student_code']} {st['first_name']} {st['last_name']}")

    consent = http.get(f"{api}/admin/students/{sid}/consent", headers=h).json()
    if not consent["active"]:
        if not args.record_consent:
            sys.exit(t("[x] ยังไม่มีความยินยอม ได้ใบยินยอมแล้วให้ใส่เลขที่ใบยินยอมตอนลงทะเบียน", "[x] No consent recorded: enter the consent form number when enrolling"))
        http.post(f"{api}/admin/students/{sid}/consent", headers=h,
                  json={"granted_by": args.record_consent, "document_ref": args.consent_doc}).raise_for_status()
        print(t("[i] บันทึกความยินยอมแล้ว", "[i] Consent recorded"))
    if consent["template_count"]:
        print(t(f"[!] มีข้อมูลใบหน้าเดิม {consent['template_count']} ชุด จะถูกแทนที่", f"[!] {consent['template_count']} existing face samples will be replaced"))

    detector, recognizer = Detector(cfg.det_width), Recognizer()
    cap = open_camera(cfg.camera, cfg.width, cfg.height, cfg.fps, cfg.backend)
    if not cap.isOpened():
        sys.exit(t(f"[x] เปิดกล้อง {cfg.camera} ไม่ได้ ตรวจสายกล้อง หรือปิดโปรแกรมอื่นที่ใช้กล้องอยู่", f"[x] Cannot open camera {cfg.camera}: check the cable or close other programs using the camera"))
    grab = FrameGrabber(cap, lambda: open_camera(cfg.camera, cfg.width, cfg.height, cfg.fps, cfg.backend))
    grab.start()
    th = replace(th, yaw_max=YAW_MAX)  # ตั้งใจให้หันหน้า จึงรับมุมกว้างกว่าตอนสแกน
    guide = EnrollGuide()
    display = GateDisplay(title="Enroll")
    who = f"{st['student_code']} {st['first_name']} {st['last_name']}"
    last, send, flash, box = -1, False, 0.0, []
    try:
        while True:
            t = time.monotonic()
            seq, frame = grab.latest()
            fresh = frame is not None and seq != last
            if not fresh and not grab.lost:
                key = cv2.waitKey(5) & 0xFF
            elif not fresh:
                key = display.render(None, (), who, "", True, ("กล้องไม่ตอบสนอง", "กำลังเชื่อมต่อใหม่ ตรวจสายกล้อง"))
            else:
                last = seq
                rows = [r for r in detector.detect(frame) if r[2] >= 0.7 * th.face_min_px]
                help_, color = "", WHITE
                if len(rows) > 1:
                    help_, color = "มีหลายหน้าในภาพ ให้เหลือนักเรียนคนเดียว", RED
                elif not rows:
                    help_ = "ไม่เห็นใบหน้า"
                elif not guide.done:
                    row = rows[0]
                    q = assess(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), row, th)
                    if not q.ok:
                        help_, color = next((HELP[r] for r in HELP if r in q.reasons), ""), ORANGE
                    else:
                        r = guide.add(recognizer.embed(frame, row), q.score, q.yaw, q.width, t)
                        if r == "captured":
                            flash = t + 0.3
                        elif r == "other":
                            help_, color = "ดูไม่ใช่คนเดิม ถ้าเปลี่ยนคนให้กด r เริ่มใหม่", RED
                        elif r == "similar":
                            help_ = "ขยับหน้าเล็กน้อย"
                if t < flash or guide.done:
                    color = GREEN
                W = frame.shape[1]
                boxes = [(W - r[0] - r[2], r[1], r[2], r[3], color, help_ if len(rows) == 1 else "", "") for r in rows]
                n = len(guide.kept)
                if guide.done:
                    card = ("ครบแล้ว กด Enter เพื่อบันทึก", f"เก็บได้ {n} ภาพ   กด r ถ้าจะเริ่มใหม่", GREEN, "ok")
                else:
                    tip = help_ or ("ค้างไว้สักครู่" if t < flash + 0.5 else "ทำตามช้า ๆ")
                    card = (guide.step.text, f"ได้ {n} จาก {guide.total} ภาพ   {tip}", BLUE if not help_ else color,
                            STEP_ICON[guide.step.key])
                key = display.render(cv2.flip(frame, 1), boxes, f"ลงทะเบียน {who}   Enter บันทึก   n ข้ามขั้น   r เริ่มใหม่   q ยกเลิก",
                                     steps=([STEP_NAME[s.key] for s in STEPS], guide.index), card=card)
            if key == ord("q") or display.closed():
                break
            if key == ord("r"):
                guide.reset()
            if key == ord("n"):
                guide.skip()
            if key in (13, 10) and (guide.done or len(guide.kept) >= args.min_samples) and guide.kept:
                send = True
                break
    finally:
        grab.stop()
        display.close()

    if not send:
        print(t("[i] ยกเลิก ไม่ได้ส่งข้อมูล", "[i] Cancelled, nothing was sent"))
        return
    body = {"model_version": Recognizer.MODEL_VERSION,
            "embeddings": [base64.b64encode(e.astype(np.float32).tobytes()).decode() for e, _, _ in guide.kept],
            "quality_scores": [s for _, s, _ in guide.kept]}
    r = http.post(f"{api}/admin/students/{sid}/face-templates", headers=h, json=body)
    if r.status_code != 201:
        sys.exit(t("[x] ส่งไม่สำเร็จ: ", "[x] Upload failed: ") + f"{r.status_code} {r.text}")
    out = r.json()
    print(t(f"[OK] บันทึก {out['stored']} ชุด (แทนที่ของเดิม {out['replaced']})", f"[OK] Saved {out['stored']} samples (replaced {out['replaced']})"))
    for w in out["warnings"]:
        print(f"[!] {w}")


if __name__ == "__main__":
    main()
