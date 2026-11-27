from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from facescan.config import Config, Thresholds  # noqa: E402
from facescan.engine import ScanEngine  # noqa: E402
from facescan.matching import Gallery, GalleryEntry, decide  # noqa: E402
from facescan.tracking import Sample, Tracker  # noqa: E402
from facescan.uplink import Uplink  # noqa: E402

RNG = np.random.default_rng(0)
NOW = datetime(2026, 11, 18, 0, 30, tzinfo=timezone.utc)


def unit(v):
    return (v / np.linalg.norm(v)).astype(np.float32)


BASES = [unit(RNG.normal(size=128)) for _ in range(5)]


def noisy(i, s=0.25):
    return unit(BASES[i] + RNG.normal(scale=s / np.sqrt(128) * 4, size=128))


def gallery(n=5):
    return Gallery([GalleryEntry(i + 100, f"n{i}", np.stack([noisy(i, 0.1) for _ in range(3)])) for i in range(n)])


# ------------------------------------------------------------------ decide
def test_accept_same_person():
    d = decide([Sample(noisy(2), 1) for _ in range(4)], gallery(), Thresholds())
    assert d.accept and d.student_id == 102 and d.reason == "OK"


def test_unknown_person_rejected():
    stranger = unit(RNG.normal(size=128))
    d = decide([Sample(unit(stranger + RNG.normal(scale=0.02, size=128)), 1) for _ in range(4)], gallery(),
               Thresholds())
    assert not d.accept and d.reason == "LOW_SCORE"


def test_few_frames_not_accepted():
    d = decide([Sample(noisy(1), 1)], gallery(), Thresholds(min_frames=3))
    assert not d.accept and d.reason == "FEW_FRAMES"


def test_ambiguous_lookalikes():
    twin = unit(BASES[0] + RNG.normal(scale=0.01, size=128))
    g = Gallery([GalleryEntry(1, "a", BASES[0][None]), GalleryEntry(2, "b", twin[None])])
    d = decide([Sample(noisy(0), 1) for _ in range(4)], g, Thresholds())
    assert not d.accept and d.reason == "AMBIGUOUS"


def test_inconsistent_frames():
    samples = [Sample(noisy(0, 0.05), 1)] * 2 + [Sample(noisy(1, 0.05), 1)] * 2
    th = Thresholds(accept=0.0, margin=0.0)
    d = decide(samples, gallery(), th)
    assert not d.accept and d.reason == "INCONSISTENT"


def test_empty_gallery():
    d = decide([Sample(noisy(0), 1)] * 3, Gallery([]), Thresholds())
    assert not d.accept and d.reason == "NO_GALLERY"


# ------------------------------------------------------------------ tracker
def test_tracker_follows_walking_person_and_expires():
    tr = Tracker(timeout_s=0.5)
    ids = set()
    for i in range(10):  # เดินเข้าหากล้อง กล่องใหญ่ขึ้นเรื่อยๆ
        box = np.array([500 - 5 * i, 300 - 5 * i, 80 + 10 * i, 90 + 11 * i], np.float32)
        ids.add(tr.update([box], i * 0.07, NOW)[0].id)
    assert len(ids) == 1
    assert tr.pop_expired(0.7 + 0.6)[0].id in ids


def test_tracker_two_people():
    tr = Tracker()
    a, b = np.array([100, 100, 100, 100], np.float32), np.array([800, 120, 90, 90], np.float32)
    t1 = tr.update([a, b], 0, NOW)
    t2 = tr.update([b + 3, a + 3], 0.07, NOW)
    assert t1[0].id == t2[1].id and t1[1].id == t2[0].id


def test_track_keeps_top_k():
    tr = Tracker().update([np.array([0, 0, 100, 100], np.float32)], 0, NOW)[0]
    for s in [0.1, 0.9, 0.5, 0.3, 0.8, 0.2]:
        if tr.wants_sample(s, 3):
            tr.add_sample(Sample(np.zeros(2), s), 3)
    assert sorted(x.score for x in tr.samples) == [0.5, 0.8, 0.9]


