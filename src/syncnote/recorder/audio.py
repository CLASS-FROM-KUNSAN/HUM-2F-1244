"""오디오 캡처.

시스템 소리와 마이크를 '각각 다른 스레드'에서 독립적으로 받아
각각 WAV 로 씁니다. 나중에 ffmpeg 가 별도 트랙으로 묶습니다.

왜 ffmpeg 의 dshow 를 안 쓰나:
  Windows 는 DirectShow 로 '스피커로 나가는 소리' 를 기본 제공하지
  않습니다. 잡으려면 스테레오 믹스(지원 안 하는 메인보드 많음)나
  VB-Cable 같은 가상 드라이버를 깔아야 합니다. 이동하며 여러 PC 에서
  쓴다는 요구사항과 정면으로 충돌합니다.
  soundcard 는 WASAPI 루프백을 직접 호출하므로 설치가 필요 없습니다.
"""

from __future__ import annotations

import os
import queue
import struct
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path

from ..logging_setup import get as get_logger
from . import devices
from .autogain import GAIN_TRACKS

log = get_logger("recorder.audio")

HOP_SEC = 512 / 48000           # micdsp 블록 길이(로그용 근사)

# 한 번에 읽어올 프레임 수. 작을수록 지연이 짧고 CPU 를 더 씁니다.
BLOCK_FRAMES = 4096


def _source_name(source, configured: str) -> str:
    """실제로 열린 장치의 이름. 설정값이 아니라 **열린 것**을 적습니다.

    설정이 비어 있으면 OS 기본 장치가 잡힙니다. 그게 무엇인지 모르면
    '전 구간 무음' 을 보고도 어디를 고쳐야 할지 알 수 없습니다.
    """
    name = str(getattr(source, "name", "") or "").strip()
    if name and configured and configured.lower() not in name.lower():
        # 설정한 이름과 실제로 열린 장치가 다르면 둘 다 보여 줍니다.
        return f"{name} (설정: {configured})"
    if name:
        return name
    return configured or "(기본 장치)"


def _db_to_gain(db: float) -> float:
    return 10.0 ** (float(db) / 20.0)


@dataclass
class TrackResult:
    name: str
    path: Path
    samplerate: int = 48000
    frames: int = 0
    started_at: float = 0.0
    peak: float = 0.0
    silent: bool = False
    error: str | None = None
    # 지금 이 순간까지 이어진 무음 길이(초). 세션이 트랙들을 모아
    # '모두 동시에 무음인가' 를 판단하는 데 씁니다. 트랙 하나만 보면
    # 안 됩니다 — 마이크만 조용한 것은 아주 흔한 일입니다.
    silent_for: float = 0.0
    # 녹음 중 방법을 바꾼 기록(soundcard → ffmpeg → SoX …)과 끊긴 동안 채운 무음(초)
    events: list = field(default_factory=list)
    filled_sec: float = 0.0
    # 프로그램이 처리한 마이크 소리(micdsp.py). 없거나 처리 중 실패했으면 None — 합칠 때 원본을 씁니다.
    dsp_path: Path | None = None
    # 녹음 중 '다시 꽂은 같은 마이크'(다른 포트 → 새 장치)로 이어 붙였으면 그 장치. 세션이 다음
    # 조각부터 이걸 씁니다 — 안 그러면 조각마다 옛 장치부터 열다 실패해 '전환' 경고가 반복됨.
    reopened_source: object | None = None

    @property
    def seconds(self) -> float:
        # 48000 을 그대로 쓰면 44100 설정에서 길이가 8% 틀어집니다.
        if not self.frames or not self.samplerate:
            return 0.0
        return self.frames / self.samplerate


