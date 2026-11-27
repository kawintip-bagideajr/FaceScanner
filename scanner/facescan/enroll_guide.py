"""คุมการเก็บภาพลงทะเบียนให้ได้หลายมุม: ถ้าเก็บมุมเดียวทั้งหมด ตอนเดินผ่านจริงคะแนนจะแกว่งและจำไม่ได้บ่อย"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

DIVERSITY_MAX_SIM = 0.97    # กันเก็บเฟรมซ้ำติดกัน (ความหลากหลายมาจากการบังคับมุม)
CONSISTENCY_MIN_SIM = 0.40  # ต้องเป็นคนเดิม (กันคนอื่นแทรกเข้ามา)
MIN_GAP_S = 0.25            # เว้นช่วงระหว่างภาพ
YAW_FRONT, YAW_SIDE, YAW_MAX = 0.07, 0.10, 0.35


@dataclass(frozen=True)
class Step:
    key: str
    text: str
    need: int


STEPS = (Step("front", "มองกล้องตรง ๆ", 3), Step("left", "หันหน้าไปทางซ้ายช้า ๆ", 2),
         Step("right", "หันหน้าไปทางขวาช้า ๆ", 2), Step("far", "ถอยหลังครึ่งก้าว มองกล้อง", 1))
FAR_RATIO = 0.85  # หน้าต้องเล็กลงเหลือไม่เกินเท่านี้ของตอนมองตรง จึงนับว่าถอยแล้ว


class EnrollGuide:
    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.kept: list[tuple[np.ndarray, float, str]] = []
        self.front_w = 0.0
        self.last_t = -1e9
        self.index = 0

    @property
    def step(self) -> Step | None:
        return STEPS[self.index] if self.index < len(STEPS) else None

    @property
    def steps(self) -> int:
        return len(STEPS)

    @property
    def total(self) -> int:
        return sum(s.need for s in STEPS)

    @property
    def done(self) -> bool:
        return self.step is None

    def skip(self) -> None:
        """ข้ามขั้นที่ทำไม่ได้ (เช่น ที่แคบถอยไม่ได้) ยกเว้นหน้าตรงซึ่งต้องมี"""
        if self.step and self.step.key != "front":
            self._next()

    def _next(self) -> None:
        self.index += 1
        self.last_t = -1e9

    def _fits(self, yaw: float, width: float) -> bool:
        # ภาพบนจอเป็นกระจก: จมูกเลื่อนไปทางขวาของภาพดิบ (yaw +) = เจ้าตัวหันไปทางซ้ายของตัวเอง
        k = self.step.key
        if k == "front":
            return abs(yaw) <= YAW_FRONT
        if k == "left":
            return YAW_SIDE <= yaw <= YAW_MAX
        if k == "right":
            return -YAW_MAX <= yaw <= -YAW_SIDE
        return abs(yaw) <= YAW_SIDE and width <= FAR_RATIO * self.front_w

    def add(self, emb: np.ndarray, score: float, yaw: float, width: float, t: float) -> str:
        """คืน: captured / pose (ยังไม่ตรงมุม) / wait / similar / other (คนละคน)"""
        if self.done:
            return "wait"
        if self.kept:
            mean = np.mean([k for k, _, _ in self.kept], axis=0)
            if float(emb @ (mean / (np.linalg.norm(mean) + 1e-9))) < CONSISTENCY_MIN_SIM:
                return "other"
        if not self._fits(yaw, width):
            return "pose"
        if t - self.last_t < MIN_GAP_S:
            return "wait"
        if any(float(emb @ k) > DIVERSITY_MAX_SIM for k, _, _ in self.kept):
            return "similar"
        self.kept.append((emb, float(score), self.step.key))
        self.last_t = t
        if self.step.key == "front":
            self.front_w = max(self.front_w, width)
        if sum(1 for *_, k in self.kept if k == self.step.key) >= self.step.need:
            self._next()
        return "captured"