# ------------------------------------------------------------------ engine (detector/recognizer ปลอม)
class FakeDetector:
    def __init__(self):
        self.box = None

    def detect(self, frame):
        if self.box is None:
            return np.empty((0, 15), np.float32)
        x, y, w, h = self.box
        lm = [x + .3 * w, y + .4 * h, x + .7 * w, y + .4 * h, x + .5 * w, y + .6 * h, x + .35 * w, y + .8 * h,
              x + .65 * w, y + .8 * h]
        return np.array([[x, y, w, h, *lm, 0.9]], np.float32)


class FakeRecognizer:
    def __init__(self, who):
        self.who = who

    def embed(self, frame, row):
        return noisy(self.who, 0.05)


def _textured_frame():
    f = (RNG.integers(60, 200, size=(720, 1280, 3))).astype(np.uint8)  # คมพอให้ผ่าน sharpness
    return f


def test_engine_accepts_once_then_cooldown():
    cfg = Config()
    det = FakeDetector()
    eng = ScanEngine(cfg, det, FakeRecognizer(3), gallery())
    frame = _textured_frame()
    outs = []
    det.box = (500, 200, 150, 170)
    for i in range(6):
        outs += eng.process(frame, i * 0.07, NOW)[0]
    assert [o.kind for o in outs] == ["ACCEPT"]
    assert outs[0].payload["student_id"] == 103 and outs[0].payload["decision"] == "ACCEPT"
    assert outs[0].payload["occurred_at"] == NOW.isoformat()
    # ออกจากโซน แล้วกลับมาใหม่ภายใน cooldown -> ไม่ส่ง event ซ้ำ
    det.box = None
    eng.process(frame, 2.0, NOW)
    det.box = (500, 200, 150, 170)
    outs2 = []
    for i in range(6):
        outs2 += eng.process(frame, 3 + i * 0.07, NOW)[0]
    assert [o.kind for o in outs2] == ["COOLDOWN"] and outs2[0].payload is None


def test_engine_uncertain_when_leaving_unrecognized():
    cfg = Config()
    det = FakeDetector()
    eng = ScanEngine(cfg, det, FakeRecognizer(4), gallery(n=3))  # คนที่ 4 ไม่อยู่ใน gallery
    frame = _textured_frame()
    det.box = (500, 200, 150, 170)
    outs = []
    for i in range(6):
        outs += eng.process(frame, i * 0.07, NOW)[0]
    assert outs == []
    det.box = None
    outs += eng.process(frame, 5.0, NOW)[0]
    assert [o.kind for o in outs] == ["UNCERTAIN"] and outs[0].payload["decision"] == "UNCERTAIN"


# ------------------------------------------------------------------ uplink (offline queue)
def test_uplink_queue_offline_then_online(tmp_path):
    state = {"online": False, "got": []}

    def handler(req):
        if not state["online"]:
            raise httpx.ConnectError("down")
        state["got"].append(req.read())
        return httpx.Response(200, json={"result": "RECORDED", "code": "PRESENT"})

    results = []
    up = Uplink("http://x", "tok", tmp_path / "q.db", lambda p, r: results.append(r),
                client=httpx.Client(transport=httpx.MockTransport(handler)))
    up.submit({"idempotency_key": "k1", "a": 1})
    up.submit({"idempotency_key": "k1", "a": 1})  # ซ้ำ -> ไม่เพิ่ม
    up.submit({"idempotency_key": "k2", "a": 2})
    assert up.pending() == 2
    assert up.send_one() is False and up.online is False and up.pending() == 2
    state["online"] = True
    while up.send_one():
        pass
    assert up.pending() == 0 and len(state["got"]) == 2 and up.online is True
    assert results == [{"result": "RECORDED", "code": "PRESENT"}] * 2


def test_uplink_drops_invalid_payload(tmp_path):
    up = Uplink("http://x", "tok", tmp_path / "q.db",
                client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(422, text="bad"))))
    up.submit({"idempotency_key": "k1"})
    assert up.send_one() is True and up.pending() == 0


def test_uplink_keeps_queue_on_bad_token(tmp_path):
    up = Uplink("http://x", "tok", tmp_path / "q.db",
                client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401))))
    up.submit({"idempotency_key": "k1"})
    assert up.send_one() is False and up.pending() == 1


# ------------------------------------------------------------------ liveness (กันรูปปลอม)
class FakeLiveness:
    def __init__(self, value):
        self.value, self.calls = value, 0

    def score(self, frame, row):
        self.calls += 1
        return self.value


