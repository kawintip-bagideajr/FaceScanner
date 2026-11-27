from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
import cv2  # noqa: E402
import numpy as np  # noqa: E402


def open_camera(index: int, width: int, height: int, fps: int, backend: str = "dshow") -> cv2.VideoCapture:
    api = {"dshow": cv2.CAP_DSHOW, "msmf": cv2.CAP_MSMF, "any": cv2.CAP_ANY}[backend]
    cap = cv2.VideoCapture(index, api)
    if cap.isOpened():
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        cap.set(cv2.CAP_PROP_FPS, fps)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


class FrameGrabber(threading.Thread):
    """อ่านกล้องในเธรดแยก เก็บเฉพาะเฟรมล่าสุด (ประมวลผลไม่ทันก็ไม่ค้างคิว)

    reopen: ฟังก์ชันเปิดกล้องใหม่ ใช้เมื่อกล้องหลุดหรือค้างนานกว่า STALE_S
    """

    STALE_S = 3.0
    RETRY_S = 2.0

    def __init__(self, cap: cv2.VideoCapture, reopen=None):
        super().__init__(daemon=True)
        self.cap = cap
        self.reopen = reopen
        self.lock = threading.Lock()
        self.frame: np.ndarray | None = None
        self.seq = 0
        self.running = True
        self.failures = 0
        self.reconnects = 0
        self.last_ok = time.monotonic()
        self.next_try = 0.0

    @property
    def lost(self) -> bool:
        return time.monotonic() - self.last_ok > self.STALE_S

    def run(self) -> None:
        while self.running:
            try:
                ok, f = self.cap.read()
            except cv2.error:
                ok, f = False, None
            if ok and f is not None:
                with self.lock:
                    self.frame, self.seq = f, self.seq + 1
                self.last_ok = time.monotonic()
                continue
            self.failures += 1
            time.sleep(0.02)
            if self.reopen and self.lost and time.monotonic() >= self.next_try:
                self._reconnect()

    def _reconnect(self) -> None:
        self.cap.release()
        try:
            cap = self.reopen()
        except cv2.error:
            cap = None
        if cap is not None:
            self.cap = cap
            if cap.isOpened():
                self.reconnects += 1
        # เปิดได้แต่ยังไม่มีภาพก็ต้องรอ ไม่เปิดปิดรัว ๆ (บางกล้องใช้เวลาตั้งตัว)
        self.next_try = time.monotonic() + self.RETRY_S

    def latest(self) -> tuple[int, np.ndarray | None]:
        with self.lock:
            return self.seq, self.frame

    def stop(self) -> None:
        self.running = False
        self.join(timeout=1)
        self.cap.release()
