"""กันรูปถ่าย/จอมือถือ แบบ passive (ข้อ 4 ระดับ 1 ของเอกสารออกแบบ)

ใช้ MiniFASNet 2 ตัวเฉลี่ยกันแบบเดียวกับโปรเจกต์ต้นฉบับ Silent-Face-Anti-Spoofing:
- MiniFASNetV2 ครอปกว้าง 2.7 เท่าของกรอบหน้า
- MiniFASNetV1SE ครอปกว้าง 4.0 เท่า (เห็นขอบรูป/ขอบจอ/มือที่ถือ)
ได้คะแนน 0-1 = ความน่าจะเป็นว่าเป็นหน้าคนจริง

ข้อจำกัด: กันรูปพิมพ์และจอได้ระดับหนึ่ง ไม่ 100% และค่าที่เหมาะขึ้นกับกล้อง/แสงหน้างาน
ต้องปรับ threshold ด้วย liveness_check.py ที่จุดติดตั้งจริง
"""
from __future__ import annotations

import cv2
import numpy as np

from .vision import ensure_model

REAL = 1  # ลำดับคลาสของโมเดล: 0 = รูปพิมพ์, 1 = หน้าจริง, 2 = จอ/วิดีโอ
SIZE = 80


def crop(frame: np.ndarray, box, scale: float, size: int = SIZE) -> np.ndarray:
    """ขยายกรอบหน้ารอบจุดกึ่งกลาง แล้วย่อเป็น size x size (ตามต้นฉบับ: ถ้าเกินขอบภาพให้ลด scale ลง)"""
    H, W = frame.shape[:2]
    x, y, w, h = (float(v) for v in box[:4])
    w, h = max(w, 1.0), max(h, 1.0)
    s = min((H - 1) / h, (W - 1) / w, scale)
    nw, nh = w * s, h * s
    cx, cy = x + w / 2, y + h / 2
    x1, y1 = cx - nw / 2, cy - nh / 2
    # เลื่อนกรอบเข้ามาในภาพแทนการตัดทิ้ง (เหมือนต้นฉบับ) ภาพที่ได้จึงไม่บิดสัดส่วน
    x1 = min(max(0.0, x1), W - 1 - nw)
    y1 = min(max(0.0, y1), H - 1 - nh)
    x1, y1 = int(max(0, x1)), int(max(0, y1))
    x2, y2 = int(min(W - 1, x1 + nw)), int(min(H - 1, y1 + nh))
    return cv2.resize(frame[y1:y2 + 1, x1:x2 + 1], (size, size))


def _softmax(z: np.ndarray) -> np.ndarray:
    e = np.exp(z - z.max(axis=1, keepdims=True))
    return e / e.sum(axis=1, keepdims=True)


class LivenessChecker:
    def __init__(self):
        self.nets = [(cv2.dnn.readNetFromONNX(str(ensure_model("fas_v2"))), 2.7),
                     (cv2.dnn.readNetFromONNX(str(ensure_model("fas_v1se"))), 4.0)]

    def score(self, frame: np.ndarray, row: np.ndarray) -> float:
        """ความน่าจะเป็นว่าเป็นหน้าจริง (0-1) - frame เป็น BGR ภาพเต็ม ไม่ใช่ภาพกลับด้าน"""
        probs = np.zeros(3, np.float32)
        for net, scale in self.nets:
            face = crop(frame, row, scale).astype(np.float32)  # โมเดลรับค่า 0-255 ตรง ๆ ไม่ normalize
            net.setInput(face.transpose(2, 0, 1)[None])
            probs += _softmax(net.forward())[0]
        return float(probs[REAL] / len(self.nets))