def _walk(eng, det, t0=0.0, n=6):
    det.box = (500, 200, 150, 170)
    outs = []
    for i in range(n):
        outs += eng.process(_textured_frame(), t0 + i * 0.07, NOW)[0]
    det.box = None
    outs += eng.process(_textured_frame(), t0 + 5, NOW)[0]
    return outs


def test_spoof_blocked_in_enforce_mode_then_real_face_passes():
    det, live = FakeDetector(), FakeLiveness(0.1)
    eng = ScanEngine(Config(liveness="enforce"), det, FakeRecognizer(3), gallery(), live)
    outs = _walk(eng, det)
    assert [o.kind for o in outs] == ["SPOOF"]
    p = outs[0].payload
    assert p["decision"] == "SPOOF_SUSPECT" and p["student_id"] == 103 and p["liveness_score"] == 0.1
    # ไม่ตั้ง cooldown: นักเรียนตัวจริงเดินผ่านใหม่แล้วบันทึกได้ทันที
    live.value = 0.9
    outs = _walk(eng, det, t0=10)
    assert [o.kind for o in outs] == ["ACCEPT"] and outs[0].payload["liveness_score"] == 0.9


def test_monitor_mode_records_but_keeps_score():
    det = FakeDetector()
    eng = ScanEngine(Config(liveness="monitor"), det, FakeRecognizer(3), gallery(), FakeLiveness(0.1))
    outs = _walk(eng, det)
    assert [o.kind for o in outs] == ["ACCEPT"]
    assert outs[0].payload["decision"] == "ACCEPT" and outs[0].payload["liveness_score"] == 0.1


def test_liveness_off_skips_model():
    det, live = FakeDetector(), FakeLiveness(0.0)
    eng = ScanEngine(Config(liveness="off"), det, FakeRecognizer(3), gallery(), live)
    outs = _walk(eng, det)
    assert [o.kind for o in outs] == ["ACCEPT"] and live.calls == 0
    assert outs[0].payload["liveness_score"] is None


def test_liveness_uses_median_of_frames():
    from facescan.engine import track_liveness
    tr = Tracker().update([np.array([0, 0, 100, 100], np.float32)], 0, NOW)[0]
    for i, v in enumerate([0.9, 0.05, 0.8, 0.85, 0.1]):
        tr.add_sample(Sample(np.zeros(2), i, v), 5)
    assert track_liveness(tr) == 0.8  # เฟรมแย่ 2 เฟรมไม่ทำให้คนจริงถูกปฏิเสธ


def test_crop_stays_inside_frame():
    from facescan.liveness import crop
    f = np.zeros((720, 1280, 3), np.uint8)
    f[:, :640] = 255
    out = crop(f, np.array([5, 5, 100, 120]), 4.0)  # หน้าอยู่มุมซ้ายบน กรอบขยายแล้วต้องเลื่อนเข้ามา
    assert out.shape == (80, 80, 3)
    big = crop(f, np.array([0, 0, 700, 700]), 4.0)  # กรอบใหญ่กว่าภาพ -> ลด scale ลงเอง
    assert big.shape == (80, 80, 3)


def test_real_models_return_probability():
    from facescan.config import MODEL_DIR
    if not (MODEL_DIR / "MiniFASNetV2.onnx").exists():
        import pytest
        pytest.skip("ยังไม่ได้ดาวน์โหลดโมเดล")
    from facescan.liveness import LivenessChecker
    s = LivenessChecker().score(_textured_frame(), np.array([500, 200, 150, 170], np.float32))
    assert 0.0 <= s <= 1.0


# ------------------------------------------------------------------ บัตร QR
TOKEN = "FS1AAAAAKQAAEXJ5W7ZQ2N6LRMDK3B"[:29]


def _type_in_thai(text: str) -> str:
    """จำลองเครื่องอ่านบาร์โค้ดพิมพ์ตอน Windows ตั้งภาษาไทย (แป้นเกษมณี)"""
    from facescan.qrscan import _SHIFT_TH, _SHIFT_US, _UNSHIFT_TH, _UNSHIFT_US
    us_to_th = {**dict(zip(_UNSHIFT_US, _UNSHIFT_TH)), **dict(zip(_SHIFT_US, _SHIFT_TH))}
    return "".join(us_to_th.get(ch, ch) for ch in text)


