"""เปิดเซิร์ฟเวอร์ (ใช้แทนคำสั่ง uvicorn ตรง ๆ)

  python -m app.serve                # https ถ้าสร้างใบรับรองแล้ว (python -m app.cli make-cert) ไม่อย่างนั้น http
  python -m app.serve --port 8000

ถ้ายังไม่มีใบรับรอง จะเตือนทุกครั้งที่เปิด เพราะ http ส่งรหัสผ่านแบบไม่เข้ารหัส
"""
from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path

import uvicorn

from .config import settings
from .tls import cert_paths, lan_addresses, make_certs, refresh_reason


def file_log_config(path: str) -> dict:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return {
        "version": 1, "disable_existing_loggers": False,
        "formatters": {"f": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
        "handlers": {"file": {"class": "logging.handlers.RotatingFileHandler", "filename": path, "formatter": "f",
                              "maxBytes": 2_000_000, "backupCount": 5, "encoding": "utf-8"}},
        "loggers": {"uvicorn": {"handlers": ["file"], "level": "INFO", "propagate": False},
                    "facescanner": {"handlers": ["file"], "level": "INFO", "propagate": False}},
    }


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="python -m app.serve")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--http", action="store_true", help="บังคับใช้ http (ไม่แนะนำ)")
    ap.add_argument("--log-file", help="เขียน log ลงไฟล์ (ใช้ตอนเปิดอัตโนมัติ ไม่มีหน้าต่าง)")
    args = ap.parse_args()
    log_config = file_log_config(args.log_file) if args.log_file else uvicorn.config.LOGGING_CONFIG
    paths = None if args.http else cert_paths(settings.data_dir)
    if paths and (why := refresh_reason(settings.data_dir)):
        # ใช้ผู้ออกใบรับรองเดิม เครื่องครูที่ติดตั้งไว้แล้วไม่ต้องทำอะไรเพิ่ม
        make_certs(settings.data_dir)
        print(f"[OK] Server certificate renewed automatically ({why})")
    if paths:
        print("[OK] FaceScanner is running. Teachers open:")
        for h in [socket.gethostname()] + lan_addresses():
            print(f"       https://{h}:{args.port}")
        uvicorn.run("app.main:app", host=args.host, port=args.port, log_config=log_config,
                    ssl_certfile=str(paths[0]), ssl_keyfile=str(paths[1]))
    else:
        print("[!] Using plain http: passwords and data are not encrypted on the network")
        print("    Create a certificate with: python -m app.cli make-cert   then restart")
        uvicorn.run("app.main:app", host=args.host, port=args.port, log_config=log_config)


if __name__ == "__main__":
    main()
