"""세그먼트 경계에서 녹음이 비지 않음.

- #3: 마이크·시스템 장치를 조각마다 닫았다 다시 열지 않습니다. 열어 둔 채 블록 경계에서 WAV 파일만
  바꿉니다(rotate) — 샘플이 하나도 빠지지 않고, 다시 여는 1~2초도 잃지 않습니다.
- #1: 합치기(mux)·업로드(on_segment_done)는 녹음 루프 밖(순서를 지키는 작업자 하나)에서 합니다 —
  다음 세그먼트 녹화가 앞 세그먼트 마무리를 기다리지 않습니다. run() 은 마무리가 다 끝난 뒤 돌아옵니다.
"""

from __future__ import annotations

import contextlib
import threading
import time as real_time
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from syncnote.paths import Layout
from syncnote.recorder import session as sess_mod
from syncnote.recorder.audio import AudioRecorder, AudioTrack, TrackResult
from syncnote.recorder.session import RecordingSession

BLOCK = 480


# ---------------------------------------------------------------------------
# AudioTrack: 열어 둔 채 파일만 바꿈
# ---------------------------------------------------------------------------
class _CountingRec:
    """블록 k 는 int16 로 k 가 되는 값으로 채웁니다 — 파일 경계에서 블록이 빠졌는지 셀 수 있게."""

    def __init__(self):
        self.k = 0
        self.events = ["soundcard"]
        self.filled_sec = 0.0
        self.switch_fill_sec = 0.0

    def record(self, numframes):
        real_time.sleep(0.002)
        self.k += 1
        return np.full((numframes, 1), self.k / 32767.0, dtype=np.float32)


@pytest.fixture
def counting_open(monkeypatch):
    opened = []

    @contextlib.contextmanager
    def fake_open(source, **kw):
        rec = _CountingRec()
        opened.append(rec)
        yield rec

    from syncnote.recorder import dshow_mic
    monkeypatch.setattr(dshow_mic, "open_recording", fake_open)
    monkeypatch.setattr("syncnote.recorder.audio.BLOCK_FRAMES", BLOCK)
    return opened


def _blocks(path: Path) -> list[int]:
    with wave.open(str(path), "rb") as w:
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    assert len(data) % BLOCK == 0
    return [int(v) for v in data[::BLOCK]]


def _wait_frames(track: AudioTrack, n: int) -> None:
    t0 = real_time.time()
    while track.result.frames < n and real_time.time() - t0 < 5:
        real_time.sleep(0.005)


def test_track_rotate_keeps_device_open_and_loses_no_block(tmp_path, counting_open):
    t = AudioTrack("mic", object(), tmp_path / "a.mic.wav", samplerate=48000, channels=1)
    t.start()
    _wait_frames(t, BLOCK * 20)
    old = t.rotate(tmp_path / "b.mic.wav")
    assert old is not None and old.path == tmp_path / "a.mic.wav"
    new_started = t.result.started_at
    _wait_frames(t, BLOCK * 20)
    t.stop()
    t.join(5)

    assert len(counting_open) == 1                  # 다시 열지 않음
    a, b = _blocks(tmp_path / "a.mic.wav"), _blocks(tmp_path / "b.mic.wav")
    assert a == list(range(1, len(a) + 1))
    assert b[0] == a[-1] + 1                        # 경계에서 블록이 빠지지 않음
    assert b == list(range(b[0], b[0] + len(b)))
    assert old.frames == len(a) * BLOCK and t.result.frames == len(b) * BLOCK
    assert t.result.path == tmp_path / "b.mic.wav"
    assert new_started >= old.started_at


def test_track_rotate_on_dead_track_returns_none(tmp_path, counting_open):
    t = AudioTrack("mic", object(), tmp_path / "a.mic.wav", samplerate=48000, channels=1)
    t.start()
    _wait_frames(t, BLOCK * 3)
    t.stop()
    t.join(5)
    assert t.rotate(tmp_path / "b.mic.wav", timeout=0.5) is None
    assert not (tmp_path / "b.mic.wav").exists()


def test_track_rotate_makes_fresh_dsp_per_file(tmp_path, counting_open):
    made = []

    class FakeDSP:
        def __init__(self):
            self.t0 = None
            made.append(self)

        def process(self, block):
            return np.asarray(block, np.float32)[:, 0]

        def flush(self):
            return np.zeros(0, np.float32)

    t = AudioTrack("mic", object(), tmp_path / "a.mic.wav", samplerate=48000, channels=1,
                   dsp=FakeDSP(), dsp_factory=FakeDSP)
    t.start()
    _wait_frames(t, BLOCK * 5)
    old = t.rotate(tmp_path / "b.mic.wav")
    _wait_frames(t, BLOCK * 5)
    t.stop()
    t.join(5)
    assert old.dsp_path == tmp_path / "a.mic.dsp.wav" and old.dsp_path.exists()
    assert t.result.dsp_path == tmp_path / "b.mic.dsp.wav" and t.result.dsp_path.exists()
    assert len(made) == 2 and made[1].t0 == t.result.started_at


def test_recorder_rotate_needs_every_track_alive(tmp_path, counting_open):
    rec = AudioRecorder(out_dir=tmp_path)
    live = SimpleNamespace(track_name="mic", is_alive=lambda: True, rotate=lambda *a, **k: 1 / 0)
    dead = SimpleNamespace(track_name="system", is_alive=lambda: False)
    rec.tracks = [live, dead]
    assert rec.rotate(tmp_path, "x") is None        # 아무것도 바꾸지 않고 세션이 닫고 새로 열게