def test_qr_normalize_english_and_thai_layout():
    from facescan.qrscan import looks_like_token, normalize
    assert looks_like_token(TOKEN)
    thai = _type_in_thai(TOKEN)
    assert thai != TOKEN and not any("A" <= ch <= "Z" for ch in thai)
    assert normalize(thai) == TOKEN
    assert normalize(" " + TOKEN.lower() + "\r\n") == TOKEN       # caps lock / ช่องว่างท้าย
    assert normalize(_type_in_thai(TOKEN.lower())) == TOKEN       # ไทย + caps lock


def test_qr_rejects_other_codes():
    from facescan.qrscan import looks_like_token, normalize
    for bad in ("https://example.com", "FS1", TOKEN[:-1], TOKEN + "A", "FS1" + "0" * 26, "8851234567890"):
        assert not looks_like_token(normalize(bad))


# ------------------------------------------------------------------ สลับคนในกรอบเดียวกัน (ชูรูปบังหน้า / คนถัดไปยืนแทน)
class SequenceRecognizer:
    """คืนใบหน้าตามลำดับคนที่กำหนดต่อเฟรม"""

    def __init__(self):
        self.who = 0

    def embed(self, _frame, _row):
        return noisy(self.who, 0.1)


def _frames(eng, det, rec, people, t0=0.0):
    det.box, outs = (500, 200, 150, 170), []
    frame = _textured_frame()
    for i, who in enumerate(people):
        rec.who = who
        outs += eng.process(frame, t0 + i * 0.07, NOW)[0]
    det.box = None
    outs += eng.process(frame, t0 + len(people) * 0.07 + 5, NOW)[0]
    return outs


MIXED = ([3, 4, 3], [3, 3, 4, 4, 4], [4, 3, 4, 3, 3], [4, 4, 3, 3], [3, 4] * 5)


@pytest.mark.parametrize("people", MIXED)
def test_two_faces_in_one_track_are_never_merged(people):
    # คนที่ 3 ลงทะเบียนคนเดียว ส่วนคนที่ 4 เป็นรูปคนอื่นที่ถูกชูมาแทนที่ในกรอบเดียวกัน
    g = Gallery([GalleryEntry(103, "n3", np.stack([noisy(3, 0.1) for _ in range(3)]))])
    det, rec = FakeDetector(), SequenceRecognizer()
    eng = ScanEngine(Config(), det, rec, g)
    outs = _frames(eng, det, rec, people)
    for o in outs:  # ภาพในผลเดียวกันต้องเป็นคนเดียวทั้งหมด
        e = np.stack([x.emb for x in o.track.samples]) if o.track.samples else np.empty((0, 128))
        assert not len(e) or (e @ e.T).min() > 0.6
    assert "ACCEPT" not in [o.kind for o in outs]


def test_mixed_track_was_accepted_before_the_fix():
    # ยืนยันว่าเทสต์ข้างบนจับปัญหาได้จริง: ปิดการตรวจใหม่ทั้งสองแล้วต้องผ่านแบบผิด ๆ
    old = Config(thresholds=Thresholds(vote_ratio=0.6, frame_min=-1.0, same_person=-1.0))
    g = Gallery([GalleryEntry(103, "n3", np.stack([noisy(3, 0.1) for _ in range(3)]))])
    det, rec = FakeDetector(), SequenceRecognizer()
    eng = ScanEngine(old, det, rec, g)
    assert [o.kind for o in _frames(eng, det, rec, [3, 4, 3])] == ["ACCEPT"]


def test_next_person_in_same_spot_is_scanned_too():
    # คนแรกผ่านแล้ว คนถัดไปมายืนตำแหน่งเดิมทันที ต้องได้เช็กชื่อด้วย
    det, rec = FakeDetector(), SequenceRecognizer()
    eng = ScanEngine(Config(), det, rec, gallery())
    outs = _frames(eng, det, rec, [1] * 6 + [2] * 14)
    assert [(o.kind, o.decision.student_id) for o in outs] == [("ACCEPT", 101), ("ACCEPT", 102)]


