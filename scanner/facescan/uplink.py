"""ส่ง event ไปเซิร์ฟเวอร์ + คิวออฟไลน์ (SQLite) - เน็ต/เซิร์ฟเวอร์ล่มก็ไม่หาย ส่งซ้ำได้เพราะมี idempotency_key"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx


class Uplink(threading.Thread):
    RETRY_S = 5.0

    def __init__(self, api_url: str, token: str, queue_path: Path,
                 on_result: Callable[[dict, dict | None], None] | None = None,
                 client: httpx.Client | None = None, verify: str | bool = True):
        super().__init__(daemon=True)
        self.base = api_url.rstrip("/") + "/api/v1"
        self.headers = {"X-Device-Token": token}
        self.client = client or httpx.Client(timeout=3.0, verify=verify)
        self.on_result = on_result or (lambda p, r: None)
        queue_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(queue_path), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS queue (key TEXT PRIMARY KEY, payload TEXT, created REAL, attempts INT DEFAULT 0)")
        self.db.commit()
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.running = True
        self.online: bool | None = None
        self.last_error = ""

    # ------------------------------------------------------------ queue
    def submit(self, payload: dict) -> None:
        with self.lock:
            self.db.execute("INSERT OR IGNORE INTO queue (key, payload, created) VALUES (?, ?, ?)",
                            (payload["idempotency_key"], json.dumps(payload), time.time()))
            self.db.commit()
        self.wake.set()

    def pending(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM queue WHERE key NOT LIKE 'learn-%'").fetchone()[0]

    def _next(self) -> tuple[str, dict] | None:
        with self.lock:
            row = self.db.execute("SELECT key, payload FROM queue ORDER BY created LIMIT 1").fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def _remove(self, key: str) -> None:
        with self.lock:
            self.db.execute("DELETE FROM queue WHERE key = ?", (key,))
            self.db.commit()

    # ------------------------------------------------------------ sending
    def send_one(self) -> bool:
        """ส่ง 1 รายการ คืน True ถ้าควรส่งรายการถัดไปต่อทันที"""
        item = self._next()
        if item is None:
            return False
        key, payload = item
        try:
            path = payload.pop("_path", "checkins")  # ส่วนใหญ่เป็นการเช็กชื่อ บางรายการเป็นใบหน้าที่เก็บเพิ่ม
            r = self.client.post(f"{self.base}/scanner/{path}", json=payload, headers=self.headers)
        except httpx.HTTPError as e:
            ssl_err = "CERTIFICATE_VERIFY_FAILED" in str(e) or "certificate" in str(e).lower()
            self.online, self.last_error = False, ("ใบรับรองของเซิร์ฟเวอร์ไม่ถูกต้อง ตรวจไฟล์ server-ca.crt"
                                                   if ssl_err else f"เชื่อมต่อไม่ได้: {type(e).__name__}")
            return False
        if r.status_code == 200:
            try:
                answer = r.json()
                if not isinstance(answer, dict):
                    raise ValueError("not an object")
            except ValueError:
                # ไม่ใช่คำตอบของเซิร์ฟเวอร์เรา (เช่น หน้าล็อกอิน WiFi) ห้ามลบออกจากคิว
                self.online, self.last_error = False, "คำตอบไม่ได้มาจากเซิร์ฟเวอร์ FaceScanner"
                return False
            self.online = True
            self._remove(key)
            if path == "checkins":
                self.on_result(payload, answer)
            return True
        if r.status_code in (401, 403):
            self.online, self.last_error = False, "device token ไม่ถูกต้อง"
            return False
        if 400 <= r.status_code < 500:
            # ข้อมูลผิดรูปแบบ ส่งกี่ครั้งก็ไม่ผ่าน -> ทิ้ง (บันทึก log) ไม่ให้คิวค้าง
            self.last_error = f"server ปฏิเสธ {r.status_code}: {r.text[:200]}"
            print(f"[!] ทิ้ง event {key}: {self.last_error}")
            self._remove(key)
            if path == "checkins":
                self.on_result(payload, None)
            return True
        self.online, self.last_error = False, f"server error {r.status_code}"
        return False

    def run(self) -> None:
        while self.running:
            try:
                if self.send_one():
                    continue
            except Exception as e:  # noqa: BLE001  เธรดส่งข้อมูลต้องไม่ตาย ไม่อย่างนั้นคิวจะค้างทั้งวันโดยไม่มีใครรู้
                self.online, self.last_error = False, f"{type(e).__name__}: {e}"
            self.wake.wait(self.RETRY_S)
            self.wake.clear()

    # ------------------------------------------------------------ gallery / ping
    def fetch_gallery(self, model_version: str) -> dict | None:
        try:
            r = self.client.get(f"{self.base}/scanner/gallery", params={"model_version": model_version},
                                headers=self.headers)
        except httpx.HTTPError:
            return None
        if r.status_code != 200:
            self.last_error = f"โหลด gallery ไม่ได้ ({r.status_code})"
            return None
        return r.json()