class FloatWavWriter:
    """32-bit float WAV(WAVE_FORMAT_IEEE_FLOAT) 쓰기. 표준 wave 모듈은 정수 PCM 만 씁니다.

    마이크 처리본(.dsp.wav)에 씁니다. 잡음 억제 뒤 조용한 구간은 -85 dBFS 안팎이라 16-bit 로 쓰면
    작은 값이 0 으로 깎여(2026-12-20 실측 28.7%) 합칠 때 자동 증폭이 거친 양자화 잡음을 키웁니다.
    헤더 길이는 close() 에서 채웁니다(wave 모듈과 같음). 읽는 쪽은 ffmpeg 라 float 를 그대로 받습니다.
    """

    HEADER_BYTES = 58

    def __init__(self, path, channels: int, samplerate: int):
        self.channels = int(channels)
        self.samplerate = int(samplerate)
        self._data_bytes = 0
        self._f = Path(path).open("wb")  # noqa: SIM115 — close() 에서 닫음
        self._f.write(self._header())

    def _header(self) -> bytes:
        ch, sr, n = self.channels, self.samplerate, self._data_bytes
        return b"".join([
            b"RIFF", struct.pack("<I", self.HEADER_BYTES - 8 + n), b"WAVE",
            b"fmt ", struct.pack("<IHHIIHHH", 18, 3, ch, sr, sr * ch * 4, ch * 4, 32, 0),
            b"fact", struct.pack("<II", 4, n // (4 * ch)),
            b"data", struct.pack("<I", n),
        ])

    def writeframes(self, data: bytes) -> None:
        self._f.write(data)
        self._data_bytes += len(data)

    def close(self) -> None:
        if self._f.closed:
            return
        try:
            self._f.seek(0)
            self._f.write(self._header())
        finally:
            self._f.close()


class AudioTrack(threading.Thread):
    """장치 하나를 WAV 하나로 녹음하는 스레드."""

    def __init__(
        self,
        name: str,
        source,
        out_path: Path,
        *,
        samplerate: int = 48000,
        channels: int = 2,
        gain_db: float = 0.0,
        silence_warn_sec: float = 60.0,
        silence_peak: float = 1e-5,
        device_label: str = "",
        tap: queue.Queue | None = None,
        vad_detector=None,
        prefer_dshow: bool = False,
        dsp=None,
        ref_out=None,
        dsp_factory=None,
    ) -> None:
        super().__init__(name=f"audio-{name}", daemon=True)
        # 주의: 이 필드 이름을 `_stop` 으로 바꾸지 마세요.
        # threading.Thread 는 Python 3.12 까지 내부 메서드 `_stop()` 을 가지고
        # 있어서, 같은 이름의 Event 를 넣으면 join() 이
        #   TypeError: 'Event' object is not callable
        # 로 터집니다. 3.13 에서는 그 메서드가 없어져 증상이 안 나타나므로
        # 개발 환경에서는 멀쩡하고 사용자 PC 에서만 깨집니다.
        self.track_name = name
        self.source = source
        self.out_path = Path(out_path)
        self.samplerate = int(samplerate)
        self.channels = int(channels)
        self.gain = _db_to_gain(gain_db)
        self.silence_warn_sec = float(silence_warn_sec)
        self.silence_peak = float(silence_peak)
        # 실제로 열린 장치 이름. 설정이 비어 있으면 OS 기본값이 잡히는데,
        # 그게 무엇인지 로그에 없으면 '전 구간 무음' 만 보고 원인을
        # 알 수 없습니다. 2026-11-13 Windows 실기에서 기본 마이크가
        # '마이크 배열(Audio Share)' 라는 가상 장치로 잡혀 마이크가
        # 통째로 0 이었는데, 로그만 봐서는 알 수 없었습니다.
        self.device_label = str(device_label or "(이름 미상)")
        self.tap = tap  # 실시간 전사로 흘려보낼 큐 (없으면 None)
        self.vad_detector = vad_detector
        # recording.audio.backend = "dshow": 녹음 장치를 처음부터 ffmpeg DirectShow 로
        self.prefer_dshow = bool(prefer_dshow)
        # 마이크 소리 처리(micdsp.MicDSP) — 원본 WAV 옆에 처리본(<이름>.dsp.wav)을 함께 씁니다.
        self.dsp = dsp
        # 시스템 소리를 에코 제거 기준으로 넘기는 통로(micdsp.RefBuffer) — 시스템 트랙만
        self.ref_out = ref_out
        # 파일을 바꿀 때(rotate) 새 처리본용 MicDSP 를 만드는 함수. 처리기는 흐름 중간에 flush 하면
        # 끝난 상태가 되므로, 파일마다 새로 만듭니다(조각마다 새로 열던 예전과 같은 처리).
        self.dsp_factory = dsp_factory
        self._stop_event = threading.Event()
        self.result = TrackResult(name=name, path=self.out_path, samplerate=self.samplerate)
        # 장치는 열어 둔 채 파일만 바꾸기(세그먼트 경계). 요청은 다른 스레드에서, 바꾸기는 녹음
        # 스레드가 블록 사이에서 — 그래서 샘플이 하나도 빠지지 않습니다.
        self._rotate_lock = threading.Lock()
        self._rotate_req: Path | None = None
        self._rotate_done = threading.Event()
        self._rotated: TrackResult | None = None
        # 녹음기(ResilientRecorder)의 전환 기록은 장치를 연 뒤 계속 쌓입니다 — 파일마다 그 파일
        # 동안의 몫만 적으려고 바꾼 시점의 값을 기억합니다.
        self._ev_base = 0
        self._fill_base = 0.0
        self._switch_base = 0.0

    def stop(self) -> None:
        self._stop_event.set()

    def rotate(self, new_path: Path, timeout: float = 10.0) -> TrackResult | None:
        """장치를 닫지 않고 지금 파일을 마무리한 뒤 new_path 로 이어서 씁니다.

        돌려주는 것은 마무리한 파일의 결과입니다. 못 바꿨으면(이미 끝난 트랙·시간 초과) None —
        그때 세션은 예전처럼 닫고 새로 엽니다. 세그먼트마다 장치를 다시 열면 1~2초씩 빕니다."""
        if not self.is_alive() or self._stop_event.is_set() or getattr(self, "_rr", None) is None:
            return None
        with self._rotate_lock:
            self._rotated = None
            self._rotate_done.clear()
            self._rotate_req = Path(new_path)
        if not self._rotate_done.wait(timeout):
            with self._rotate_lock:
                if self._rotate_req is not None:       # 아직 안 집어 감 — 거둬들임
                    self._rotate_req = None
                    return None
            self._rotate_done.wait(timeout)            # 바꾸는 중 — 끝나길 조금 더 기다림
        return self._rotated

    # -- 마이크 소리 처리본(micdsp) ---------------------------------------
    # 처리는 '덤' 입니다. 무엇이 실패하든 원본 녹음은 계속하고, 처리본만 버립니다(합칠 때 원본을 씀).
    @property
    def dsp_out_path(self) -> Path:
        return self.out_path.with_suffix(".dsp.wav")

    def _open_dsp_wav(self):
        if self.dsp is None:
            return None
        try:
            self.dsp.t0 = self.result.started_at
            # 32-bit float — 잡음 억제로 아주 작아진 소리도 0 으로 깎이지 않게(FloatWavWriter)
            return FloatWavWriter(self.dsp_out_path, self.channels, self.samplerate)
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] 소리 처리본을 만들지 못해 원본만 녹음합니다: %s", self.track_name, exc)
            self.dsp = None
            return None

    def _dsp_write(self, w, block):
        import numpy as np

        try:
            y = self.dsp.process(block)
            if len(y):
                pcm = np.clip(y, -1.0, 1.0).astype("<f4")
                w.writeframes(np.repeat(pcm[:, None], self.channels, axis=1).tobytes())
            return w
        except Exception as exc:  # noqa: BLE001 — 처리 실패로 녹음을 끊지 않음
            log.warning("[%s] 소리 처리 중 오류 — 이 세그먼트는 원본만 씁니다: %s", self.track_name, exc)
            self._discard_dsp(w)
            return None

    def _discard_dsp(self, w) -> None:
        self.dsp = None
        try:
            w.close()
        except Exception:  # noqa: BLE001
            pass
        self.dsp_out_path.unlink(missing_ok=True)

    def _close_dsp_wav(self, w) -> None:
        if w is None or self.dsp is None:
            return
        import numpy as np

        try:
            y = self.dsp.flush()
            if len(y):
                pcm = np.clip(y, -1.0, 1.0).astype("<f4")
                w.writeframes(np.repeat(pcm[:, None], self.channels, axis=1).tobytes())
            w.close()
        except Exception as exc:  # noqa: BLE001
            log.warning("[%s] 소리 처리본 마무리 실패 — 원본을 씁니다: %s", self.track_name, exc)
            self._discard_dsp(w)
            return
        self.result.dsp_path = self.dsp_out_path
        st = getattr(self.dsp, "stats", {})
        log.info("[%s] 소리 처리본: %s (에코 기준 소리가 있던 구간 %.0f초)", self.track_name,
                 self.dsp_out_path.name, st.get("echo_frames", 0) * HOP_SEC)

    def run(self) -> None:  # noqa: C901 - 스트리밍 루프라 분기가 많습니다
        import numpy as np

        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        silent_for = 0.0
        warned = False
        dsp_wav = None

        try:
            # 녹음이 끝날 때까지 열어 두는 핸들입니다(finally 에서 닫습니다).
            # with 로 감싸면 스트리밍 루프를 전부 들여써야 해서 읽기 어려워집니다.
            wav = wave.open(str(self.out_path), "wb")  # noqa: SIM115
        except OSError as exc:
            self.result.error = f"WAV 파일 생성 실패: {exc}"
            log.error("[%s] %s", self.track_name, self.result.error)
            return

        # 주기적 flush/fsync — 세그먼트가 길 때(예: 기본 30분) 크래시·전원손실이 나도
        # 마지막 N초만 잃도록. wave 모듈은 flush 가 없으므로 내부 파일 핸들에 직접.
        _FSYNC_INTERVAL_SEC = 30.0
        next_fsync_at = time.time() + _FSYNC_INTERVAL_SEC

        def _flush_wav() -> None:
            try:
                fh = getattr(wav, "_file", None)
                if fh is None:
                    return
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except (OSError, AttributeError):
                    pass
            except Exception:                    # noqa: BLE001 — 플러시 실패로 녹음을 끊지 않음
                pass

        try:
            wav.setnchannels(self.channels)
            wav.setsampwidth(2)  # int16
            wav.setframerate(self.samplerate)

            from .dshow_mic import SameMicAgain, open_recording

            def switched(alt, why: str) -> None:
                if isinstance(alt, SameMicAgain):
                    # 다른 포트에 다시 꽂아 새 장치가 된 같은 마이크 — 세션이 다음 조각부터 이걸 씀
                    found = alt.found
                    name = str(getattr(found, "name", "") or alt.name)
                    log.warning("[%s] %s → 다시 꽂은 같은 마이크를 찾아 엽니다: %s",
                                self.track_name, why, name)
                    self.device_label = name
                    self.result.reopened_source = found
                    return
                how = getattr(alt, "label", "soundcard")
                log.warning("[%s] %s → 같은 장치를 %s(으)로 엽니다: %s",
                            self.track_name, why, how, alt.name)
                self.device_label = alt.name if how == "soundcard" else f"{alt.name} ({how})"
                self.result.reopened_source = None

            # soundcard 가 형식 문제로 못 여는 마이크(메인보드 단자 등)는 같은 장치를 ffmpeg 로
            with open_recording(self.source, samplerate=self.samplerate,
                                channels=self.channels, blocksize=BLOCK_FRAMES,
                                prefer_dshow=self.prefer_dshow,
                                on_fallback=switched, resilient=True) as rec:
                self._rr = rec
                self.result.started_at = time.time()
                log.info("[%s] 녹음 시작: %s -> %s",
                         self.track_name, self.device_label, self.out_path.name)
                dsp_wav = self._open_dsp_wav()

                while not self._stop_event.is_set():
                    if self._rotate_req is not None:
                        # 세그먼트 경계: 장치는 그대로, 블록 사이에서 파일만 바꿈(샘플 손실 0)
                        wav, dsp_wav = self._swap_file(wav, dsp_wav)
                        silent_for, warned = 0.0, False   # 무음 이어 세기는 세션이 함(_quiet_carry)
                        next_fsync_at = time.time() + _FSYNC_INTERVAL_SEC
                        if wav is None:
                            break
                    data = rec.record(numframes=BLOCK_FRAMES)
                    if data is None or len(data) == 0:
                        continue

                    if self.gain != 1.0:
                        data = data * self.gain

                    peak = float(np.max(np.abs(data))) if data.size else 0.0
                    self.result.peak = max(self.result.peak, peak)

                    block_sec = len(data) / self.samplerate
                    is_silent = (peak < self.silence_peak)
                    if (not is_silent and self.vad_detector is not None
                            and getattr(self.vad_detector, "available", False)):
                        # 진폭은 임계값을 넘었지만 VAD 가 음성이 아니라고 판단하면 무음으로 취급 (에어컨/팬 소음 필터링).
                        # feed 는 블록 사이로 상태를 이어 가는 스트리밍 판정입니다 — 블록(85ms)마다
                        # 상태를 지우고 '청크 5개' 를 요구하던 예전 방식은 말소리도 전부 무음으로 봤습니다.
                        is_speech = self.vad_detector.feed(data, self.samplerate)
                        is_silent = not is_speech

                    if is_silent:
                        silent_for += block_sec
                        self.result.silent_for = silent_for
                        if not warned and silent_for >= self.silence_warn_sec:
                            log.warning(
                                "[%s] %.0f초 동안 무음입니다. 장치 선택이 잘못됐을 수 있습니다. "
                                "python -m syncnote devices 로 확인하세요.",
                                self.track_name, silent_for,
                            )
                            warned = True
                    else:
                        silent_for = 0.0
                        self.result.silent_for = 0.0

                    clipped = np.clip(data, -1.0, 1.0)
                    pcm = (clipped * 32767.0).astype("<i2")
                    wav.writeframes(pcm.tobytes())
                    self.result.frames += len(data)
                    if self.ref_out is not None:
                        self.ref_out.push(clipped, t_end=self.result.started_at
                                          + self.result.frames / self.samplerate)
                    if dsp_wav is not None:
                        dsp_wav = self._dsp_write(dsp_wav, clipped)
                    # 주기적 fsync: 세그먼트 중단 시 손실을 ~30초로 제한
                    if time.time() >= next_fsync_at:
                        _flush_wav()
                        next_fsync_at = time.time() + _FSYNC_INTERVAL_SEC

                    if self.tap is not None:
                        try:
                            # 트랙 이름을 붙여 보냅니다 — 'both' 면 두 트랙이 한 큐를 씁니다.
                            self.tap.put_nowait((self.track_name, clipped.copy()))
                        except queue.Full:
                            pass  # 실시간 전사가 밀리면 버립니다. 녹음이 우선입니다.

        except Exception as exc:
            self.result.error = str(exc) or type(exc).__name__
            log.exception("[%s] 녹음 중 오류", self.track_name)
        finally:
            self._finish_file(wav, dsp_wav)
            with self._rotate_lock:            # 끝나는 중에 온 바꾸기 요청은 '못 바꿈' 으로 답함
                if self._rotate_req is not None:
                    self._rotate_req, self._rotated = None, None
                    self._rotate_done.set()

    def _swap_file(self, wav, dsp_wav):
        """녹음 스레드에서만 부릅니다. 지금 파일을 마무리하고 요청받은 새 파일을 엽니다.

        새 파일을 못 만들면 (None, None) — 트랙은 끝나고(오류는 새 결과에), 세션은 이 트랙이 죽은 것을
        보고 다음 세그먼트에서 닫고 새로 엽니다. 마무리한 결과는 그래도 요청한 쪽에 넘깁니다."""
        with self._rotate_lock:
            new_path, self._rotate_req = self._rotate_req, None
        if new_path is None:
            return wav, dsp_wav
        try:
            self._finish_file(wav, dsp_wav)
            old = self.result
            rr = self._rr
            self._ev_base = len(list(rr.events))
            self._fill_base = float(rr.filled_sec)
            self._switch_base = float(getattr(rr, "switch_fill_sec", rr.filled_sec))
            self.out_path = new_path
            self.result = TrackResult(name=self.track_name, path=new_path,
                                      samplerate=self.samplerate, started_at=time.time())
            self._rotated = old
        finally:
            self._rotate_done.set()
        try:
            new_path.parent.mkdir(parents=True, exist_ok=True)
            wav = wave.open(str(new_path), "wb")  # noqa: SIM115 — run() 의 finally 가 닫음
            wav.setnchannels(self.channels)
            wav.setsampwidth(2)
            wav.setframerate(self.samplerate)
        except OSError as exc:
            self.result.error = f"WAV 파일 생성 실패: {exc}"
            log.error("[%s] %s", self.track_name, self.result.error)
            self._stop_event.set()
            return None, None
        # 처리기는 흐름 중간에 flush 하면 끝난 상태 — 파일마다 새로(조각마다 새로 열던 예전과 같음)
        self.dsp = self.dsp_factory() if self.dsp_factory is not None else None
        dsp_wav = self._open_dsp_wav()
        log.info("[%s] 장치는 그대로 두고 다음 파일로 이어서 녹음: %s", self.track_name, new_path.name)
        return wav, dsp_wav

    def _finish_file(self, wav, dsp_wav) -> None:  # noqa: C901 - 끝낼 때 알릴 것이 많습니다
        """지금 파일을 닫고 결과를 마무리합니다(녹음 끝, 또는 rotate 로 다음 파일로 넘어갈 때)."""
        rr = getattr(self, "_rr", None)
        if rr is not None:
            # 녹음기의 기록은 장치를 연 뒤로 쌓인 것 — 파일을 바꿨으면 이 파일 동안의 몫만.
            # (바꾼 시점에 쓰던 방법 하나는 앞에 남겨 '전환이 있었나(2개 이상)' 를 그대로 봄)
            events = list(rr.events)
            self.result.events = events[max(0, self._ev_base - 1):]
            self.result.filled_sec = float(rr.filled_sec) - self._fill_base
            # 녹음을 **처음 열 때** 채운 무음은 전환이 아니다. ffmpeg 는 연 뒤 첫 소리까지
            # ~0.5초 걸려 어느 녹음에나 생기므로, 그것까지 세면 정상 녹화마다 '끊김'
            # 경고가 나고 incident 이슈가 쌓인다(공개 저장소에 79건, 전체의 37%).
            switched = float(getattr(rr, "switch_fill_sec", rr.filled_sec)) - self._switch_base
            if switched > 1e-9 or len(self.result.events) > 1:
                log.warning("[%s] 녹음 중 방법을 바꿨습니다(끊긴 %.2f초는 무음으로 채워 시간을 "
                            "맞춤): %s", self.track_name, switched, " → ".join(self.result.events))
        if wav is None:
            return              # 파일을 못 만들었음(오류는 이미 적음) — 무음 판정할 것이 없음
        try:
            wav.close()
        except Exception:
            pass
        self._close_dsp_wav(dsp_wav)
        # 전원손실에도 완성된 조각이 디스크에 남게 강제 플러시(핫루프가 아니라 조각 닫을 때
        # 1회). r+b 로 열어 쓰기권한 핸들을 얻어야 Windows FlushFileBuffers 가 실제로 동작한다
        # (내용은 바꾸지 않음). journal/state 는 이미 _atomic_write 로 fsync 됨.
        try:
            with open(self.out_path, "r+b") as _fh:  # noqa: PTH123 — fsync 용 fd 필요
                os.fsync(_fh.fileno())
        except OSError:
            pass
        self.result.silent = self.result.peak < self.silence_peak
        log.info(
            "[%s] 녹음 종료: %.1f초, 최대레벨 %.3f%s",
            self.track_name, self.result.seconds, self.result.peak,
            "  ** 전 구간 무음 **" if self.result.silent else "",
        )
        if self.result.silent:
            # 시스템 소리(WASAPI 루프백)가 전 구간 0 인 것은 **재생 중인 것이 없으면
            # 정상**이다 — 아래 주석이 이미 그렇게 적어 두었는데, 그 판단을 ERROR 에만
            # 적용하고 이 경고에는 적용하지 않았다. 그래서 아무것도 틀지 않은 수업마다
            # error 급 incident 가 올라가 공개 저장소에 14건이 쌓였고(전부 [system]),
            # 같은 시기 마이크는 최대레벨 0.115 로 멀쩡했다. 진짜 문제를 덮는다.
            #
            # 잘못된 장치를 잡아 무음인 경우와 레벨만으로 구분할 수 없는 것은 마이크와
            # 같다. 그래서 장치 힌트는 그대로 남기되, 시스템 트랙은 INFO 로만 적는다
            # (INFO 는 incident 로 올라가지 않는다 — incidents.py 의 수집 기준).
            say = log.info if self.track_name == "system" else log.warning
            say(
                "[%s] 전 구간 무음입니다. 잡은 장치는 '%s' 였습니다. "
                "이게 의도한 장치가 아니면 config.toml 의 %s_device 에 "
                "이름 일부를 적으세요(python -m syncnote devices 로 확인).",
                self.track_name, self.device_label, self.track_name,
            )
            # '조용했다' 와 '아무것도 안 왔다' 는 다른 고장입니다.
            #
            # 진짜 마이크는 조용한 방에서도 정확히 0 을 주지 않습니다.
            # ADC 의 열잡음 때문에 최소한 ±1 LSB 는 흔들립니다. 61초
            # 내내 한 바이트도 0 이 아닌 게 없다면 그건 조용한 게
            # 아니라 **신호 경로가 아예 없는** 것입니다. 가상 장치,
            # 음소거, 또는 앱에 마이크 권한이 없는 경우입니다.
            #
            # 시스템 소리는 반대입니다. WASAPI 루프백은 재생 중인
            # 것이 없으면 정확히 0 을 주는 게 정상입니다. 그래서
            # 마이크일 때만 이 말을 합니다.
            #
            # 2026-11-13 실기 녹음 파일에서 두 트랙 모두 11.8MB 에
            # 0 아닌 바이트가 하나도 없었습니다. 시스템은 새벽이라
            # 정상이고, 마이크는 '마이크 배열 (Audio Share)' 라는
            # 가상 장치가 잡힌 것이었습니다. 레벨만 봐서는 둘을
            # 구분할 수 없었습니다.
            if self.result.peak == 0.0 and self.track_name == "mic":
                log.error(
                    "[mic] 레벨이 정확히 0 입니다. 조용한 것이 아니라 "
                    "신호가 아예 안 들어왔습니다 — 진짜 마이크라면 "
                    "조용한 방에서도 미세한 잡음은 잡힙니다. "
                    "'%s' 가 가상 장치이거나, 음소거이거나, 마이크 "
                    "권한이 없습니다(설정 > 개인 정보 > 마이크).",
                    self.device_label,
                )