def test_real_face_does_not_lend_liveness_to_a_photo():
    # หน้าจริงของคนอื่น (4) สลับกับรูปของนักเรียน (3): คะแนนหน้าจริงของคนที่ 4 ต้องไม่ช่วยรูป
    det, rec = FakeDetector(), SequenceRecognizer()

    class Live:
        def score(self, _f, _r):
            return 0.95 if rec.who == 4 else 0.05

    g = Gallery([GalleryEntry(103, "n3", np.stack([noisy(3, 0.1) for _ in range(3)]))])
    eng = ScanEngine(Config(), det, rec, g, Live())
    kinds = [o.kind for o in _frames(eng, det, rec, [4, 4, 3, 3, 3, 3])]
    assert "ACCEPT" not in kinds and "SPOOF" in kinds


def test_each_frame_must_match_when_only_one_student_is_enrolled():
    g = Gallery([GalleryEntry(103, "n3", np.stack([noisy(3, 0.1) for _ in range(3)]))])
    s = [Sample(noisy(3, 0.1), 1.0), Sample(noisy(3, 0.1), 1.0), Sample(noisy(4, 0.1), 1.0)]
    d = decide(s, g, Thresholds())
    assert d.top1 > Thresholds().accept and not d.accept and d.reason == "INCONSISTENT"


# ------------------------------------------------------------------ ความนิ่งของผล
def test_accepted_person_turning_away_gives_no_second_result():
    # คนเดิมผ่านแล้วหันหน้า: กรอบขาดเป็นเศษ ต้องไม่ขึ้น "ไม่สำเร็จ" ทับชื่อ
    det, rec = FakeDetector(), SequenceRecognizer()
    eng = ScanEngine(Config(), det, rec, gallery())
    frame, outs = _textured_frame(), []
    rec.who, det.box = 1, (500, 200, 150, 170)
    for i in range(6):
        outs += eng.process(frame, i * 0.07, NOW)[0]
    det.box = None
    eng.process(frame, 1.2, NOW)
    det.box = (520, 210, 150, 170)
    flat = np.full_like(frame, 120)  # ภาพเบลอ: ไม่มีภาพใช้ได้
    for i in range(10):
        outs += eng.process(flat, 1.3 + i * 0.07, NOW)[0]
    det.box = None
    outs += eng.process(frame, 3.0, NOW)[0]
    assert [o.kind for o in outs] == ["ACCEPT"]


def test_blip_without_usable_frame_is_ignored_but_long_stay_is_reported_without_sending():
    det = FakeDetector()
    eng = ScanEngine(Config(), det, FakeRecognizer(1), gallery())
    flat, outs = np.full((720, 1280, 3), 120, np.uint8), []
    det.box = (500, 200, 150, 170)
    outs += eng.process(flat, 0.0, NOW)[0]
    det.box = None
    outs += eng.process(flat, 2.0, NOW)[0]
    assert outs == []
    det.box = (500, 200, 150, 170)
    for i in range(12):
        outs += eng.process(flat, 10 + i * 0.1, NOW)[0]
    det.box = None
    outs += eng.process(flat, 15.0, NOW)[0]
    assert [(o.kind, o.payload) for o in outs] == [("MISSED", None)]
    assert outs[0].track.rejects["blur"] == 12


def test_next_person_without_usable_frame_is_still_told():
    det = FakeDetector()
    eng = ScanEngine(Config(), det, FakeRecognizer(1), gallery())
    frame, flat, outs = _textured_frame(), np.full((720, 1280, 3), 120, np.uint8), []
    det.box = (500, 200, 150, 170)
    for i in range(5):
        outs += eng.process(frame, i * 0.07, NOW)[0]
    det.box = None
    eng.process(frame, 1.2, NOW)
    det.box = (510, 200, 150, 170)  # คนถัดไปเดินตามมาที่เดิม ภาพเบลอตลอด
    for i in range(20):
        outs += eng.process(flat, 1.3 + i * 0.07, NOW)[0]
    det.box = None
    outs += eng.process(frame, 5.0, NOW)[0]
    assert [o.kind for o in outs] == ["ACCEPT", "MISSED"]


def test_standing_unrecognized_gets_told_while_still_there():
    det = FakeDetector()
    eng = ScanEngine(Config(), det, FakeRecognizer(4), gallery(4))
    det.box = (500, 200, 150, 170)
    for i in range(60):
        _, tr = eng.process(_textured_frame(), i * 0.1, NOW)
        text = eng.hint(tr[0], i * 0.1)
    assert text.startswith("จำไม่ได้")


