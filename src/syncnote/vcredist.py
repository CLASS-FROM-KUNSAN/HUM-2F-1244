"""Microsoft Visual C++ 2015-2022 재배포 패키지 — 없으면 설치(전사의 필수 조건).

전사에 쓰는 ctranslate2(faster-whisper)·onnxruntime(VAD) 휠은 MSVCP140.dll·MSVCP140_1.dll 을 가져다
쓰는데 휠 안에 들어 있지 않습니다. Windows 10 에 기본으로 있는 것은 UCRT 뿐이라, 재배포 패키지가 없는 PC
(갓 설치한 1607 LTSB 등)에서는 `import faster_whisper` 가 'DLL load failed' 로 끝나 전사가 통째로
안 됩니다(2026-12-26 다중 에이전트 검토 — 개발 PC 는 이미 깔려 있어서 가려졌음).

  0) 있으면 끝(System32 의 vcruntime140·msvcp140·msvcp140_1 [+ x64 vcruntime140_1]).
  1) 녹화·중계 중이면 미룸(실행 중인 프로세스가 쓰는 DLL 을 바꾸면 재부팅이 필요해질 수 있음).
  2) 공식 최신판(aka.ms/vs/17/release/vc_redist.<x64|arm64|x86>.exe)을 받아 서명자가 Microsoft
     Corporation 인지 확인 → `/install /quiet /norestart`(관리자가 아니면 UAC 한 번).
     종료 0·3010(재부팅 필요)·1638(더 새 판이 있음)·1641 은 성공.
"""

from __future__ import annotations

import os
import platform
import sys
import tempfile
import urllib.request
from pathlib import Path

from . import netssl
from .logging_setup import get as get_logger

log = get_logger("vcredist")

URL = "https://aka.ms/vs/17/release/vc_redist.{arch}.exe"
SIGNER = "Microsoft Corporation"
OK_CODES = (0, 1638, 1641, 3010)


def arch() -> str:
    """이 Python 의 비트(재배포 패키지는 그 비트용이 필요). 64비트 Windows 의 32비트 Python 은 x86."""
    m = platform.machine().lower()
    if sys.maxsize <= 2**32:
        return "x86"
    return "arm64" if m in ("arm64", "aarch64") else "x64"


def required_dlls(a: str | None = None) -> list[str]:
    a = a or arch()
    names = ["vcruntime140.dll", "msvcp140.dll", "msvcp140_1.dll"]
    if a in ("x64", "arm64"):
        names.append("vcruntime140_1.dll")
    return names


def missing(system_dir: Path | None = None, a: str | None = None) -> list[str]:
    """빠진 DLL 이름. Windows 가 아니면 [] (해당 없음)."""
    if os.name != "nt" and system_dir is None:
        return []
    d = Path(system_dir or Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32")
    return [n for n in required_dlls(a) if not (d / n).is_file()]


def _download(url: str, dest: Path, timeout: int = 300) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "syncnote"})
        with netssl.urlopen(req, timeout=timeout) as r, dest.open("wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
    except Exception as exc:  # noqa: BLE001
        log.warning("VC++ 재배포 패키지를 내려받지 못했습니다(%s): %s", url, exc)
        dest.unlink(missing_ok=True)
        return False
    return dest.stat().st_size > 1_000_000


def _verify(path: Path) -> bool:
    from .vault import _signed_by
    return _signed_by(path, SIGNER)


def _run(cmd: list[str], timeout: int) -> int:
    from .stream.ts_install import _run as run_elevated  # 관리자가 아니면 UAC(RunAs)로 한 번
    return run_elevated(cmd, timeout)


def _live() -> str:
    try:
        from .vault import live_capture
        return live_capture()
    except Exception:  # noqa: BLE001
        return ""


def ensure(*, download=_download, verify=_verify, run=_run, check=missing, live=_live,
           timeout: int = 600) -> tuple[int, str]:
    """(종료 코드, 설명). 0 있음·설치됨, 1 실패, 3 녹화·중계 중이라 미룸."""
    gone = check()
    if not gone:
        return 0, "VC++ 런타임 있음"
    busy = live()
    if busy:
        return 3, f"녹화/중계 중이라 VC++ 런타임 설치를 미룹니다({busy})"
    a = arch()
    url = URL.format(arch=a)
    work = Path(tempfile.mkdtemp(prefix="vcredist-"))
    exe = work / f"vc_redist.{a}.exe"
    try:
        log.warning("VC++ 런타임이 없어(%s) 설치합니다 — 전사(faster-whisper)에 필요", ", ".join(gone))
        if not download(url, exe):
            return 1, "내려받기 실패"
        if not verify(exe):
            return 1, "서명 확인 실패(Microsoft Corporation 이 아님) — 실행하지 않음"
        code = run([str(exe), "/install", "/quiet", "/norestart"], timeout)
        if code not in OK_CODES:
            return 1, f"설치 실패(종료 {code})"
        still = check()
        if still:
            return 1, f"설치했다는데 아직 없음: {', '.join(still)}"
        return 0, "VC++ 런타임 설치됨" + (" — 재부팅 뒤 완전히 적용" if code in (1641, 3010) else "")
    finally:
        import shutil
        shutil.rmtree(work, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    del argv                                         # 인자 없음(호환용)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    code, msg = ensure()
    print(msg)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
