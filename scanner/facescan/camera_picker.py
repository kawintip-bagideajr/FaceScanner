"""หน้าต่างเลือกกล้องตอนติดตั้ง

คำบอกวาดบนภาพเอง (ไม่พึ่งหน้าต่างดำที่อาจแสดงไทยไม่ได้) และคลิกปุ่มบนภาพได้ ไม่ต้องรู้ว่าต้องกด y
"""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import thai_text
from .display import _BOLD, _font_file

W, H = 960, 540
BTN_Y, BTN_H = H - 96, 72
USE = (40, BTN_Y, W // 2 - 20, BTN_Y + BTN_H)        # x1, y1, x2, y2
NEXT = (W // 2 + 20, BTN_Y, W - 40, BTN_Y + BTN_H)


def _overlay(title: str, sub: str, has_next: bool) -> tuple[np.ndarray, np.ndarray]:
    """ภาพคำบอก (BGR) + mask ของส่วนที่ทึบ วาดครั้งเดียวต่อกล้อง"""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    path = _font_file(_BOLD)
    big = ImageFont.truetype(path, 34) if path else ImageFont.load_default()
    small = ImageFont.truetype(path, 22) if path else ImageFont.load_default()
    d.rectangle((0, 0, W, 96), fill=(27, 42, 74, 255))
    thai_text.draw(d, (28, 34), title, big, (255, 255, 255))
    thai_text.draw(d, (28, 74), sub, small, (200, 210, 230))
    d.rounded_rectangle(USE, 18, fill=(30, 158, 84, 255))
    thai_text.draw(d, (USE[0] + 28, (USE[1] + USE[3]) / 2), "ใช้กล้องนี้  (Y)", big, (255, 255, 255))
    if has_next:
        d.rounded_rectangle(NEXT, 18, fill=(70, 80, 95, 255))
        thai_text.draw(d, (NEXT[0] + 28, (NEXT[1] + NEXT[3]) / 2), "ดูกล้องถัดไป  (N)", big, (255, 255, 255))
    rgba = np.array(img)
    return cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2BGR), rgba[:, :, 3] > 0


def _inside(box, x, y) -> bool:
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def pick(cams: list[tuple[int, int, int]], open_cap) -> int:
    """แสดงกล้องทีละตัวจนกว่าจะเลือก คืนเลขกล้อง  cams = [(เลข, กว้าง, สูง)]"""
    win = "FaceScanner camera"
    while True:
        for n, (i, w, h) in enumerate(cams, 1):
            more = len(cams) > 1
            title = f"กล้อง {n} จาก {len(cams)}  ({w}x{h})" if more else f"พบกล้อง 1 ตัว  ({w}x{h})"
            sub = "เห็นภาพประตูหรือหน้าคนชัดไหม ถ้าใช่ กดใช้กล้องนี้" if more else "ภาพชัดดีแล้วกดใช้กล้องนี้"
            over, mask = _overlay(title, sub, more)
            clicked: list[str] = []

            def on_mouse(ev, x, y, *_):
                if ev == cv2.EVENT_LBUTTONUP:
                    if _inside(USE, x, y):
                        clicked.append("y")
                    elif more and _inside(NEXT, x, y):
                        clicked.append("n")

            cap = open_cap(i)
            cv2.namedWindow(win, cv2.WINDOW_AUTOSIZE)
            cv2.setMouseCallback(win, on_mouse)
            try:
                cv2.setWindowProperty(win, cv2.WND_PROP_TOPMOST, 1)  # ไม่ให้จมอยู่หลังหน้าต่างดำ
            except cv2.error:
                pass
            choice = None
            frame = np.zeros((H, W, 3), np.uint8)
            while choice is None:
                ok, f = cap.read()
                if ok and f is not None:
                    frame = cv2.resize(cv2.flip(f, 1), (W, H))
                shown = frame.copy()
                shown[mask] = over[mask]
                cv2.imshow(win, shown)
                k = cv2.waitKey(30) & 0xFF
                if clicked:
                    choice = clicked[0] == "y"
                elif k in (ord("y"), ord("Y"), 13):
                    choice = True
                elif more and k in (ord("n"), ord("N")):
                    choice = False
                elif cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                    choice = not more  # ปิดหน้าต่าง: กล้องเดียวถือว่าใช้ตัวนี้, หลายตัวดูตัวถัดไป
            cap.release()
            cv2.destroyAllWindows()
            if choice:
                return i