def test_one_odd_frame_does_not_restart_an_accepted_person():
    det, rec = FakeDetector(), SequenceRecognizer()
    eng = ScanEngine(Config(cooldown_s=0), det, rec, gallery())
    outs = _frames(eng, det, rec, [1] * 8 + [4] + [1] * 20)
    assert [(o.kind, o.decision.student_id) for o in outs] == [("ACCEPT", 101)]


def test_borderline_liveness_waits_for_more_frames():
    det, live = FakeDetector(), FakeLiveness(0.75)
    eng = ScanEngine(Config(), det, FakeRecognizer(3), gallery(), live)
    outs = _walk(eng, det, n=8)
    assert [o.kind for o in outs] == ["SPOOF"] and outs[0].decision.frames == 5


def test_hint_tells_what_to_do_and_never_shows_name_before_accept():
    det = FakeDetector()
    eng = ScanEngine(Config(), det, FakeRecognizer(1), gallery())
    det.box = (500, 200, 150, 170)
    _, tr = eng.process(np.full((720, 1280, 3), 120, np.uint8), 0.0, NOW)
    assert eng.hint(tr[0], 0.0) == "ช้าลงนิด"
    _, tr = eng.process(_textured_frame(), 1.0, NOW)
    assert eng.hint(tr[0], 1.0) == "กำลังสแกน 1/3"
    for i in range(4):
        _, tr = eng.process(_textured_frame(), 1.1 + i * 0.07, NOW)
    assert eng.hint(tr[0], 2.0) == "n1"


# ------------------------------------------------------------------ แถบผล
def _b(title, level=2, key=None, t=0.0, seconds=3.0):
    from facescan.display import Banner
    return Banner(title, "", (0, 0, 0), seconds, level, key, t)


def test_failure_never_covers_a_success():
    from facescan.display import BannerQueue
    q = BannerQueue()
    q.push(_b("ชื่อ"), 0.0)
    q.push(_b("จำไม่ได้", level=1, t=0.5), 0.5)
    assert q.active(0.6).title == "ชื่อ"
    assert q.active(1.9).title == "ชื่อ" and q.active(2.1).title == "จำไม่ได้"  # คนที่ไม่ผ่านก็ต้องได้รู้
    q.push(_b("เก่า", level=1, t=2.2), 2.2)
    assert q.active(9.0) is None  # ค้างนานเกินไม่แสดง คนถัดไปจะสับสน


def test_everyone_gets_to_see_their_result():
    from facescan.display import BannerQueue
    q = BannerQueue()
    for i, n in enumerate("ABC"):
        q.push(_b(n, key=n, t=i * 0.1), i * 0.1)
    assert [q.active(x).title for x in (0.3, 1.25, 2.5)] == ["A", "B", "C"]


def test_server_answer_updates_waiting_person_too():
    from facescan.display import BannerQueue
    q = BannerQueue()
    q.push(_b("A", key=1), 0.0)
    q.push(_b("B รอ", key=2, t=0.1), 0.1)
    q.push(_b("B มาเรียน", key=2, t=0.2), 0.2)
    q.push(_b("A มาเรียน", key=1, t=0.3), 0.3)
    assert q.active(0.4).title == "A มาเรียน" and q.active(1.6).title == "B มาเรียน"


# ------------------------------------------------------------------ กล้อง / เธรดส่งข้อมูล
class FakeCap:
    def __init__(self, good=None):
        self.good, self.released = good, False

    def read(self):
        if self.good is None or self.good > 0:
            if self.good:
                self.good -= 1
            return True, np.zeros((4, 4, 3), np.uint8)
        return False, None

    def isOpened(self):
        return not self.released

    def release(self):
        self.released = True


def test_camera_reconnects_by_itself():
    import time

    from facescan.camera import FrameGrabber
    g = FrameGrabber(FakeCap(good=3), lambda: FakeCap())
    g.STALE_S = 0.1
    g.start()
    deadline = time.monotonic() + 3
    while not g.reconnects and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.1)
    assert g.reconnects == 1 and not g.lost and g.latest()[0] > 3
    g.stop()


