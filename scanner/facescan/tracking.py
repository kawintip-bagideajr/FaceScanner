"""ติดตามคนในเฟรม (ข้อ 3.2): 1 คน = 1 track ตั้งแต่เข้าโซนจนออก -> ตัดสินใจครั้งเดียวต่อ track"""
from __future__ import annotations

import itertools
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np


@dataclass(eq=False)  # มี numpy array -> ห้ามเทียบด้วย ==
class Sample:
    emb: np.ndarray
    score: float
    live: float | None = None   # คะแนนหน้าจริง 0-1 (None = ไม่ได้ตรวจ)


@dataclass
class Track:
    id: int
    box: np.ndarray            # x, y, w, h
    first_t: float
    last_t: float
    first_seen: datetime       # เวลาจริงที่เห็นครั้งแรก -> occurred_at (ยุติธรรมกับเส้นตัดสาย)
    hits: int = 1
    max_width: float = 0.0
    samples: list[Sample] = field(default_factory=list)
    decided: bool = False
    outcome: str | None = None  # ACCEPT / UNCERTAIN / SPOOF / MISSED
    note: str = ""              # ข้อความ debug (คะแนนล่าสุด)
    ref: np.ndarray | None = None  # ใบหน้าที่ตัดสินไปแล้ว ไว้ดูว่าคนในกรอบเปลี่ยนหรือยัง
    checked_t: float = 0.0
    odd: np.ndarray | None = None  # ภาพล่าสุดที่ดูเป็นคนละคน รอยืนยันอีกภาพ
    odd_n: int = 0                 # เห็นคนละคนกี่ครั้งแล้วระหว่างเก็บภาพ
    name: str = ""                 # ชื่อเล่นเมื่อผ่านแล้ว
    student_index: int | None = None
    gallery_rev: str = ""
    reasons: list[str] = field(default_factory=list)   # สาเหตุที่ภาพล่าสุดใช้ไม่ได้
    rejects: Counter = field(default_factory=Counter)  # นับสาเหตุทั้งหมด (ใช้ปรับค่าหน้างาน)
    hint_text: str = ""
    hint_t: float = -1e9

    def wants_sample(self, score: float, k: int) -> bool:
        return len(self.samples) < k or score > min(s.score for s in self.samples)

    def identity(self) -> np.ndarray | None:
        """ใบหน้าเฉลี่ยของ track (normalized)"""
        if self.decided or not self.samples:
            return self.ref
        m = np.mean([s.emb for s in self.samples], axis=0)
        return m / (np.linalg.norm(m) + 1e-9)

    def restart(self, t: float, now: datetime, width: float) -> None:
        """คนในกรอบเปลี่ยน (เช่น ยกรูปมาบัง หรือคนถัดไปยืนแทนที่) เริ่มนับใหม่ ไม่เอาภาพสองคนมาปนกัน"""
        self.first_t, self.first_seen, self.hits, self.max_width = t, now, 1, width
        self.samples, self.decided, self.outcome, self.note, self.ref = [], False, None, "", None
        self.odd_n = 0
        self.odd, self.name, self.student_index, self.hint_text, self.hint_t = None, "", None, "", -1e9
        self.rejects = Counter()

    def add_sample(self, s: Sample, k: int) -> None:
        self.samples.append(s)
        if len(self.samples) > k:
            worst = min(range(len(self.samples)), key=lambda i: self.samples[i].score)
            del self.samples[worst]


def iou(a: np.ndarray, b: np.ndarray) -> float:
    ax1, ay1, ax2, ay2 = a[0], a[1], a[0] + a[2], a[1] + a[3]
    bx1, by1, bx2, by2 = b[0], b[1], b[0] + b[2], b[1] + b[3]
    iw = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    ih = max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = iw * ih
    union = a[2] * a[3] + b[2] * b[3] - inter
    return float(inter / union) if union > 0 else 0.0


class Tracker:
    def __init__(self, iou_thr: float = 0.25, timeout_s: float = 0.7):
        self.iou_thr = iou_thr
        self.timeout_s = timeout_s
        self.tracks: dict[int, Track] = {}
        self._ids = itertools.count(1)

    def _affinity(self, t: Track, box: np.ndarray) -> float:
        v = iou(t.box, box)
        if v >= self.iou_thr:
            return v
        # เฟรมเว้นช่วง/เดินเร็ว: ศูนย์กลางใกล้กันพอ ถือว่าคนเดิม (คะแนนต่ำกว่า IoU จริง)
        ca = t.box[:2] + t.box[2:4] / 2
        cb = box[:2] + box[2:4] / 2
        d = float(np.linalg.norm(ca - cb))
        lim = 0.6 * max(t.box[2], box[2])
        return 0.2 * (1 - d / lim) if d < lim else 0.0

    def update(self, boxes: list[np.ndarray], t: float, now: datetime) -> list[Track]:
        """จับคู่กล่องกับ track เดิมแบบ greedy คืน track ของแต่ละกล่อง (ตามลำดับ)"""
        pairs = []
        for ti, tr in self.tracks.items():
            for bi, b in enumerate(boxes):
                a = self._affinity(tr, b)
                if a > 0:
                    pairs.append((a, ti, bi))
        pairs.sort(reverse=True)
        used_t, assigned = set(), {}
        for _, ti, bi in pairs:
            if ti in used_t or bi in assigned:
                continue
            used_t.add(ti)
            assigned[bi] = self.tracks[ti]
        out = []
        for bi, b in enumerate(boxes):
            tr = assigned.get(bi)
            if tr is None:
                tr = Track(next(self._ids), b.copy(), t, t, now)
                self.tracks[tr.id] = tr
            else:
                tr.box, tr.last_t = b.copy(), t
                tr.hits += 1
            tr.max_width = max(tr.max_width, float(b[2]))
            out.append(tr)
        return out

    def pop_expired(self, t: float) -> list[Track]:
        gone = [tr for tr in self.tracks.values() if t - tr.last_t > self.timeout_s]
        for tr in gone:
            del self.tracks[tr.id]
        return gone
