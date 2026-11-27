"""วาดข้อความไทยด้วย Pillow ที่ไม่มีตัวจัดสระ (raqm): วรรณยุกต์ที่อยู่บนสระบนต้องยกขึ้น ไม่อย่างนั้นซ้อนกันจนอ่านไม่ออก"""
from __future__ import annotations

UPPER = set("\u0e31\u0e34\u0e35\u0e36\u0e37\u0e47\u0e4d")        # ั ิ ี ึ ื ็ ํ
TOP = set("\u0e48\u0e49\u0e4a\u0e4b\u0e4c")                       # ่ ้ ๊ ๋ ์
LOWER = set("\u0e38\u0e39\u0e3a")                                 # ุ ู ฺ
TALL = set("\u0e1b\u0e1d\u0e1f\u0e2c")                            # ป ฝ ฟ ฬ (หางยาว)
AM, NIKHAHIT, AA = "\u0e33", "\u0e4d", "\u0e32"
RAISE, LEFT = 0.21, 0.07   # สัดส่วนของขนาดฟอนต์


def _reorder(text: str) -> str:
    # น้ำ = น + ้ + ำ  ->  น + ํ + ้ + า เพื่อให้วรรณยุกต์อยู่เหนือวงกลม
    out: list[str] = []
    for ch in text:
        if ch == AM:
            tone = out.pop() if out and out[-1] in TOP else ""
            out += [NIKHAHIT, *([tone] if tone else []), AA]
        else:
            out.append(ch)
    return "".join(out)


def layout(text: str, font) -> tuple[list[tuple[float, float, str]], float]:
    """ตำแหน่ง (x, dy, ตัวอักษร) เทียบเส้นฐาน และความกว้างรวม"""
    size = getattr(font, "size", 20)
    x, out, base, upper = 0.0, [], "", False
    for ch in _reorder(text):
        if ch in UPPER or ch in TOP:
            dx = -LEFT * size if base in TALL else 0.0
            dy = -RAISE * size if ch in TOP and upper else 0.0
            out.append((x + dx, dy, ch))
            upper = upper or ch in UPPER
        elif ch in LOWER:
            out.append((x, 0.0, ch))
        else:
            out.append((x, 0.0, ch))
            x += font.getlength(ch)
            base, upper = ch, False
    return out, x


def draw(d, xy: tuple[float, float], text: str, font, fill) -> None:
    """วาดโดย xy = ซ้ายสุด, กึ่งกลางแนวตั้ง"""
    if not hasattr(font, "getlength") or not hasattr(font, "size"):
        d.text(xy, text, font=font, fill=fill)
        return
    asc, desc = font.getmetrics()
    baseline = xy[1] + (asc - desc) / 2
    for x, dy, ch in layout(text, font)[0]:
        d.text((xy[0] + x, baseline + dy), ch, font=font, fill=fill, anchor="ls")