def test_camera_does_not_reconnect_in_a_tight_loop():
    import time

    from facescan.camera import FrameGrabber
    opened = []
    g = FrameGrabber(FakeCap(good=1), lambda: opened.append(1) or FakeCap(good=0.0))
    g.STALE_S, g.RETRY_S = 0.05, 0.3
    g.start()
    time.sleep(0.75)
    g.stop()
    assert 1 <= len(opened) <= 3 and g.lost


def test_uplink_thread_survives_unexpected_error(tmp_path):
    import time
    calls = []

    def handler(_req):
        calls.append(1)
        return httpx.Response(200, text="not json") if len(calls) == 1 else httpx.Response(200, json={"result": "RECORDED"})

    up = Uplink("http://x", "tok", tmp_path / "q.db", client=httpx.Client(transport=httpx.MockTransport(handler)))
    up.RETRY_S = 0.05
    up.submit({"idempotency_key": "k1"})
    up.start()
    deadline = time.monotonic() + 3
    while len(calls) < 2 and time.monotonic() < deadline:
        up.wake.set(); time.sleep(0.02)
    assert len(calls) >= 2 and up.is_alive()
    up.running = False


# ------------------------------------------------------------------ ลงทะเบียนแบบนำทาง
def test_enroll_guide_requires_every_pose():
    from facescan.enroll_guide import EnrollGuide
    g, t = EnrollGuide(), 0.0

    def feed(yaw, width, who=1, n=6):
        nonlocal t
        out = []
        for _ in range(n):
            t += 0.3
            out.append(g.add(noisy(who, 0.1), 1.0, yaw, width, t))
        return out

    assert "captured" not in feed(0.2, 200)            # ยังไม่ได้มองตรง
    feed(0.0, 200)
    assert g.step.key == "left" and "captured" not in feed(-0.2, 200)
    feed(0.2, 200); feed(-0.2, 200)
    assert g.step.key == "far" and "captured" not in feed(0.0, 195)
    assert set(feed(0.0, 150, who=4)) == {"other"}     # คนอื่นแทรก
    feed(0.0, 150)
    assert g.done and len(g.kept) == g.total == 8


def test_enroll_guide_cannot_skip_front():
    from facescan.enroll_guide import EnrollGuide
    g = EnrollGuide()
    g.skip()
    assert g.step.key == "front"


# ------------------------------------------------------------------ เก็บหน้าเพิ่ม / เศษภาพ
def test_only_very_confident_real_face_is_learned():
    det = FakeDetector()
    outs = _walk(ScanEngine(Config(), det, FakeRecognizer(1), gallery(), FakeLiveness(0.97)), det)
    assert outs[0].kind == "ACCEPT" and outs[0].learn is not None
    assert abs(float(np.linalg.norm(outs[0].learn)) - 1) < 1e-4
    for live, cfg in ((0.85, Config()), (None, Config()), (0.97, Config(learn=False))):
        det = FakeDetector()
        eng = ScanEngine(cfg, det, FakeRecognizer(1), gallery(), FakeLiveness(live) if live else None)
        o = _walk(eng, det)[0]
        assert o.kind == "ACCEPT" and o.learn is None


def test_one_frame_flicker_is_not_reported():
    det = FakeDetector()
    eng = ScanEngine(Config(), det, FakeRecognizer(4), gallery(4))
    det.box = (500, 200, 150, 170)
    outs = eng.process(_textured_frame(), 0.0, NOW)[0]
    det.box = None
    outs += eng.process(_textured_frame(), 2.0, NOW)[0]
    assert outs == []


def test_learn_items_go_to_their_own_endpoint_and_are_not_counted_as_waiting(tmp_path):
    seen = []
    up = Uplink("http://x", "tok", tmp_path / "q.db",
                client=httpx.Client(transport=httpx.MockTransport(
                    lambda r: seen.append(r.url.path) or httpx.Response(200, json={"stored": True}))))
    up.submit({"idempotency_key": "learn-1", "_path": "face-updates", "student_id": 1})
    assert up.pending() == 0
    assert up.send_one() and seen == ["/api/v1/scanner/face-updates"]


def test_learn_answer_is_not_shown_as_checkin(tmp_path):
    got = []
    for status in (200, 422):
        up = Uplink("http://x", "tok", tmp_path / f"q{status}.db", lambda p, r: got.append(p),
                    client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status, json={}))))
        up.submit({"idempotency_key": "learn-1", "_path": "face-updates", "student_id": 1})
        assert up.send_one()
    assert got == []