# ---------------------------------------------------------------------------
# RecordingSession: 녹음 루프는 마무리를 기다리지 않고, 장치는 한 번만 엶
# ---------------------------------------------------------------------------
class _FastTime:
    """세션 대기(sleep)를 실제로 기다리지 않는 시계."""

    def __init__(self):
        self.offset = 0.0

    def time(self):
        return real_time.time() + self.offset

    def sleep(self, s):
        self.offset += s
        real_time.sleep(0.001)


class _Cfg:
    def __init__(self, data):
        self._d = data

    def get(self, key, default=None):
        return self._d.get(key, default)


class _FakeTrack:
    def __init__(self, name, path):
        self.track_name = name
        self.result = TrackResult(name=name, path=path, started_at=real_time.time())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"RIFF")

    def is_alive(self):
        return True


class _FakeAudio:
    instances: list = []

    def __init__(self, **kw):
        self.out_dir = kw["out_dir"]
        self.mic_source = kw.get("mic_source")
        self.tracks = []
        self.starts = 0
        self.rotations = []
        self.stops = 0
        _FakeAudio.instances.append(self)

    def start(self, stem):
        self.starts += 1
        self.tracks = [_FakeTrack(n, Path(self.out_dir) / f"{stem}.{n}.wav") for n in ("system", "mic")]

    def rotate(self, out_dir, stem, timeout=10.0):
        self.rotations.append(stem)
        old = [t.result for t in self.tracks]
        self.tracks = [_FakeTrack(t.track_name, Path(out_dir) / f"{stem}.{t.track_name}.wav")
                       for t in self.tracks]
        return old

    def stop(self, timeout=10.0):
        self.stops += 1
        return [t.result for t in self.tracks]

    @property
    def results(self):
        return [t.result for t in self.tracks]

    @property
    def started_at(self):
        return min(t.result.started_at for t in self.tracks)


class _FakeVideo:
    started = threading.Event()             # 2번째 세그먼트 화면이 켜졌나

    def __init__(self, **kw):
        self.out_dir = kw["out_dir"]
        self.started_at = 0.0
        self.is_running = True
        self.path = None

    def start(self, stem):
        if "part002" in stem:
            _FakeVideo.started.set()
        self.started_at = real_time.time()
        self.path = Path(self.out_dir) / f"{stem}.video.mkv"
        self.path.write_bytes(b"v")
        return self.path

    def stop(self, timeout=20.0):
        return self.path


@pytest.fixture
def fast_session(tmp_path, monkeypatch):
    _FakeAudio.instances = []
    _FakeVideo.started = threading.Event()
    clock = _FastTime()
    monkeypatch.setattr(sess_mod, "time", clock)
    monkeypatch.setattr(sess_mod, "AudioRecorder", _FakeAudio)
    monkeypatch.setattr(sess_mod, "VideoRecorder", _FakeVideo)

    def fake_mux(final, video, vstart, inputs, **kw):
        Path(final).write_bytes(b"m")
        return final

    monkeypatch.setattr(sess_mod, "mux", fake_mux)
    monkeypatch.setattr(RecordingSession, "_wait_for_video_start", lambda self: None)
    monkeypatch.setattr(RecordingSession, "_check_final", lambda self, *a, **k: None)
    monkeypatch.setattr(RecordingSession, "_segment_dir", lambda self, out_dir: out_dir)
    monkeypatch.setattr(RecordingSession, "_resolve_mic", lambda self: None)
    from syncnote.recorder import ffmpeg_util
    monkeypatch.setattr(ffmpeg_util, "find_ffmpeg", lambda *a, **k: "ffmpeg")
    monkeypatch.setattr(ffmpeg_util, "duration_of", lambda p: None)
    cfg = _Cfg({"recording.segment_minutes": 1, "recording.max_duration_minutes": 3,
                "transcribe.enabled": False})
    return RecordingSession(cfg, Layout(tmp_path), "수업")


def test_next_segment_records_while_previous_finalizes(fast_session):
    done: list[int] = []
    overlapped: list[bool] = []

    def on_done(seg):
        if seg.index == 1:
            # 예전 구조(순서대로)라면 이 콜백이 끝날 때까지 2번째 세그먼트가 시작하지 않음
            overlapped.append(_FakeVideo.started.wait(5))
        done.append(seg.index)

    fast_session.on_segment_done = on_done
    result = fast_session.run(duration_minutes=2)

    assert overlapped == [True]
    assert done == [1, 2]                                    # 순서 유지 + run() 이 끝까지 기다림
    assert [s.index for s in result.segments] == [1, 2]


def test_devices_open_once_across_segments(fast_session):
    result = fast_session.run(duration_minutes=3)
    assert [s.index for s in result.segments] == [1, 2, 3]
    assert len(_FakeAudio.instances) == 1                    # 조각마다 새로 열지 않음
    rec = _FakeAudio.instances[0]
    assert rec.starts == 1 and len(rec.rotations) == 2 and rec.stops == 1
    # 2·3번째 세그먼트는 회전한 파일을 그대로 이어받음(이름의 세그먼트 번호가 맞음)
    assert [r.split("_part")[1] for r in rec.rotations] == ["002", "003"]
    for seg in result.segments:
        assert seg.path.exists()


def test_direct_call_still_returns_finished_segment(fast_session, tmp_path):
    # 복구·테스트처럼 run() 밖에서 부르면 예전처럼 끝까지 마치고 Segment 를 돌려주며, 장치를 남기지 않음
    from datetime import datetime

    from syncnote.recorder.session import SessionResult
    seg = fast_session._record_segment(1, tmp_path / "out", 0.001, "mkv", True, True,
                                       SessionResult("수업", datetime.now()))
    assert seg is not None and seg.path.exists()
    rec = _FakeAudio.instances[-1]
    assert rec.rotations == [] and rec.stops == 1
