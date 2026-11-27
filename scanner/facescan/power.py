"""ห้ามคอม sleep ช่วงเช็กชื่อ (ทีมกำหนด: ปิดรับสายเมื่อคอม sleep -> ถ้า sleep ช่วงเช้า คนที่มาตรงเวลาจะกลายเป็นขาด)"""
from __future__ import annotations

import sys

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_ES_DISPLAY_REQUIRED = 0x00000002


def set_keep_awake(on: bool) -> bool:
    """ต้องเรียกจากเธรดหลัก (Windows ผูกสถานะกับเธรดที่เรียก)"""
    if sys.platform != "win32":
        return False
    import ctypes

    flags = _ES_CONTINUOUS | ((_ES_SYSTEM_REQUIRED | _ES_DISPLAY_REQUIRED) if on else 0)
    return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
