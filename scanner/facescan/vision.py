"""ตรวจจับใบหน้า (YuNet), วัดคุณภาพ, สร้าง embedding (SFace) - ทั้งคู่ใช้ OpenCV ล้วน ไลเซนส์ MIT/Apache-2.0"""
from __future__ import annotations

import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .config import MODEL_DIR, Thresholds
from .lang import t

_ZOO = "https://github.com/opencv/opencv_zoo/raw/main/models/"
_FAS = "https://github.com/yakhyo/face-anti-spoofing/releases/download/weights/"
MODELS = {
    "yunet": ("face_detection_yunet_2023mar.onnx", _ZOO + "face_detection_yunet/face_detection_yunet_2023mar.onnx", 200_000),
    "sface": ("face_recognition_sface_2021dec.onnx", _ZOO + "face_recognition_sface/face_recognition_sface_2021dec.onnx", 30_000_000),
    # กันรูปปลอม: MiniFASNet จาก Silent-Face-Anti-Spoofing (Apache-2.0) แปลงเป็น ONNX โดย yakhyo/face-anti-spoofing
    "fas_v2": ("MiniFASNetV2.onnx", _FAS + "MiniFASNetV2.onnx", 1_500_000),
    "fas_v1se": ("MiniFASNetV1SE.onnx", _FAS + "MiniFASNetV1SE.onnx", 1_500_000),
}


def ensure_model(name: str) -> Path:
    fname, url, min_size = MODELS[name]
    path = MODEL_DIR / fname
    if path.exists() and path.stat().st_size >= min_size:
        return path
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    print(t(f"[i] ดาวน์โหลดโมเดล {fname} ...", f"[i] Downloading model {fname} ..."))
    tmp = path.with_suffix(".part")
    try:
        urllib.request.urlretrieve(url, tmp)
    except Exception as e:  # noqa: BLE001
        sys.exit(t(f"[x] ดาวน์โหลดไม่สำเร็จ: {e}\n    ดาวน์โหลดเองจาก {url}\n    แล้ววางที่ {path}", f"[x] Download failed: {e}\n    Download it from {url}\n    and save it as {path}"))
    if tmp.stat().st_size < min_size:
        tmp.unlink(missing_ok=True)
        sys.exit(f"[x] ไฟล์ {fname} ไม่ถูกต้อง (เล็กเกินไป) - ดาวน์โหลดเองจาก {url}")
    tmp.replace(path)
    return path


class Detector:
    """detect บนภาพย่อ แล้วคืนพิกัดในภาพเต็ม (ข้อ 0.7 ของเอกสารออกแบบ)"""

    def __init__(self, det_width: int = 640, score: float = 0.7):
        self.det = cv2.FaceDetectorYN.create(str(ensure_model("yunet")), "", (320, 320), score, 0.3, 20)
        self.det_width = det_width
        self._size: tuple[int, int] | None = None

    def detect(self, frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        dw = min(self.det_width, w)
        dh = int(round(h * dw / w))
        if self._size != (dw, dh):
            self.det.setInputSize((dw, dh))
            self._size = (dw, dh)
        small = frame if dw == w else cv2.resize(frame, (dw, dh), interpolation=cv2.INTER_AREA)
        _, rows = self.det.detect(small)
        if rows is None:
            return np.empty((0, 15), np.float32)
        rows = rows.copy()
        rows[:, :14] *= w / dw
        return rows


class Recognizer:
    MODEL_VERSION = "sface_2021dec"

    def __init__(self):
        self.rec = cv2.FaceRecognizerSF.create(str(ensure_model("sface")), "")

    def embed(self, frame: np.ndarray, row: np.ndarray) -> np.ndarray:
        aligned = self.rec.alignCrop(frame, row)
        f = self.rec.feature(aligned).flatten().astype(np.float32)
        return f / (np.linalg.norm(f) + 1e-9)


@dataclass
class Quality:
    width: float
    sharpness: float
    brightness: float
    yaw: float
    ok: bool
    score: float
    reasons: list[str] = field(default_factory=list)


def assess(gray: np.ndarray, row: np.ndarray, th: Thresholds) -> Quality:
    x, y, w, h = row[:4]
    lm = row[4:14].reshape(5, 2)
    iod = float(np.linalg.norm(lm[1] - lm[0]))
    yaw = float((lm[2][0] - (lm[0][0] + lm[1][0]) / 2) / iod) if iod > 1 else 9.9
    H, W = gray.shape
    x0, y0, x1, y1 = max(0, int(x)), max(0, int(y)), min(W, int(x + w)), min(H, int(y + h))
    crop = gray[y0:y1, x0:x1]
    if crop.size == 0:
        sharp = bright = 0.0
    else:
        c = cv2.resize(crop, (112, 112), interpolation=cv2.INTER_AREA)
        sharp = float(cv2.Laplacian(c, cv2.CV_64F).var())
        bright = float(c.mean())
    reasons = []
    if w < th.face_min_px:
        reasons.append("small")
    if sharp < th.sharp_min:
        reasons.append("blur")
    if bright < th.bright_min:
        reasons.append("dark")
    elif bright > th.bright_max:
        reasons.append("bright")
    if abs(yaw) > th.yaw_max:
        reasons.append("turned")
    score = (0.4 * min(w / 112.0, 1.5) + 0.3 * min(sharp / 150.0, 1.0)
             + 0.3 * (1.0 - min(abs(yaw) / 0.3, 1.0)))
    return Quality(float(w), sharp, bright, yaw, not reasons, score, reasons)
