"""รวม pipeline: detect -> track -> quality -> embed + liveness (Top-K) -> decide -> payload (ข้อ 3-4 ของเอกสารออกแบบ)

แยกจากกล้อง/จอ เพื่อทดสอบได้และรันแบบ headless ได้
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import datetime

import cv2
import numpy as np

from .config import Config
from .matching import Decision, Gallery, decide
from .tracking import Sample, Track, Tracker
from .vision import assess

RECHECK_S = 0.4     # track ที่ตัดสินแล้ว ดูซ้ำทุกกี่วินาทีว่าคนในกรอบยังเป็นคนเดิม
BLIP_S = 0.5        # เห็นสั้นกว่านี้และไม่มีภาพใช้ได้ = เดินเฉียด/ตรวจจับพลาด ไม่ต้องเตือน
ECHO_S = 3.0        # หลังเพิ่งได้ผล เศษ track ของคนเดิม (หันหน้า/ออกจากภาพ) ไม่ต้องเตือนซ้ำ
ECHO_POS_S = 1.5    # กรณีไม่มีภาพใช้ได้ ดูจากตำแหน่งอย่างเดียว จึงใช้เวลาสั้นกว่า
ECHO_LEN_S = 1.0    # นานกว่านี้น่าจะเป็นคนถัดไป ต้องเตือน
STUCK_S = 5.0       # ยืนนานเท่านี้ยังไม่ผ่าน บอกทางอื่นให้เลย
HINT_HOLD_S = 0.6   # คำแนะนำบนกรอบค้างอย่างน้อยเท่านี้ ไม่ให้กะพริบ

LEARN_MIN = 0.55    # ผ่านแบบมั่นใจมากเท่านั้นจึงส่งหน้าไปเก็บเพิ่ม (เซิร์ฟเวอร์ตรวจซ้ำอีกชั้น)
LEARN_GAP = 0.15
LEARN_LIVE = 0.9
MIN_SPAN_S = 0.4    # เห็นสั้นกว่านี้และภาพไม่พอตัดสิน = ตรวจจับพลาดชั่วขณะ ไม่ต้องเตือน

HINTS = {"small": "เข้ามาใกล้อีกนิด", "turned": "หันหน้ามาทางกล้อง", "blur": "ช้าลงนิด",
         "dark": "แสงน้อยไป", "bright": "แสงจ้าไป"}


@dataclass
class Outcome:
    kind: str                 # ACCEPT / UNCERTAIN / SPOOF / COOLDOWN / MISSED (ภาพไม่พอตัดสิน)
    decision: Decision
    track: Track
    payload: dict | None      # None = ไม่ต้องส่ง
    live: float | None = None  # ค่ากลางคะแนนหน้าจริงของ track
    learn: np.ndarray | None = None  # ใบหน้าที่ควรเก็บเพิ่ม (ผ่านแบบมั่นใจมาก)


def track_liveness(tr: Track) -> float | None:
    vals = [s.live for s in tr.samples if s.live is not None]
    return float(np.median(vals)) if vals else None


class ScanEngine:
    def __init__(self, cfg: Config, detector, recognizer, gallery: Gallery, liveness=None):
        self.cfg = cfg
        self.th = cfg.thresholds
        self.detector = detector
        self.recognizer = recognizer
        self.gallery = gallery
        # liveness = None -> ไม่ตรวจ (cfg.liveness == "off" หรือในเทสต์)
        self.liveness = liveness if cfg.liveness != "off" else None
        self.tracker = Tracker(timeout_s=cfg.track_timeout_s)
        self.cooldown: dict[int, float] = {}
        self.recent: dict[int, tuple[float, np.ndarray, np.ndarray]] = {}  # track ที่ได้ผลแล้ว: เห็นล่าสุด, ใบหน้า, กรอบ
        self.embed_count = 0

    def process(self, frame: np.ndarray, t: float, now: datetime) -> tuple[list[Outcome], list[Track]]:
        th = self.th
        rows = [r for r in self.detector.detect(frame) if r[2] >= th.track_min_px]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        tracks = self.tracker.update([r[:4] for r in rows], t, now)
        outcomes: list[Outcome] = []
        self.recent = {k: r for k, r in self.recent.items() if t - r[0] <= ECHO_S}

        for row, tr in zip(rows, tracks):
            if tr.decided and tr.outcome in ("ACCEPT", "SPOOF"):
                self.recent[tr.id] = (t, tr.ref, tr.box.copy())
            if tr.decided and t - tr.checked_t < RECHECK_S:
                continue
            q = assess(gray, row, th)
            tr.reasons = q.reasons
            if not q.ok:
                if not tr.decided:
                    tr.note = ",".join(q.reasons)
                    tr.rejects.update(q.reasons)
            else:
                # ดูทุกภาพที่คุณภาพผ่าน ไม่ใช่เฉพาะภาพที่ดีพอจะเก็บ ไม่อย่างนั้นการสลับคนจะหลุดสายตา
                emb = self._embed(frame, row)
                if not self._same(tr, emb, t):
                    # เห็นคนละคน 1 ภาพ: ทิ้งภาพนั้น (ไม่เอามาปน) เห็นซ้ำอีกภาพติดกัน: เปลี่ยนคนแล้ว เริ่มนับใหม่
                    # (สลับไปมาหลายครั้งก็เริ่มใหม่ ไม่ให้เก็บภาพสะสมระหว่างที่มีสองหน้าผลัดกัน)
                    tr.odd_n += 1
                    again = tr.odd is not None and float(tr.odd @ emb) >= th.same_person
                    if not again and (tr.decided or tr.odd_n < 2):
                        tr.odd = emb
                        tr.checked_t = t - RECHECK_S  # ดูเฟรมถัดไปทันที
                        continue
                    if not tr.decided and len(tr.samples) >= th.min_frames:
                        prev = replace(tr, samples=list(tr.samples))
                        outcomes.append(self._finish(prev, decide(prev.samples, self.gallery, th), t))
                    tr.restart(t, now, float(row[2]))
                tr.odd = None
                if tr.decided:
                    tr.checked_t = t
                    continue
                if tr.wants_sample(q.score, th.top_k):
                    live = self.liveness.score(frame, row) if self.liveness else None
                    tr.add_sample(Sample(emb, q.score, live), th.top_k)
            if not tr.decided and len(tr.samples) >= th.min_frames:
                d = decide(tr.samples, self.gallery, th)
                tr.note = f"{d.reason} {d.top1:.2f}/{d.top2:.2f} v{d.vote:.1f}" if d.top1 is not None else d.reason
                lv = track_liveness(tr)
                if lv is not None:
                    tr.note += f" L{lv:.2f}"
                # มั่นใจแล้ว ตัดสินทันที (แจ้งผลเร็วขณะยังเดินอยู่) แต่ถ้าคะแนนหน้าจริงยังก้ำกึ่ง เก็บภาพให้ครบก่อน
                if d.accept and (not self._borderline(lv) or len(tr.samples) >= th.top_k):
                    outcomes.append(self._finish(tr, d, t))

        # ออกจากโซนโดยยังไม่มั่นใจ (เฉพาะคนที่เข้ามาใกล้พอ ไม่นับคนที่เดินผ่านไกลๆ)
        for tr in self.tracker.pop_expired(t):
            if not tr.decided and (tr.samples or tr.max_width >= th.face_min_px):
                if not self._ignorable(tr, t):
                    outcomes.append(self._finish(tr, decide(tr.samples, self.gallery, th), t))
        return outcomes, tracks

    # ------------------------------------------------------------ คนเดิมหรือเปล่า
    def _embed(self, frame: np.ndarray, row: np.ndarray) -> np.ndarray:
        self.embed_count += 1
        return self.recognizer.embed(frame, row)

    def _same(self, tr: Track, emb: np.ndarray, t: float) -> bool:
        ref = tr.identity()
        if ref is None or float(ref @ emb) >= self.th.same_person:
            return True
        # ตัดสินไปแล้ว: มุมหน้าเปลี่ยนมากก็ยังเป็นคนเดิมได้ ถ้ายังตรงกับคนที่ลงทะเบียนไว้
        if tr.decided and tr.student_index is not None and tr.gallery_rev == self.gallery.revision:
            return float(self.gallery.student_scores(emb)[tr.student_index]) >= self.th.accept
        return False

    def _ignorable(self, tr: Track, t: float) -> bool:
        ident = tr.identity()
        if ident is None and tr.last_t - tr.first_t < BLIP_S:
            return True
        if len(tr.samples) < self.th.min_frames and tr.last_t - tr.first_t < MIN_SPAN_S:
            return True
        for at, ref, box in self.recent.values():
            if ident is not None:
                # คนหน้าคล้าย (พี่น้อง) ที่เดินตามมาต้องยังได้รับคำเตือน จึงเข้มขึ้นเมื่อมีภาพพอตัดสินแล้ว
                need = self.th.same_person if len(tr.samples) < self.th.min_frames else 0.55
                if float(ref @ ident) >= need:
                    return True
            elif tr.first_t - at <= ECHO_POS_S and tr.last_t - tr.first_t < ECHO_LEN_S:
                d = np.linalg.norm((tr.box[:2] + tr.box[2:4] / 2) - (box[:2] + box[2:4] / 2))
                if d < 1.5 * max(tr.box[2], box[2]):
                    return True
        return False

    def _borderline(self, live: float | None) -> bool:
        if live is None or self.cfg.liveness != "enforce":
            return False
        return abs(live - self.th.liveness_min) < 0.15

    # ------------------------------------------------------------ ผลลัพธ์
    def _finish(self, tr: Track, d: Decision, t: float) -> Outcome:
        tr.ref, tr.checked_t = tr.identity(), t
        tr.decided = True
        live = track_liveness(tr)
        if not d.accept:
            enough = len(tr.samples) >= self.th.min_frames
            tr.outcome = "UNCERTAIN" if enough else "MISSED"
            # ไม่มีภาพใช้ได้เลย = ไม่มีข้อมูลให้เก็บ ไม่ส่งไปรกเซิร์ฟเวอร์
            return Outcome(tr.outcome, d, tr, self._payload(tr, d, "UNCERTAIN", live) if tr.samples else None, live)
        self.recent[tr.id] = (t, tr.ref, tr.box.copy())
        if self.cfg.liveness == "enforce" and live is not None and live < self.th.liveness_min:
            # จำได้ว่าเป็นใคร แต่น่าจะเป็นรูปถ่าย/จอ -> ไม่บันทึก ส่ง event ไว้ให้เจ้าหน้าที่ตรวจ ไม่ตั้ง cooldown
            # (นักเรียนตัวจริงที่โดนตัดสินผิดเดินผ่านใหม่ได้ทันที)
            tr.outcome = "SPOOF"
            return Outcome("SPOOF", d, tr, self._payload(tr, d, "SPOOF_SUSPECT", live), live)
        tr.outcome, tr.name = "ACCEPT", d.display_name or ""
        tr.student_index = next((i for i, e in enumerate(self.gallery.entries) if e.student_id == d.student_id), None)
        tr.gallery_rev = self.gallery.revision
        learn = tr.ref if self._learnable(d, live) else None
        last = self.cooldown.get(d.student_id)
        if last is not None and t - last < self.cfg.cooldown_s:
            return Outcome("COOLDOWN", d, tr, None, live, learn)
        self.cooldown[d.student_id] = t
        return Outcome("ACCEPT", d, tr, self._payload(tr, d, "ACCEPT", live), live, learn)

    def _learnable(self, d: Decision, live: float | None) -> bool:
        # ไม่มีตัวตรวจหน้าจริง = ไม่เก็บ (กันรูปถ่ายถูกเก็บเป็นหน้าของนักเรียน)
        if not self.cfg.learn or live is None or live < max(LEARN_LIVE, self.th.liveness_min):
            return False
        return (d.top1 >= LEARN_MIN and d.top1 - d.top2 >= LEARN_GAP and d.vote >= 1.0
                and d.frames >= self.th.min_frames)

    def hint(self, tr: Track, t: float) -> str:
        """คำบอกสั้น ๆ บนกรอบ ให้คนที่ยืนอยู่รู้ว่าต้องทำอะไร"""
        if tr.decided:
            # ไม่บอกว่าจับได้ว่าเป็นรูป และไม่แสดงชื่อถ้าไม่ผ่าน
            return tr.name if tr.outcome == "ACCEPT" else "แจ้งเจ้าหน้าที่"
        n, need = len(tr.samples), self.th.min_frames
        text = next((HINTS[r] for r in HINTS if r in tr.reasons), None)
        if t - tr.first_t >= STUCK_S and n >= need:
            text = "จำไม่ได้ ใช้ QR หรือแจ้งเจ้าหน้าที่"
        elif text is None:
            text = f"กำลังสแกน {n}/{need}" if n < need else "ยังไม่แน่ใจ มองกล้องตรง ๆ"
        if text != tr.hint_text and t - tr.hint_t >= HINT_HOLD_S:
            tr.hint_text, tr.hint_t = text, t
        return tr.hint_text

    @staticmethod
    def _payload(tr: Track, d: Decision, decision: str, live: float | None) -> dict:
        return {
            "idempotency_key": uuid.uuid4().hex,
            "method": "FACE",
            "occurred_at": tr.first_seen.isoformat(),
            "decision": decision,
            "student_id": d.student_id,
            "top1_score": d.top1,
            "top2_score": d.top2,
            "frames_used": d.frames,
            "liveness_score": None if live is None else round(live, 4),
        }
