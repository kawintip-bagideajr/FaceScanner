"""เทียบกับ gallery 1:N และกฎตัดสินใจ "ไม่มั่นใจ อย่าบันทึก" (ข้อ 3.4-3.5)"""
from __future__ import annotations

import base64
from dataclasses import dataclass

import numpy as np

from .config import Thresholds
from .tracking import Sample


@dataclass
class GalleryEntry:
    student_id: int
    display_name: str
    embeddings: np.ndarray  # (m, d) normalized


class Gallery:
    def __init__(self, entries: list[GalleryEntry], revision: str = ""):
        self.entries = entries
        self.revision = revision
        if entries:
            self.matrix = np.concatenate([e.embeddings for e in entries]).astype(np.float32)
            self.owner = np.concatenate([np.full(len(e.embeddings), i) for i, e in enumerate(entries)])
        else:
            self.matrix = np.empty((0, 0), np.float32)
            self.owner = np.empty(0, int)

    def __len__(self) -> int:
        return len(self.entries)

    @classmethod
    def from_api(cls, data: dict) -> Gallery:
        entries = []
        for s in data.get("students", []):
            embs = np.stack([np.frombuffer(base64.b64decode(e), dtype=np.float32) for e in s["embeddings"]])
            embs = embs / np.linalg.norm(embs, axis=1, keepdims=True)
            entries.append(GalleryEntry(s["student_id"], s["display_name"], embs))
        return cls(entries, data.get("revision", ""))

    def student_scores(self, emb: np.ndarray) -> np.ndarray:
        """คะแนนต่อนักเรียน = ค่าสูงสุดเทียบกับทุก template ของคนนั้น"""
        if not self.entries:
            return np.empty(0, np.float32)
        sims = self.matrix @ emb
        out = np.full(len(self.entries), -1.0, np.float32)
        np.maximum.at(out, self.owner, sims)
        return out


@dataclass
class Decision:
    accept: bool
    student_id: int | None
    display_name: str | None
    top1: float | None
    top2: float | None
    frames: int
    vote: float
    reason: str  # OK / NO_GALLERY / FEW_FRAMES / LOW_SCORE / AMBIGUOUS / INCONSISTENT


def decide(samples: list[Sample], gallery: Gallery, th: Thresholds) -> Decision:
    n = len(samples)
    if not len(gallery) or n == 0:
        return Decision(False, None, None, None, None, n, 0.0, "NO_GALLERY" if not len(gallery) else "FEW_FRAMES")
    embs = np.stack([s.emb for s in samples])
    mean = embs.mean(axis=0)
    mean /= np.linalg.norm(mean) + 1e-9
    sc = gallery.student_scores(mean)
    order = np.argsort(sc)[::-1]
    i1 = int(order[0])
    top1 = float(sc[i1])
    top2 = float(sc[order[1]]) if len(order) > 1 else -1.0
    # ลงทะเบียนคนเดียว argmax ชี้คนนั้นเสมอ จึงต้องดูคะแนนของแต่ละเฟรมด้วย
    per = [gallery.student_scores(e) for e in embs]
    vote = sum(int(np.argmax(p)) == i1 and float(p[i1]) >= th.frame_min for p in per) / n
    e = gallery.entries[i1]

    if n < th.min_frames:
        reason = "FEW_FRAMES"
    elif top1 < th.accept:
        reason = "LOW_SCORE"
    elif top1 - top2 < th.margin:
        reason = "AMBIGUOUS"
    elif vote < th.vote_ratio:
        reason = "INCONSISTENT"
    else:
        reason = "OK"
    return Decision(reason == "OK", e.student_id, e.display_name, top1, top2, n, vote, reason)
