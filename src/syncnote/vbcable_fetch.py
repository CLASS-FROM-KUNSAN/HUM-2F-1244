"""VB-CABLE 가상 오디오 케이블 설치(Alfred 독립 채널용). setup.bat·alfred doctor 가 씁니다.

    python -m syncnote.vbcable_fetch

Alfred 뷰어의 소리를 '가짜 마이크'로 돌려 ffmpeg 가 읽게 하는 가상 오디오 드라이버입니다.
winget 에 없어서 VB-Audio 공식 zip 을 직접 받습니다(크기·SHA-256 을 확인하고, 다르면
쓰지 않습니다 — 받다 만 파일·임시 폴더는 지웁니다). ffmpeg·SoX 와 같은 '필수 라이브러리
자동 설치' 흐름의 하나입니다 — 운영자가 손으로 깔지 않아도 됩니다.

  0) 이미 'CABLE Output' 장치가 있으면 끝(ffmpeg 의 dshow 목록으로 확인)
  1) 공식 zip 다운로드 → 확인 → 압축 풀기 → VBCABLE_Setup_x64.exe -i -h (조용히 설치)
  2) 다시 장치 확인

드라이버 설치라 **관리자 권한**이 필요합니다(설치는 setup.bat 이 관리자로 부릅니다).
Windows 가 서명을 처음 한 번 확인하는 창이 뜰 수 있고, 가끔 재부팅 뒤에야 장치가 보입니다.
Windows 가 아니면 설치하지 않고 안내만 합니다.

새 버전을 고정(pin)할 때:
    python -m syncnote.vbcable_fetch --pin [URL ...]
받아서 설치 파일의 Authenticode 서명을 교차검증하고, '합격한 것만' 고정할 Candidate(...)
줄을 출력합니다(서명이 진짜 VB-Audio 가 아니면 출력하지 않음). 런타임 설치는 그 고정된
SHA-256 만 신뢰합니다 — 서명 검증으로 SHA 를 대체하지 않습니다(다운그레이드 공격 방지).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import netssl
from .logging_setup import get as get_logger
from .sox_fetch import download as _sox_download

log = get_logger("vbcable")

# VB-Audio 공식 호스트만 허용합니다(sox_fetch 의 다운로더는 sourceforge 만 허용하므로
# 그대로 쓰면 vb-audio.com 이 '허용 밖 주소' 로 거부됩니다 — 실기에서 확인된 버그).
_VBAUDIO_HOSTS = ("download.vb-audio.com", "vb-audio.com")


def _vbaudio_host_ok(url: str) -> bool:
    from urllib.parse import urlsplit
    u = urlsplit(str(url))
    host = (u.hostname or "").lower()
    return u.scheme == "https" and (host in _VBAUDIO_HOSTS or host.endswith(".vb-audio.com"))


def _vbaudio_check(url: str) -> None:
    if not _vbaudio_host_ok(url):
        raise OSError(f"허용 밖 주소로 가려 함: {str(url).split('?')[0]}")


class _VbRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _vbaudio_check(newurl)                   # 리다이렉트도 vb-audio 안으로만
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _vbaudio_open(url: str, timeout: float = 60):
    _vbaudio_check(url)
    fetch = netssl.build_opener(_VbRedirect).open
    return fetch(urllib.request.Request(url, headers={"User-Agent": "syncnote-setup (VB-CABLE installer)"}),
                 timeout=timeout)


def _verified_download(dest, *, url, sha256, size):
    """크기·SHA-256 검증 다운로드(sox_fetch) + VB-Audio 호스트 제한."""
    return _sox_download(dest, opener=_vbaudio_open, url=url, sha256=sha256, size=size)


@dataclass(frozen=True)
class Candidate:
    """검증된 다운로드 후보 하나(주소 + 크기 + SHA-256)."""

    label: str
    url: str
    sha256: str
    size: int


# VB-Audio 공식 CABLE 드라이버 팩. winget 에 없어 공식 서버에서 직접 받습니다.
# 정규화 폴백: 앞에서부터 받아 '크기·SHA-256 이 맞는 첫 후보' 를 씁니다. 하나가 실패(망·끊김·
# SHA 불일치·URL 이동)하면 다음 후보로 넘어가고, 모두 실패하면 아무것도 설치하지 않고 시스템을
# 그대로 둡니다(받다 만 파일·임시폴더는 지움). 검증 안 된 파일은 절대 설치하지 않습니다.
# 값은 2026-11-30 각 zip 을 직접 받아 확인한 것(설치는 안 함).
CANDIDATES: tuple[Candidate, ...] = (
    Candidate("Pack45", "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack45.zip",
              "b950e39f01af1d04ea623c8f6d8eb9b6ea5c477c637295fabf20631c85116bfb", 1_318_877),
    Candidate("Pack43", "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack43.zip",
              "66fd0a4d9f4896ff41632b7e3d53892c085c4561f53e8ae8d0f0bc10eedd1cdd", 1_139_147),
)
# 이전 이름 호환(테스트·외부 참조)
VBCABLE_URL = CANDIDATES[0].url
VBCABLE_SHA256 = CANDIDATES[0].sha256
VBCABLE_SIZE = CANDIDATES[0].size

SETUP_EXE = "VBCABLE_Setup_x64.exe"
DEVICE_HINT = "CABLE Output"            # 설치되면 dshow 녹음 장치 목록에 이 이름이 보임
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

WIN_HINT = ("VB-CABLE 자동 설치는 Windows 전용입니다. 수동: "
            "https://vb-audio.com/Cable/ 에서 받아 VBCABLE_Setup_x64.exe 실행.")


def _say(msg: str) -> None:
    print(msg, flush=True)


def _dshow_text(run: Callable = subprocess.run) -> str:
    """ffmpeg 의 dshow 장치 목록(표준에러로 나옵니다). ffmpeg 가 없으면 ''."""
    try:
        from .recorder.ffmpeg_util import find_ffmpeg
        ff = find_ffmpeg()
    except Exception:
        return ""
    try:
        proc = run([ff, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                   capture_output=True, text=True, encoding="utf-8", errors="replace",
                   timeout=30, creationflags=_NO_WINDOW)
    except Exception:
        return ""
    return (proc.stderr or "") + (proc.stdout or "")


def installed(*, run: Callable = subprocess.run, platform: str = sys.platform) -> bool:
    """'CABLE Output' 녹음 장치가 보이면 설치된 것."""
    if not platform.startswith("win"):
        return False
    return DEVICE_HINT.lower() in _dshow_text(run).lower()


def _extract_setup(zip_path: Path, into: Path) -> Path:
    """zip 을 풀고 VBCABLE_Setup_x64.exe 경로. 바깥을 가리키는 경로가 있으면 거부(zip-slip)."""
    into.mkdir(parents=True, exist_ok=True)
    base = into.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for m in z.namelist():
            t = (base / m).resolve()
            if t != base and base not in t.parents:
                raise OSError(f"압축 안 경로가 바깥을 가리킴: {m}")
        z.extractall(base)
    hits = sorted(base.glob(f"**/{SETUP_EXE}"))
    if not hits:
        raise OSError(f"압축 안에 {SETUP_EXE} 가 없습니다")
    return hits[0]


def _is_admin() -> bool:
    if os.name != "nt":
        return os.geteuid() == 0 if hasattr(os, "geteuid") else True
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


UAC_CANCELLED = 1223           # 사용자가 UAC 창에서 '아니요'(tasks.py 와 같은 값)


def _rerun_elevated(*, run: Callable, say: Callable[[str], None]) -> str:
    """관리자가 아니면 UAC 로 자신을 다시 실행해 설치(tasks 의 승격과 같은 방식).

    setup.bat 은 더블클릭(비관리자)으로 돌고, tasks ensure 는 스스로 UAC 로 승격합니다.
    vbcable 도 똑같이 승격해야 setup.bat 에서 자동 설치가 됩니다. 승격된 프로세스는
    '--elevated' 로 돌아 다시 승격하지 않고 바로 설치합니다. 끝난 뒤 장치 유무로 판단.
    """
    exe = sys.executable
    src = str(Path(__file__).resolve().parents[2] / "src")
    # 승격된 PowerShell: PYTHONPATH 설정 후 venv 파이썬으로 --elevated 재실행.
    inner = f"$env:PYTHONPATH='{src}'; & '{exe}' -m syncnote.vbcable_fetch --elevated"
    cmd = ("try { $p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
           "-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-Command','"
           + inner.replace("'", "''") + "'; exit $p.ExitCode } catch { exit "
           + str(UAC_CANCELLED) + " }")
    say("VB-CABLE 설치에 관리자 권한이 필요합니다 — 뜨는 UAC 창에서 '예' 를 누르세요...")
    try:
        cp = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
                 capture_output=True, text=True, encoding="utf-8", errors="replace",
                 timeout=600, creationflags=_NO_WINDOW)
        rc = int(getattr(cp, "returncode", 1) or 0)
    except Exception as exc:                 # noqa: BLE001 — 승격 실패도 setup 을 막지 않음
        say(f"관리자 권한으로 다시 실행하지 못했습니다: {exc}\n  {WIN_HINT}")
        return "skip"
    if rc == UAC_CANCELLED:
        say("UAC 에서 취소돼 VB-CABLE 을 설치하지 않았습니다(관리자로 다시 실행하면 설치됩니다).")
        return "skip"
    if installed(run=run):
        say("VB-CABLE 설치 완료('CABLE Output' 장치 생김).")
        return "installed"
    say("설치 시도 후에도 'CABLE Output' 이 안 보입니다 — 재부팅 뒤 보이거나 로그를 확인하세요.")
    return "pending-reboot"


def _fetch_verified(work: Path, candidates, download: Callable,
                    say: Callable[[str], None]) -> tuple[Path | None, list[str]]:
    """후보를 앞에서부터 받아 '검증에 성공한 첫 후보'의 setup exe 경로를 돌려줍니다.

    정규화 폴백/롤백: 한 후보가 실패(망·끊김·크기/SHA 불일치·압축 이상)하면 그 후보가 만든
    파일을 지우고(롤백) 다음 후보로 넘어갑니다. 전부 실패하면 (None, 사유들). 검증 안 된
    파일은 절대 넘기지 않습니다.
    """
    reasons: list[str] = []
    zip_path = work / "vbcable.zip"
    xdir = work / "x"
    for c in candidates:
        # 이전 후보의 흔적을 지우고 시작(정규화 — 깨끗한 상태에서 다음 시도)
        zip_path.unlink(missing_ok=True)
        shutil.rmtree(xdir, ignore_errors=True)
        try:
            say(f"VB-CABLE({c.label})를 VB-Audio 에서 받습니다...")
            download(zip_path, url=c.url, sha256=c.sha256, size=c.size)
            return _extract_setup(zip_path, xdir), reasons
        except Exception as exc:             # noqa: BLE001 — 이 후보만 실패, 다음으로
            reasons.append(f"{c.label}: {exc}")
            log.warning("VB-CABLE %s 실패 — 다음 후보로: %s", c.label, exc)
            zip_path.unlink(missing_ok=True)  # 받다 만 것 정리(롤백)
            shutil.rmtree(xdir, ignore_errors=True)
    return None, reasons


# 드라이버 설치가 녹음을 끊지 않도록: '라이브 오디오 캡처' 를 보는 잠금 파일들.
# recording.lock = 강의 녹화·중계(cli record/stream 이 _run_recording_locked 로 잡음),
# alfred.lock = Alfred 녹화·중계(alfred __main__ 가 잡음). 둘 다 recorder.lock 포맷입니다.
_CAPTURE_LOCKS = ("recording.lock", "alfred.lock")
_INSTALL_LOCK = "vbcable_install.lock"


def _state_dir() -> Path | None:
    """녹화 잠금이 있는 state 폴더(레코더와 같은 cfg.data_dir 기준). 못 구하면 None.

    vbcable_fetch 는 설정이 조금 틀려도 돌아야 하므로 lenient 로 읽습니다. 아예 못 읽으면
    None 을 돌려주고, 그러면 아래 게이트는 열린 채로 둡니다 — 그 상태면 녹화도 못 하니까요.
    """
    try:
        from .config import load as _cfg_load
        from .paths import Layout
        return Layout(_cfg_load(lenient=True).data_dir).state
    except Exception:                        # noqa: BLE001 — 설정 못 읽으면 게이트 없이 진행
        return None


def _active_capture(state_dir: Path | None) -> str:
    """라이브(검증된) 오디오 캡처가 있으면 그 라벨, 없으면 ''.

    updater.recording_now 과 같은 방식으로 '검증된 라이브'(_stale: PID 생존 + 신선도)만
    봅니다 — stale 이거나 죽은 PID 가 남긴 잠금은 설치를 영원히 막지 않습니다(레드팀이 경고한
    함정 회피). 참고: 강의 '송출만'(stream start)은 파일 잠금이 없어 여기서는 못 잡으므로,
    드라이버 설치는 수업 중이 아닐 때 하는 것이 원칙입니다(setup/운영 시점).
    """
    if state_dir is None:
        return ""
    try:
        from .recorder import lock as rec_lock
        sd = Path(state_dir)
        for name in _CAPTURE_LOCKS:
            info = rec_lock.read(sd / name)
            if info is not None and not rec_lock._stale(info):
                return info.label or name
    except Exception:                        # noqa: BLE001 — 잠금 확인 실패가 설치를 영원히 막지 않게
        return ""
    return ""


def install(*, run: Callable = subprocess.run, say: Callable[[str], None] = _say,
            platform: str = sys.platform, download: Callable = _verified_download,
            candidates=CANDIDATES, elevated: bool = False,
            state_dir: Path | None = None) -> str:
    """없으면 받아서 조용히 설치. 예외를 던지지 않습니다(설치가 안 돼도 setup 을 안 막음).

    반환:
      'present'         이미 설치돼 있음
      'installed'       방금 설치해 'CABLE Output' 장치 생김
      'pending-reboot'  설치는 했지만 아직 장치가 안 보임(재부팅 뒤 보일 수 있음)
      'deferred'        라이브 녹화/중계 중이라 설치를 미룸(드라이버 설치가 녹음을 끊을 수 있어서)
      'busy'            다른 VB-CABLE 설치가 진행 중(동시 설치 방지)
      'failed-download' 모든 다운로드 후보 실패 — 시스템은 그대로(아무것도 설치/변경 안 함)
      'failed-install'  검증된 파일로 설치를 돌렸으나 설치 프로그램이 실패
      'skip'            Windows 가 아님 / 관리자 아님
    """
    if not platform.startswith("win"):
        say(WIN_HINT)
        return "skip"
    # 확인(CHECK)은 라이브 녹화 중에도 안전합니다(dshow 장치 열거만 — 캡처 핀을 열지 않음).
    # 그래서 먼저 그대로 확인합니다. 이 단계는 절대 게이트하지 않습니다.
    if installed(run=run, platform=platform):
        say("VB-CABLE 가 이미 설치돼 있습니다('CABLE Output' 장치 있음).")
        return "present"
    # 여기서부터는 '설치(드라이버)' 경로입니다. 드라이버 설치는 오디오 서비스를 재시작시켜
    # (엔드포인트 재열거) 진행 중인 강의 녹화·Alfred·중계를 조용히/복구불가하게 끊을 수 있어
    # (AUDCLNT_E_DEVICE_INVALIDATED), '검증된 라이브 캡처' 가 있으면 미룹니다. UAC 도 띄우지
    # 않습니다(설치할 게 아니면 권한을 올릴 이유가 없음).
    busy = _active_capture(state_dir)
    if busy:
        say(f"녹화/중계 진행 중('{busy}') — VB-CABLE 설치를 미룹니다. 드라이버 설치가 진행 "
            "중인 녹음을 끊을 수 있어, 수업이 끝난 뒤 setup.bat/doctor.bat 재실행 시 자동 설치됩니다.")
        return "deferred"
    if not _is_admin():
        if elevated:
            # 승격해서 다시 들어왔는데도 관리자가 아니면(승격 실패) 멈춥니다 — 재귀 방지.
            say("관리자 권한을 얻지 못했습니다 — 설치하지 않았습니다.")
            return "skip"
        return _rerun_elevated(run=run, say=say)    # 비관리자: UAC 로 스스로 승격
    return _do_install(run=run, say=say, platform=platform, download=download,
                       candidates=candidates, state_dir=state_dir)


def _do_install(*, run: Callable, say: Callable[[str], None], platform: str,
                download: Callable, candidates, state_dir: Path | None) -> str:
    """관리자 권한에서 실제 다운로드+설치.

    - 동시 설치를 직렬화합니다(여러 스크립트가 겹쳐 돌아도 설치 프로그램은 한 번만).
    - 설치 '직전' 에 라이브 캡처를 한 번 더 확인합니다(UAC·다운로드 사이에 녹화가 시작됐을 수
      있음 — TOCTOU). 그 사이 녹화가 시작됐으면 받은 파일을 쓰지 않고 미룹니다.
    """
    from contextlib import ExitStack

    from .recorder import lock as rec_lock
    from .recorder.lock import RecordingBusy

    # hold 는 @contextmanager 라 RecordingBusy 가 __enter__(= enter_context) 에서 납니다.
    # 그래서 enter_context 를 try 안에서 불러 '다른 설치 진행 중' 을 여기서 잡습니다.
    stack = ExitStack()
    if state_dir is not None:
        try:
            stack.enter_context(
                rec_lock.hold(Path(state_dir) / _INSTALL_LOCK, "vbcable-install", "vbcable"))
        except RecordingBusy:
            say("다른 VB-CABLE 설치가 진행 중입니다 — 이번에는 건너뜁니다.")
            return "busy"
    with stack:
        work = Path(tempfile.mkdtemp(prefix="vbcable-"))
        try:
            setup, reasons = _fetch_verified(work, candidates, download, say)
            if setup is None:
                # 모든 후보 실패: 시스템을 전혀 건드리지 않았습니다(임시폴더만 아래 finally 에서 정리).
                say("VB-CABLE 자동 설치 실패 — 모든 다운로드 후보가 실패했습니다(시스템은 그대로):")
                for r in reasons:
                    say("  - " + r)
                say("  " + WIN_HINT)
                return "failed-download"
            # TOCTOU: 다운로드 동안 녹화/중계가 시작됐을 수 있으니 설치 직전 다시 확인.
            busy = _active_capture(state_dir)
            if busy:
                say(f"녹화/중계가 시작됨('{busy}') — 받은 설치 파일을 쓰지 않고 미룹니다"
                    "(다음 실행 때 설치).")
                return "deferred"
            say("설치 중(조용히) — Windows 가 드라이버 설치를 한 번 물어볼 수 있습니다...")
            try:
                # -i 설치, -h 창 숨김. 드라이버라 관리자 + 서명 확인이 필요할 수 있습니다.
                run([str(setup), "-i", "-h"], timeout=180, creationflags=_NO_WINDOW)
            except Exception as exc:         # noqa: BLE001 — 설치 실행 실패도 setup 을 안 막음
                say(f"VB-CABLE 설치 프로그램 실행 실패: {exc}\n  {WIN_HINT}")
                return "failed-install"
            if installed(run=run, platform=platform):
                say("VB-CABLE 설치 완료('CABLE Output' 장치 생김).")
                return "installed"
            say("설치는 했지만 아직 'CABLE Output' 이 안 보입니다 — 재부팅 뒤에 보일 수 있습니다.")
            return "pending-reboot"
        finally:
            shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------------------
# 핀(pin) 만들 때 퍼블리셔 서명 교차검증
#
# 런타임 설치는 위에서 SHA-256 하드 게이트(+후보 폴백)로만 합니다 — 오프라인에서도 견고하고,
# '우리가 검증한 바로 그 바이트' 만 설치합니다(다중에이전트 결론: 서명 검증으로 SHA 를 '대체'
# 하면 다운그레이드 공격으로 더 위험해짐 — 정품 서명된 구버전 취약 팩이 통과함).
#
# 대신 '새 버전의 SHA 를 고정(pin)할 때' 그 바이트가 진짜 VB-Audio 가 서명한 것인지 Authenticode
# 로 교차검증합니다 — 손으로 잰 해시의 '첫 다운로드를 무조건 믿는(TOFU)' 약점을 없앱니다.
# 결정 로직(signer_ok)은 순수 함수라 Linux CI 에서 가짜 verifier 로 결정표를 시험합니다.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SignatureResult:
    status: str                 # Get-AuthenticodeSignature 의 Status 열거형 이름(문화 무관): Valid/NotSigned/...
    signer_org: str             # 서명 인증서 subject 의 O= 값
    issuer_org: str             # 발급 CA(issuer) 의 O= 값
    chain_len: int              # 인증서 체인 길이(>1 이어야 self-signed 가 아님)
    root_trusted: bool          # 체인이 신뢰 루트까지 올라갔는가


# 정확히 일치해야 하는 서명자 O=(부분일치 금지 — 동명이인·호모글리프·꼬리문자 우회 방지).
# 2026-11-30 실측: VBCABLE_Setup_x64.exe = GlobalSign EV, O=BUREL VINCENT Entrepreneur individuel.
# 미래의 법인명 변경(예: VB-Audio 법인)은 그 '정확한' O= 를 여기에 추가해서만 허용합니다.
EXPECTED_SIGNER_ORGS = frozenset({"burel vincent entrepreneur individuel"})
EXPECTED_ISSUER_SUBSTR = "globalsign"    # 발급 CA 조직명에 이 문자열이 있어야(체인 뿌리 확인 보조)


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", str(s or "")).strip().casefold()


def _dn_org(dn: str) -> str:
    """DN 문자열에서 O= 값. 예: 'CN=x, O=Acme Corp, C=FR' -> 'Acme Corp'."""
    m = re.search(r'(?:^|,)\s*O=("?)(.*?)\1\s*(?:,|$)', str(dn or ""))
    return m.group(2).strip() if m else ""


def signer_ok(r: SignatureResult) -> bool:
    """핀 대상 바이트의 서명이 '진짜 VB-Audio' 인지. 모두 AND, fail-closed.

    Status==Valid 만으로는 '아무나 산/훔친 인증서로 서명한 것' 도 통과하므로(필요조건일 뿐),
    정확한 서명자 O= + 발급 CA + 신뢰 루트 체인(self-signed 아님)을 모두 요구합니다.
    """
    return (
        r.status == "Valid"
        and r.root_trusted
        and r.chain_len > 1                                  # self-signed(길이 1) 거부
        and _norm(r.signer_org) in EXPECTED_SIGNER_ORGS      # 정확히 일치(부분일치 아님)
        and EXPECTED_ISSUER_SUBSTR in _norm(r.issuer_org)
    )


class WinAuthenticodeVerifier:
    """Windows 에서 Get-AuthenticodeSignature + X509Chain 으로 서명을 구조화해 돌려줍니다."""

    def verify(self, exe_path: Path, *, run: Callable = subprocess.run) -> SignatureResult:
        ps = (
            "$ErrorActionPreference='Stop';"
            "$s=Get-AuthenticodeSignature -LiteralPath $args[0];"
            "$c=$s.SignerCertificate;"
            "$chain=New-Object Security.Cryptography.X509Certificates.X509Chain;"
            "$built=$false;$len=0;"
            "if($c){$built=$chain.Build($c);$len=$chain.ChainElements.Count};"
            "[pscustomobject]@{status=$s.Status.ToString();"
            "subject=if($c){$c.Subject}else{''};issuer=if($c){$c.Issuer}else{''};"
            "built=$built;len=$len}|ConvertTo-Json -Compress"
        )
        try:
            proc = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps,
                        str(exe_path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60,
                       creationflags=_NO_WINDOW)
            data = json.loads((proc.stdout or "").strip() or "{}")
        except Exception as exc:                 # noqa: BLE001 — 검증 불가 = fail-closed
            return SignatureResult("UnknownError:" + exc.__class__.__name__, "", "", 0, False)
        return SignatureResult(
            status=str(data.get("status", "UnknownError")),
            signer_org=_dn_org(data.get("subject", "")),
            issuer_org=_dn_org(data.get("issuer", "")),
            chain_len=int(data.get("len", 0) or 0),
            root_trusted=bool(data.get("built", False)),
        )


def _plain_download(url: str, dest: Path, *, timeout: float = 90) -> Path:
    """핀 만들 때만 쓰는 단순 다운로드(sha 를 아직 모르므로). HTTPS 만 허용."""
    if not url.lower().startswith("https://"):
        raise OSError(f"https 가 아닙니다: {url}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "syncnote-setup (VB-CABLE pin)"})
    with netssl.urlopen(req, timeout=timeout) as resp, dest.open("wb") as fh:  # noqa: S310 (https 강제)
        shutil.copyfileobj(resp, fh)
    return dest


def verify_url(url: str, *, download: Callable = _plain_download,
               verifier=None, run: Callable = subprocess.run) -> dict:
    """url 을 받아 서명을 교차검증하고 pin 값을 돌려줍니다. 서명이 안 맞으면 ok=False.

    반환 {ok, sha256, size, signer, status, reason}. 시스템은 안 건드립니다(임시폴더만).
    """
    verifier = verifier or WinAuthenticodeVerifier()
    work = Path(tempfile.mkdtemp(prefix="vbcable-pin-"))
    try:
        zip_path = work / "pack.zip"
        download(url, zip_path)
        data = zip_path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        size = len(data)
        setup = _extract_setup(zip_path, work / "x")
        res = verifier.verify(setup, run=run) if hasattr(verifier, "verify") else verifier(setup)
        ok = signer_ok(res)
        return {"ok": ok, "sha256": sha, "size": size, "signer": res.signer_org,
                "status": res.status,
                "reason": "" if ok else f"서명 불합격(status={res.status}, O={res.signer_org!r})"}
    except Exception as exc:                     # noqa: BLE001 — 핀 도구, fail-closed
        return {"ok": False, "sha256": "", "size": 0, "signer": "", "status": "error",
                "reason": str(exc)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def cmd_pin(urls, *, verifier=None) -> int:
    """후보(또는 --url)를 받아 서명 검증 후 '고정할 Candidate(...) 줄' 을 출력.

    서명이 VB-Audio 가 아니면 그 줄을 '출력하지 않습니다'(검증 안 된 바이트를 핀하지 않게).
    """
    urls = list(urls) or [c.url for c in CANDIDATES]
    any_ok = False
    for url in urls:
        label = url.rstrip("/").split("/")[-1].replace("VBCABLE_Driver_", "").replace(".zip", "")
        r = verify_url(url, verifier=verifier)
        if r["ok"]:
            any_ok = True
            print(f'# 서명 확인됨: {r["signer"]} (status={r["status"]})')
            print(f'Candidate("{label}", "{url}",')
            print(f'          "{r["sha256"]}", {r["size"]}),')
        else:
            print(f"# [거부] {url} — {r['reason']}")
    return 0 if any_ok else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m syncnote.vbcable_fetch",
                                description="VB-CABLE 가상 오디오 케이블 설치(Alfred 채널용)")
    p.add_argument("--check", action="store_true", help="설치 여부만 확인(설치 안 함)")
    p.add_argument("--pin", nargs="*", metavar="URL",
                   help="서명을 교차검증해 고정할 Candidate 줄을 출력(인자 없으면 현재 후보들)")
    p.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)  # 내부용: UAC 승격 재실행
    args = p.parse_args(argv)
    if args.check:
        ok = installed()
        print("CABLE Output 있음" if ok else "CABLE Output 없음")
        return 0 if ok else 1
    if args.pin is not None:
        return cmd_pin(args.pin)
    # state 폴더(녹화 잠금 위치)를 레코더와 같은 방식으로 구해, 라이브 녹화/중계 중에는
    # 드라이버 설치를 미루게 합니다(확인은 그대로 함). 승격된 자식도 main 을 거쳐 여기서
    # 다시 구하므로 UAC 뒤에 녹화가 시작된 경우도 잡힙니다.
    install(elevated=args.elevated, state_dir=_state_dir())
    return 0           # 반환값과 무관하게 0 — 설치 실패가 setup 을 막지 않음


if __name__ == "__main__":
    sys.exit(main())