@dataclass
class AudioRecorder:
    """시스템 + 마이크 트랙을 함께 관리합니다."""

    out_dir: Path
    samplerate: int = 48000
    channels: int = 2
    system_enabled: bool = True
    system_device: str = ""
    system_gain_db: float = 0.0
    mic_enabled: bool = True
    mic_device: str = ""
    mic_gain_db: float = 0.0
    silence_warn_sec: float = 60.0
    silence_peak: float = 1e-5
    realtime_queue: queue.Queue | None = None
    realtime_source: str = "system"
    # 세션이 미리 골라 둔 마이크. 주면 리졸버를 부르지 않습니다.
    # 세그먼트마다 다시 고르면 그때마다 소리가 1.5초 빕니다.
    mic_source: object | None = None
    vad_detector: object | None = None
    # "soundcard"(기본) | "dshow"(마이크를 처음부터 ffmpeg DirectShow 로). 시스템 소리는 늘 soundcard.
    backend: str = "soundcard"
    # '스테레오 믹스' 를 따로 한 트랙('stereomix')으로 함께 녹음(기본 마이크로는 고르지 않음).
    # mux 가 마이크 트랙에 겹쳐 섞습니다. 장치가 없으면 이 트랙만 없음(devices.find_mix_source).
    stereo_mix_enabled: bool = True
    stereo_mix_device: str = ""
    # 마이크 소리 처리(micdsp.MicDSP 의 인자: highpass_hz·aec·ns_db). None 이면 처리하지 않음.
    # 시스템 트랙이 있으면 그 소리를 에코 제거 기준으로 씁니다.
    mic_dsp: dict | None = None

    tracks: list[AudioTrack] = field(default_factory=list)

    def start(self, stem: str) -> None:
        self.tracks = []
        ref = None
        if self.mic_dsp is not None and self.mic_enabled and self.system_enabled                 and self.mic_dsp.get("aec", True):
            from .micdsp import RefBuffer
            ref = RefBuffer(self.samplerate)
        specs = []
        if self.system_enabled:
            # 설정한 시스템 장치가 사라져도(이름 변경·교체) 침묵으로 잃지 말고 기본 루프백으로 폴백.
            specs.append(("system", self.system_device, self.system_gain_db,
                          lambda n: devices.resolve_system_source(n, fallback=True)))
        if self.mic_enabled:
            specs.append(("mic", self.mic_device, self.mic_gain_db,
                          devices.resolve_mic_source))

        if self.stereo_mix_enabled:
            specs.append(("stereomix", self.stereo_mix_device, self.mic_gain_db, None))

        mic_used = ""                   # 마이크로 연 장치 이름(스테레오 믹스를 두 번 열지 않게)
        for name, device_name, gain, resolver in specs:
            if name == "stereomix":
                # 마이크로 이미 연 장치(사람이 mic_device 에 스테레오 믹스를 적은 경우 등)는 빼고
                source = devices.find_mix_source(device_name, exclude=mic_used)
                if source is None:
                    continue
            elif name == "mic" and self.mic_source is not None:
                source = self.mic_source
            else:
                try:
                    source = resolver(device_name)
                except devices.NoMicrophone as exc:
                    log.warning("[%s] %s", name, exc)   # 고장이 아니라 그런 PC 임
                    continue
                except Exception as exc:
                    log.error("[%s] 장치를 열 수 없습니다: %s", name, exc)
                    continue
            tap = self.realtime_queue if (
                self.realtime_queue is not None
                and (self.realtime_source == name or self.realtime_source == "both")
            ) else None
            track = AudioTrack(
                name, source, Path(self.out_dir) / f"{stem}.{name}.wav",
                samplerate=self.samplerate, channels=self.channels, gain_db=gain,
                silence_warn_sec=self.silence_warn_sec,
                silence_peak=self.silence_peak,
                device_label=_source_name(source, device_name),
                tap=tap,
                # VAD 는 마이크 쪽에만, 그리고 트랙마다 상태를 따로(fork). 시스템 소리(루프백)는 음악·영상
                # 소리도 '장치가 살아 있다' 는 뜻이라 말소리가 아니어도 무음이 아닙니다.
                vad_detector=(self.vad_detector.fork()
                              if name in GAIN_TRACKS and hasattr(self.vad_detector, "fork")
                              else None),
                dsp=self._make_dsp(ref) if name == "mic" else None,
                dsp_factory=((lambda ref=ref: self._make_dsp(ref))
                             if name == "mic" and self.mic_dsp is not None else None),
                ref_out=ref if name == "system" else None,
                prefer_dshow=(name == "mic" and self.backend == "dshow"),
            )
            if name == "mic":
                mic_used = str(getattr(source, "name", "") or "")
            self.tracks.append(track)
            track.start()

        if not self.tracks:
            log.error("오디오 트랙을 하나도 시작하지 못했습니다. 영상만 녹화됩니다.")

    def _make_dsp(self, ref):
        if self.mic_dsp is None:
            return None
        try:
            from .micdsp import MicDSP
            return MicDSP(self.samplerate, ref=ref, **self.mic_dsp)
        except Exception as exc:  # noqa: BLE001 — 처리 없이 원본만
            log.warning("[mic] 소리 처리를 준비하지 못해 원본만 녹음합니다: %s", exc)
            return None

    def stop(self, timeout: float = 10.0) -> list[TrackResult]:
        for track in self.tracks:
            track.stop()
        for track in self.tracks:
            track.join(timeout=timeout)
        return [t.result for t in self.tracks]

    def rotate(self, out_dir: Path, stem: str, timeout: float = 10.0) -> list[TrackResult] | None:
        """장치는 그대로 두고 모든 트랙을 `<out_dir>/<stem>.<트랙>.wav` 로 넘깁니다(세그먼트 경계).

        돌려주는 것은 방금 끝난 파일들의 결과(stop() 과 같은 꼴). 트랙이 하나라도 이미 멈췄으면
        아무것도 바꾸지 않고 None — 세션이 예전처럼 stop() 하고 새로 엽니다. 도중에 한 트랙만
        못 넘기면(드묾) 그 트랙은 멈춰 결과를 받고, 다음 세그먼트에서 세션이 새로 엽니다."""
        if not self.tracks or any(not t.is_alive() for t in self.tracks):
            return None
        olds: list[TrackResult] = []
        for t in self.tracks:
            old = t.rotate(Path(out_dir) / f"{stem}.{t.track_name}.wav", timeout)
            if old is None:
                t.stop()
                t.join(timeout=timeout)
                old = t.result
            olds.append(old)
        return olds

    @property
    def results(self) -> list[TrackResult]:
        """녹음이 '도는 중' 에도 트랙 상태를 봅니다.

        stop() 은 끝난 뒤에만 결과를 주므로, 세션이 중간에
        '전 트랙이 몇 분째 무음인가' 를 묻는 데는 쓸 수 없습니다.
        TrackResult 는 스레드가 제자리에서 갱신하는 객체라
        여기서 그대로 내보내면 현재 값이 보입니다.

        주의: 이 property 를 지우거나 이름을 바꾸면
        RecordingSession._silence_verdict 의 getattr 가 조용히
        빈 리스트를 받아 무음 감지가 통째로 죽습니다.
        """
        return [t.result for t in self.tracks]

    @property
    def started_at(self) -> float:
        times = [t.result.started_at for t in self.tracks if t.result.started_at]
        return min(times) if times else 0.0
