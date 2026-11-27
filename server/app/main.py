"""FaceScanner Backend API

รัน:  uvicorn app.main:app --host 0.0.0.0 --port 8000
เอกสาร API: http://localhost:8000/docs
"""
from __future__ import annotations

import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db as dbm
from .config import settings
from .maintenance import Maintenance
from .routers import admin, attendance, auth, backups, exports, faces, leaves, promotion, qrcards, scanner, setup
from .services.attendance import finalize_days
from .tls import tls_dir
from .services.common import get_config, local_today

log = logging.getLogger("facescanner")
mimetypes.add_type("font/woff2", ".woff2")  # Windows registry บางเครื่องไม่รู้จัก woff2


def startup() -> None:
    if dbm.engine is None:
        dbm.init_engine()
    dbm.create_schema()
    with dbm.SessionLocal() as db:
        get_config(db)
        db.commit()
        if settings.finalize_on_startup:
            # ทีมเลือก "ปิดรับสายเมื่อปิดคอม/sleep" -> ปิดยอดวันก่อนหน้าทั้งหมดตอนเปิดระบบ
            closed = finalize_days(db, local_today())
            for c in closed:
                log.info("ปิดยอด %s: ขาด %d ลา %d%s", c.school_date, c.absent_created, c.leave_created,
                         " (ข้าม - ไม่มีการเช็กชื่อ)" if c.skipped else "")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    startup()
    m = Maintenance(local_today()) if settings.maintenance else None
    if m:
        m.start()
    yield
    if m:
        m.stop()


app = FastAPI(title="FaceScanner API", version="0.1.0", lifespan=lifespan)
for r in (auth.router, scanner.router, admin.router, attendance.router, leaves.router, faces.router,
          promotion.router, qrcards.router, setup.router, exports.router, backups.router):
    app.include_router(r, prefix="/api/v1")


@app.get("/ca.crt", include_in_schema=False)
def school_ca():
    """ไฟล์ผู้ออกใบรับรองของโรงเรียน (เป็นข้อมูลสาธารณะ ไม่ใช่กุญแจ) ให้ครูดาวน์โหลดไปติดตั้ง"""
    p = tls_dir(settings.data_dir) / "ca.crt"
    if not p.exists():
        raise HTTPException(404, "ยังไม่ได้สร้างใบรับรอง")
    return FileResponse(p, media_type="application/x-x509-ca-cert", filename="FaceScanner-CA.crt")


_CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
        "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


@app.middleware("http")
async def no_cache_html(request, call_next):
    """index.html ต้องโหลดใหม่ทุกครั้ง ไฟล์ CSS/JS ใช้ ?v= ในนั้นบังคับให้เบราว์เซอร์โหลดเวอร์ชันใหม่หลังอัปเดต"""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.endswith(".html"):
        response.headers["Cache-Control"] = "no-cache"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"  # ข้อมูลนักเรียนไม่ค้างใน cache ของเครื่องที่ใช้ร่วมกัน
    h = response.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    if not request.url.path.startswith("/docs") and request.url.path != "/openapi.json":
        h.setdefault("Content-Security-Policy", _CSP)
    return response


@app.get("/health")
def health() -> dict:
    return {"ok": True}


# หน้าเว็บ (ต้อง mount หลัง API ทุกตัว ไม่อย่างนั้นจะทับ /api)
app.mount("/", StaticFiles(directory=Path(__file__).resolve().parent.parent / "web", html=True), name="web")
