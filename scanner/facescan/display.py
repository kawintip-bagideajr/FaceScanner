"""จอหน้าประตู: ภาพกล้องเต็มจอ (กระจก) + กรอบหน้าพร้อมคำบอก + การ์ดผลตัวใหญ่ภาษาไทย

ออกแบบให้อ่านได้ในเสี้ยววินาทีขณะเดิน: สีของแต่ละผลไม่ซ้ำกัน มีรูปเครื่องหมายกำกับ (ไม่ต้องอ่านสีก็รู้)
OpenCV วาดภาษาไทยไม่ได้ จึงวาดตัวหนังสือด้วย Pillow แล้วเก็บภาพไว้ใช้ซ้ำ
"""
from __future__ import annotations

import os
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import thai_text

# ฟอนต์ของ Windows ก่อน (อยู่ไดรฟ์ไหนก็ได้ตาม WINDIR) แล้วถึงใช้ Sarabun ที่ติดมากับโปรแกรม
# เครื่องบางเครื่อง (เช่น Windows ที่ตัดภาษาเสริมออก) ไม่มีฟอนต์ไทยเลย ถ้าไม่มีสำรองข้อความทั้งจอจะหายหมด
_WIN = Path(os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows") / "Fonts"
_OWN = Path(__file__).resolve().parent.parent / "fonts"
_BOLD = [str(_WIN / "LeelaUIb.ttf"), str(_WIN / "tahomabd.ttf"), str(_OWN / "Sarabun-Bold.ttf"),
         "/usr/share/fonts/truetype/tlwg/Garuda-Bold.ttf"]
_REGULAR = [str(_WIN / "LeelawUI.ttf"), str(_WIN / "tahoma.ttf"), str(_OWN / "Sarabun-Regular.ttf"),
            "/usr/share/fonts/truetype/tlwg/Garuda.ttf"]
if os.environ.get("FS_FONT") == "bundled":  # ใช้ทดสอบหน้าตาบนเครื่องที่ไม่มีฟอนต์ไทย
    _BOLD, _REGULAR = _BOLD[2:], _REGULAR[2:]

# สี (BGR) แต่ละผลไม่ซ้ำกัน: เขียว = บันทึกแล้ว, อำพัน = มาสาย, ฟ้า = ลองอีกครั้ง, แดง = ไม่ผ่าน
GREEN, ORANGE, RED, BLUE = (84, 158, 30), (22, 165, 242), (59, 59, 217), (216, 111, 58)
GRAY, PURPLE, WHITE, NAVY = (120, 110, 100), (200, 40, 200), (255, 255, 255), (74, 42, 27)
DARK_TEXT = (0, 30, 43)

# ความสำคัญของการ์ดผล: ผลที่สำคัญน้อยกว่าทับผลที่กำลังแสดงอยู่ไม่ได้
MISS, RESULT = 1, 2
MIN_SHOW_S = 1.2    # ผลของแต่ละคนค้างอย่างน้อยเท่านี้ ก่อนแสดงคนถัดไป
MISS_AFTER_S = 2.0  # ผลไม่ผ่านของคนถัดไป รอให้ชื่อคนที่ผ่านค้างนานกว่านั้น
MAX_WAIT_S = 4.0    # รอคิวนานกว่านี้ไม่แสดงแล้ว (คนเดินผ่านไปแล้ว)
SLIDE_S = 0.16      # การ์ดเลื่อนขึ้น ให้สายตาจับได้ว่ามีผลใหม่
RECENT_S = 25.0     # รายชื่อ "เพิ่งเช็กชื่อ" ค้างกี่วินาที

TOP_H, PAD, CARD_H, RADIUS = 96, 28, 200, 30


def _font_file(cands: list[str]) -> str | None:
    return next((p for p in cands if Path(p).exists()), None)


@dataclass
class Banner:
    title: str
    subtitle: str
    color: tuple[int, int, int]
    seconds: float
    level: int
    key: object
    created: float
    icon: str = ""
    shown: float = 0.0

    @property
    def until(self) -> float:
        return self.shown + self.seconds


class BannerQueue:
    """เลือกว่าจะแสดงผลไหน: หลายคนเดินผ่านพร้อมกันต้องได้เห็นผลของตัวเองทุกคน"""

    def __init__(self):
        self.current: Banner | None = None
        self.waiting: deque[Banner] = deque(maxlen=6)

    def push(self, b: Banner, now: float) -> None:
        cur = self.active(now)
        if cur is not None and b.key is not None and b.key == cur.key:
            b.shown, self.current = cur.shown, b  # อัปเดตผลของคนเดิม (กำลังบันทึก -> มาเรียน) ไม่ต้องเลื่อนการ์ดใหม่
            b.seconds += now - cur.shown
            return
        for i, w in enumerate(self.waiting):
            if b.key is not None and w.key == b.key:
                b.created = w.created
                self.waiting[i] = b
                return
        if cur is None or b.level > cur.level or (b.level == cur.level and now - cur.shown >= MIN_SHOW_S):
            b.shown, self.current = now, b
        else:  # ต่อคิว ไม่ทับชื่อคนที่เพิ่งผ่าน แต่ก็ไม่ทิ้ง: คนที่สแกนไม่ผ่านต้องได้รู้
            self.waiting.append(b)

    def active(self, now: float) -> Banner | None:
        cur = self.current
        if cur is not None and now >= cur.until:
            cur = self.current = None
        while self.waiting and now - self.waiting[0].created > MAX_WAIT_S:
            self.waiting.popleft()
        hold = MISS_AFTER_S if cur and self.waiting and self.waiting[0].level < cur.level else MIN_SHOW_S
        if self.waiting and (cur is None or now - cur.shown >= hold):
            b = self.waiting.popleft()
            b.shown, self.current = now, b
            return b
        return self.current


def _text_color(bg) -> tuple[int, int, int]:
    b, g, r = bg
    return DARK_TEXT if 0.299 * r + 0.587 * g + 0.114 * b > 165 else WHITE


class Sprite:
    """ภาพ BGRA ที่เตรียมไว้แล้ว: ส่วนทึบคัดลอกตรง ๆ เฉพาะขอบโค้ง/เงาที่ต้องผสมสี (เร็วพอสำหรับคอม i3)"""

    def __init__(self, bgra: np.ndarray):
        self.bgr = np.ascontiguousarray(bgra[..., :3])
        a = bgra[..., 3]
        self.solid = a == 255
        self.soft = (a > 0) & (a < 255)
        self.alpha = a.astype(np.float32)[..., None] / 255.0
        self.shape = bgra.shape

    def __getitem__(self, item):  # ให้โค้ดเดิมที่อ่าน .shape / [..., 3] ใช้ได้
        return np.dstack([self.bgr, (self.alpha * 255).astype(np.uint8)])[item]


def _blend(canvas: np.ndarray, img, x: int, y: int) -> None:
    """วางภาพลงบน canvas (ตัดส่วนที่ล้นขอบ)"""
    sp = img if isinstance(img, Sprite) else Sprite(img)
    H, W = canvas.shape[:2]
    h, w = sp.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x0 >= x1 or y0 >= y1:
        return
    sy, sx = slice(y0 - y, y1 - y), slice(x0 - x, x1 - x)
    dst = canvas[y0:y1, x0:x1]
    np.copyto(dst, sp.bgr[sy, sx], where=sp.solid[sy, sx][..., None])
    ys, xs = np.nonzero(sp.soft[sy, sx])
    if len(ys):
        a = sp.alpha[sy, sx][ys, xs]
        dst[ys, xs] = (dst[ys, xs] * (1 - a) + sp.bgr[sy, sx][ys, xs] * a).astype(np.uint8)


class GateDisplay:
    def __init__(self, width: int = 1280, height: int = 720, fullscreen: bool = False, window: bool = True,
                 title: str = "FaceScanner"):
        self.w, self.h = width, height
        self.win = title if window else None
        if self.win:
            cv2.namedWindow(self.win, cv2.WINDOW_NORMAL)
            if fullscreen:
                cv2.setWindowProperty(self.win, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
            else:
                cv2.resizeWindow(self.win, width, height)
        self._bold, self._regular = _font_file(_BOLD), _font_file(_REGULAR)
        if not self._bold:
            print("[!] No Thai font found (scanner\\fonts missing?) - Thai text will not show")
        self._fonts: dict[tuple[bool, int], ImageFont.ImageFont] = {}
        self.banners = BannerQueue()
        self.recent: deque[tuple[float, str, str, tuple]] = deque(maxlen=4)
        self._cache: OrderedDict[tuple, np.ndarray] = OrderedDict()
        a = (np.linspace(0.78, 0.0, TOP_H)[:, None, None] * 256).astype(np.uint16)
        self._shade_inv = 256 - a
        self._shade_add = (a * np.array(NAVY, np.uint16)).astype(np.uint16)

    # ------------------------------------------------------------ ใช้จากภายนอก
    def show_result(self, title: str, subtitle: str, color, seconds: float = 3.0, *, level: int = RESULT,
                    key: object = None, icon: str = "") -> None:
        now = time.monotonic()
        self.banners.push(Banner(title, subtitle, color, seconds, level, key, now, icon), now)

    def add_recent(self, name: str, when: str, color) -> None:
        """รายชื่อคนที่เพิ่งบันทึก มุมขวาบน ให้คนที่เดินเลยไปก่อนเห็นผลได้ย้อนดู"""
        self.recent.appendleft((time.monotonic(), name, when, color))

    # ------------------------------------------------------------ วาดชิ้นส่วน (เก็บไว้ใช้ซ้ำ)
    def font(self, size: int, bold: bool = True):
        key = (bold, size)
        if key not in self._fonts:
            path = self._bold if bold else (self._regular or self._bold)
            self._fonts[key] = ImageFont.truetype(path, size) if path else ImageFont.load_default()
        return self._fonts[key]

    def _cached(self, key: tuple, make) -> np.ndarray:
        img = self._cache.get(key)
        if img is None:
            img = self._cache[key] = make()
            if len(self._cache) > 200:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(key)
        return img

    @staticmethod
    def _to_bgra(img: Image.Image) -> Sprite:
        return Sprite(cv2.cvtColor(np.asarray(img), cv2.COLOR_RGBA2BGRA))

    def _fit(self, text: str, max_w: float, sizes: tuple[int, ...], bold: bool = True):
        for s in sizes:
            f = self.font(s, bold)
            if thai_text.layout(text, f)[1] <= max_w:
                return f
        return self.font(sizes[-1], bold)

    def _icon(self, d: ImageDraw.ImageDraw, kind: str, cx: float, cy: float, r: float, fg) -> None:
        fg = fg[::-1]
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=fg, width=max(4, int(r * 0.11)))
        k, lw = r / 60, max(6, int(r * 0.18))
        if kind == "ok":
            d.line([(cx - 28 * k, cy + 2 * k), (cx - 7 * k, cy + 24 * k), (cx + 30 * k, cy - 22 * k)], fill=fg,
                   width=lw, joint="curve")
        elif kind == "no":
            for s in (1, -1):
                d.line([(cx - 22 * k, cy - 22 * s * k), (cx + 22 * k, cy + 22 * s * k)], fill=fg, width=lw)
        elif kind == "retry":
            d.arc((cx - 26 * k, cy - 26 * k, cx + 26 * k, cy + 26 * k), 300, 220, fill=fg, width=lw)
            ax, ay = cx + 13 * k, cy - 22.5 * k
            d.polygon([(ax - 4 * k, ay - 14 * k), (ax + 16 * k, ay + 2 * k), (ax - 6 * k, ay + 12 * k)], fill=fg)
        elif kind in ("left", "right"):
            s = -1 if kind == "left" else 1
            d.line([(cx - 24 * s * k, cy), (cx + 22 * s * k, cy)], fill=fg, width=lw)
            d.polygon([(cx + 30 * s * k, cy), (cx + 8 * s * k, cy - 20 * k), (cx + 8 * s * k, cy + 20 * k)], fill=fg)
        elif kind == "back":  # ถอยหลัง: ลูกศรชี้ลง
            d.line([(cx, cy - 24 * k), (cx, cy + 18 * k)], fill=fg, width=lw)
            d.polygon([(cx, cy + 30 * k), (cx - 20 * k, cy + 8 * k), (cx + 20 * k, cy + 8 * k)], fill=fg)
        elif kind == "face":
            d.ellipse((cx - 22 * k, cy - 28 * k, cx + 22 * k, cy + 28 * k), outline=fg, width=max(4, lw // 2))
            for ex in (-9, 9):
                d.ellipse((cx + ex * k - 4 * k, cy - 8 * k, cx + ex * k + 4 * k, cy), fill=fg)
        else:  # warn
            d.line([(cx, cy - 30 * k), (cx, cy + 6 * k)], fill=fg, width=lw)
            d.ellipse((cx - 7 * k, cy + 18 * k, cx + 7 * k, cy + 32 * k), fill=fg)

    def _card(self, title: str, subtitle: str, color, icon: str, alpha: int = 255) -> np.ndarray:
        def make():
            w, h = self.w - 2 * PAD, CARD_H
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle((0, 0, w - 1, h - 1), RADIUS, fill=(*color[::-1], alpha))
            fg = _text_color(color)
            x = 44
            if icon:
                self._icon(d, icon, 44 + 62, h / 2, 62, fg)
                x = 44 + 124 + 36
            room = w - x - 40
            thai_text.draw(d, (x, 78), title, self._fit(title, room, (92, 80, 68, 56)), fg[::-1])
            thai_text.draw(d, (x, 152), subtitle, self._fit(subtitle, room, (40, 34, 28), bold=False), fg[::-1])
            return self._to_bgra(img)
        return self._cached(("card", title, subtitle, color, icon, alpha), make)

    def _pill(self, text: str, color, size: int = 26, progress: float | None = None, alpha: int = 255) -> np.ndarray:
        def make():
            f = self.font(size)
            tw = thai_text.layout(text, f)[1]
            h = int(size * 1.75) + (8 if progress is not None else 0)
            w = int(tw) + 36
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle((0, 0, w - 1, h - 1), h // 2 if progress is None else 14, fill=(*color[::-1], alpha))
            fg = _text_color(color)[::-1]
            thai_text.draw(d, (18, size * 0.88), text, f, fg)
            if progress is not None:  # แถบความคืบหน้าการสแกน
                y = h - 12
                d.rounded_rectangle((18, y, w - 18, y + 5), 3, fill=(*fg, 90))
                if progress > 0:
                    d.rounded_rectangle((18, y, 18 + (w - 36) * min(progress, 1.0), y + 5), 3, fill=(*fg, 255))
            return self._to_bgra(img)
        return self._cached(("pill", text, color, size, None if progress is None else round(progress, 2), alpha), make)

    def _text(self, text: str, size: int, bold: bool = True, color=WHITE) -> np.ndarray:
        def make():
            f = self.font(size, bold)
            w = int(thai_text.layout(text, f)[1]) + 8
            img = Image.new("RGBA", (max(w, 1), int(size * 1.6)), (0, 0, 0, 0))
            thai_text.draw(ImageDraw.Draw(img), (2, size * 0.8), text, f, (*color[::-1], 255))
            return self._to_bgra(img)
        return self._cached(("text", text, size, bold, color), make)

    def _steps(self, names: list[str], current: int) -> np.ndarray:
        def make():
            f = self.font(22)
            widths = [thai_text.layout(n, f)[1] + 64 for n in names]
            w, h = int(sum(widths) + 12 * (len(names) - 1)), 48
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            x = 0
            for i, (n, cw) in enumerate(zip(names, widths)):
                done, now_ = i < current, i == current
                bg = GREEN if done else WHITE if now_ else NAVY
                fg = WHITE if done else NAVY if now_ else (210, 200, 190)
                d.rounded_rectangle((x, 0, x + cw, h - 1), 24, fill=(*bg[::-1], 255))
                d.ellipse((x + 12, 12, x + 36, 36), fill=(*fg[::-1], 255))
                if done:  # วาดเอง ฟอนต์ไทยบางตัวไม่มีเครื่องหมายถูก
                    d.line([(x + 18, 24), (x + 22, 29), (x + 30, 19)], fill=(*bg[::-1], 255), width=3)
                else:
                    d.text((x + 24, 24), str(i + 1), font=self.font(16), fill=(*bg[::-1], 255), anchor="mm")
                thai_text.draw(d, (x + 46, 24), n, f, (*fg[::-1], 255))
                x += cw + 12
            return self._to_bgra(img)
        return self._cached(("steps", tuple(names), current), make)

    # ------------------------------------------------------------ ประกอบภาพ
    def _camera(self, canvas: np.ndarray, frame: np.ndarray) -> tuple[float, float, float]:
        """ภาพกล้องเต็มจอ (ตัดขอบแทนการเว้นขอบดำ) คืน scale และตำแหน่งเพื่อวางกรอบหน้า"""
        fh, fw = frame.shape[:2]
        s = max(self.w / fw, self.h / fh)
        nw, nh = int(round(fw * s)), int(round(fh * s))
        ox, oy = (self.w - nw) // 2, (self.h - nh) // 2
        img = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
        canvas[:] = img[-oy:-oy + self.h, -ox:-ox + self.w]
        return s, ox, oy

    def _box(self, canvas, x0, y0, x1, y1, color, text, debug, progress) -> None:
        L = int(0.24 * min(x1 - x0, y1 - y0))
        for (cx, cy, dx, dy) in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
            cv2.line(canvas, (cx, cy), (cx + dx * L, cy), color, 6, cv2.LINE_AA)
            cv2.line(canvas, (cx, cy), (cx, cy + dy * L), color, 6, cv2.LINE_AA)
        if text:
            pill = self._pill(text, color, 26, progress)
            px = (x0 + x1) // 2 - pill.shape[1] // 2
            py = y0 - pill.shape[0] - 12
            if py < TOP_H - 20:  # ชิดขอบบนเกินไป ย้ายไปใต้กรอบ
                py = y1 + 12
            _blend(canvas, pill, max(PAD, min(px, self.w - PAD - pill.shape[1])), py)
        if debug:
            org = (max(0, x0), min(self.h - 6, y1 + 26))
            cv2.putText(canvas, debug, org, cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 4, cv2.LINE_AA)
            cv2.putText(canvas, debug, org, cv2.FONT_HERSHEY_SIMPLEX, 0.5, WHITE, 1, cv2.LINE_AA)

    def compose(self, frame: np.ndarray | None, boxes=(), status: str = "", idle: str | tuple[str, str] = "",
                status_bad: bool = False, alert: tuple[str, str] | None = None,
                steps: tuple[list[str], int] | None = None, clock: str | None = None,
                card: tuple[str, str, tuple, str] | None = None) -> np.ndarray:
        """boxes = [(x, y, w, h, สี BGR, ข้อความ, ข้อความ debug[, ความคืบหน้า 0-1])] พิกัดในภาพ frame ที่พลิกแล้ว"""
        now = time.monotonic()
        canvas = np.empty((self.h, self.w, 3), np.uint8)
        if frame is None:
            canvas[:] = (48, 32, 22)
        else:
            s, ox, oy = self._camera(canvas, frame)
            for b in boxes:
                x, y, w, h, color, text, debug = b[:7]
                progress = b[7] if len(b) > 7 else None
                pts = [int(v) for v in (ox + x * s, oy + y * s, ox + (x + w) * s, oy + (y + h) * s)]
                self._box(canvas, *pts, color, text, debug, progress)

        # แถบบน: สถานะซ้าย นาฬิกาตัวใหญ่ขวา
        top = canvas[:TOP_H]
        top[:] = ((top.astype(np.uint16) * self._shade_inv + self._shade_add) >> 8).astype(np.uint8)
        clock = clock if clock is not None else time.strftime("%H:%M")
        ck = self._text(clock, 52)
        _blend(canvas, ck, self.w - PAD - ck.shape[1], 10)
        if status:
            pill = self._pill(status, RED if status_bad else NAVY, 20, alpha=255)
            if pill.shape[1] > self.w - 300:  # ข้อความ debug ยาว: ลดขนาด
                pill = self._pill(status, RED if status_bad else NAVY, 14, alpha=255)
            _blend(canvas, pill, PAD, 22)
        if steps:
            st = self._steps(*steps)
            _blend(canvas, st, (self.w - st.shape[1]) // 2, TOP_H - 10)

        # เพิ่งเช็กชื่อ (มุมขวา ใต้นาฬิกา)
        y = TOP_H + 6
        for t, name, when, color in list(self.recent):
            if now - t > RECENT_S:
                continue
            p = self._pill(f"{name}  {when}", color, 22, alpha=255)
            _blend(canvas, p, self.w - PAD - p.shape[1], y)
            y += p.shape[0] + 8

        # การ์ดล่าง: แจ้งเตือน > ผล > คำแนะนำตอนว่าง
        b = self.banners.active(now)
        fixed, card, rise = card, None, 1.0
        if alert:
            card = self._card(*alert, RED, "warn")
        elif fixed:  # การ์ดที่ผู้เรียกกำหนดเอง (หน้าลงทะเบียน) ไม่ต้องเลื่อน
            card = self._card(*fixed)
        elif b:
            card = self._card(b.title, b.subtitle, b.color, b.icon)
            rise = min(1.0, (now - b.shown) / SLIDE_S)
        elif idle:
            t, sub = idle if isinstance(idle, tuple) else (idle, "")
            card = self._idle(t, sub)
        if card is not None:
            ease = 1 - (1 - rise) ** 3
            y = self.h - PAD - card.shape[0] + int((1 - ease) * (card.shape[0] + PAD))
            _blend(canvas, card, PAD, y)
        return canvas

    def _idle(self, title: str, sub: str) -> np.ndarray:
        def make():
            w, h = self.w - 2 * PAD, 120
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle((0, 0, w - 1, h - 1), 26, fill=(*NAVY[::-1], 255))
            self._icon(d, "face", 70, h / 2, 36, WHITE)
            thai_text.draw(d, (128, 44 if sub else h / 2), title, self.font(40), (255, 255, 255, 255))
            if sub:
                thai_text.draw(d, (128, 88), sub, self.font(26, bold=False), (225, 230, 240, 255))
            return self._to_bgra(img)
        return self._cached(("idle", title, sub), make)

    def render(self, *a, **k) -> int:
        cv2.imshow(self.win, self.compose(*a, **k))
        return cv2.waitKey(1) & 0xFF

    def closed(self) -> bool:
        return cv2.getWindowProperty(self.win, cv2.WND_PROP_VISIBLE) < 1

    def close(self) -> None:
        cv2.destroyAllWindows()
