"""다른 드라이브로 넘긴 녹화를 VeraCrypt 암호 컨테이너에 — 녹화한 PC 사용자만 읽고 씀.

사용자 결정(2026-12-12):
  - C: 가 모자라 다른 드라이브(storage.py)에 쓸 때 VeraCrypt 가상 볼륨 안에 씁니다.
    Windows Home 에는 EFS·BitLocker 가 없어서입니다. 다른 PC 에 꽂으면 읽을 수도 없습니다.
  - 컨테이너는 세그먼트마다 하나, 암호도 하나씩(무작위). 업로드가 끝나면 모두 지웁니다.
  - 암호는 올리는 파일의 메타데이터에도 남깁니다 — 세그먼트마다 따로라서, 공개 저장소에
    남아도 이미 올라간 그 녹화만 열 수 있습니다(더 드러나는 것 없음).
  - 만든 파일은 모두 숨김(hidden).
  - VeraCrypt 가 없으면 winget 으로 조용히 설치를 시도하고, 안 되면 다른 드라이브에 쓰지 않고
    C: 에 계속 씁니다(암호 없이 다른 드라이브에 두지 않음).

'그 PC 의 그 사용자만':
  - 암호는 PC 에 Windows DPAPI(사용자 범위)로 봉인해 둡니다. 같은 PC 의 같은 Windows
    계정만 풀 수 있고, 다른 PC·다른 계정은 풀지 못합니다.
  - 컨테이너 파일이 NTFS 위에 있으면 접근 목록(ACL)도 그 사용자만으로 좁힙니다(FAT/exFAT USB
    에는 ACL 이 없어 암호화가 유일한 보호입니다).
  - 마운트돼 있는 동안 그 드라이브 글자는 그 PC 의 다른 로그온 사용자에게도 보입니다. 그래서
    녹화·업로드에 필요한 동안만 마운트하고 끝나면 바로 해제합니다.

드라이브 글자는 26개뿐이라 세그먼트마다 하나씩 마운트해 두지 않습니다. 쓰는 동안·올리는
동안만 마운트하고 해제합니다.
"""

from __future__ import annotations

import ctypes
import functools
import json
import os
import secrets
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import netssl
from .durable import durable_write, durable_write_text
from .logging_setup import get as get_logger

log = get_logger("vault")

SUFFIX = ".hc"
VAULT_DIR = ".v"                          # 다른 드라이브의 sync-note-overflow 아래(숨김)
KEY_DIR = "vault_keys"                    # <data>/state 아래 — DPAPI 로 봉인한 암호
DEFAULT_SIZE = "8G"                       # 동적(필요한 만큼 커짐) — NTFS 에서
FIXED_SIZE = "2G"                         # exFAT/FAT 는 동적이 안 됨 — 세그먼트 하나면 충분
FILE_ATTRIBUTE_HIDDEN = 0x2
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _is_windows() -> bool:
    """Windows 인가. 테스트가 os.name 을 직접 바꾸면 pathlib 까지 흔들려(실측 CI 깨짐) 이걸 씁니다."""
    return os.name == "nt"


class VaultUnavailable(RuntimeError):
    """VeraCrypt 를 쓸 수 없음 — 다른 드라이브에 쓰지 않고 원래 자리에."""


class VaultRejected(VaultUnavailable):
    """컨테이너 파일은 확실히 있고 읽히는데, 가진 암호(암호 파일·키링)가 모두 거부됨 — 영구 실패.
    (실측: 틀린 암호는 /silent 에서 대화상자 없이 코드 1. 파일 없음도 코드 1 이라, 파일이 있고
    읽힌다는 것을 먼저 확인한 경우에만 이것으로 봄.)"""


# ---------------------------------------------------------------------------
#  DPAPI — 이 PC 의 이 Windows 사용자만 풀 수 있게 봉인
# ---------------------------------------------------------------------------

class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> _Blob:
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def protect(data: bytes) -> bytes:
    if os.name != "nt":
        raise VaultUnavailable("DPAPI 는 Windows 에서만")
    out = _Blob()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(_blob(data)), None, None, None, None,
                                                  0x1, ctypes.byref(out)):     # UI_FORBIDDEN
        raise OSError(ctypes.GetLastError(), "CryptProtectData 실패")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def unprotect(data: bytes) -> bytes:
    if os.name != "nt":
        raise VaultUnavailable("DPAPI 는 Windows 에서만")
    out = _Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(_blob(data)), None, None, None, None,
                                                    0x1, ctypes.byref(out)):
        raise OSError(ctypes.GetLastError(), "CryptUnprotectData 실패(다른 PC·다른 계정)")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


# ---------------------------------------------------------------------------
#  숨김 · 접근 목록
# ---------------------------------------------------------------------------

def hide(path: Path) -> None:
    """숨김 속성(사용자 결정: 전부 숨김). 실패해도 넘어갑니다."""
    if os.name != "nt":
        return
    try:
        k = ctypes.windll.kernel32
        attrs = k.GetFileAttributesW(str(path))
        if attrs != 0xFFFFFFFF:
            k.SetFileAttributesW(str(path), attrs | FILE_ATTRIBUTE_HIDDEN)
    except Exception as exc:  # noqa: BLE001
        log.debug("숨기지 못함(%s): %s", path, exc)


def write_hidden_text(path: Path, text: str) -> None:
    """숨김 파일에 쓰기 — 정전에도 반쪽이 안 남게(durable). Windows 는 이미 있는 숨김 파일을 쓰기로
    열면 거부하지만(실측) 임시 파일 → os.replace 는 숨김 파일 위에도 됨(결과는 다시 숨김)."""
    durable_write_text(Path(path), text, hidden=True)


def is_hidden(path: Path) -> bool:
    if os.name != "nt":
        return False
    attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
    return attrs != 0xFFFFFFFF and bool(attrs & FILE_ATTRIBUTE_HIDDEN)


def owner_only(path: Path) -> bool:
    """NTFS 면 이 사용자만 읽고 쓰게(상속 끊고 현재 사용자 전체 권한만). FAT/exFAT 면 False."""
    if os.name != "nt":
        return False
    user = os.environ.get("USERNAME", "")
    if not user:
        return False
    r = subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(F)"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=_NO_WINDOW)
    return r.returncode == 0


def filesystem_of(path: Path) -> str:
    """드라이브의 파일 시스템 이름(NTFS/exFAT/FAT32). 모르면 ''."""
    if os.name != "nt":
        return ""
    root = Path(path).resolve().anchor or str(path)[:3]
    name = ctypes.create_unicode_buffer(64)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(root), None, 0, None, None,
                                                      None, name, 64)
    return name.value if ok else ""


# ---------------------------------------------------------------------------
#  VeraCrypt
# ---------------------------------------------------------------------------

@dataclass
class Tools:
    veracrypt: Path
    formatter: Path


def find_tools() -> Tools | None:
    for base in (os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                 os.environ.get("PROGRAMW6432", r"C:\Program Files"),
                 os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")):
        d = Path(base) / "VeraCrypt"
        if (d / "VeraCrypt.exe").is_file() and (d / "VeraCrypt Format.exe").is_file():
            return Tools(d / "VeraCrypt.exe", d / "VeraCrypt Format.exe")
    exe = shutil.which("VeraCrypt.exe")
    if exe and (Path(exe).with_name("VeraCrypt Format.exe")).is_file():
        return Tools(Path(exe), Path(exe).with_name("VeraCrypt Format.exe"))
    return None


def is_admin() -> bool:
    """이 프로세스가 이미 관리자 권한으로 돌고 있는가."""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def ensure_tools() -> Tools:
    """설치돼 있으면 그 경로를, 없으면 VaultUnavailable. **설치는 하지 않습니다.**

    녹화 핫패스(_segment_dir → create → ensure_tools)에서 불립니다. 사용자 결정(2026-12-12):
    설치는 녹화와 완전히 분리해 doctor·setup 에서만(install_veracrypt). 녹화 중에는 없으면
    그냥 C: 로 물러섭니다 — winget·UAC·다운로드가 녹화 시작을 지연시키지 않게.
    """
    t = find_tools()
    if t is None:
        raise VaultUnavailable("VeraCrypt 를 쓸 수 없습니다(설치되지 않음 — doctor·setup 에서 설치)")
    return t


# ---------------------------------------------------------------------------
#  설치 — 녹화와 분리된 경로(doctor·setup)에서만 부릅니다
# ---------------------------------------------------------------------------
# 공식 MSI(Launchpad). winget 은 이 환경에서 UAC·마법사 창을 기다리며 멈추는 일이 잦아(실측),
# 서명을 확인한 MSI 의 실제 설치 마법사 창을 띄워 UI Automation 으로 눌러 설치합니다(/qn 안 씀). 버전·주소는 환경변수로 덮을 수 있습니다.
MSI_VERSION = "1.26.31"
MSI_URL = (f"https://github.com/veracrypt/VeraCrypt/releases/download/"
           f"VeraCrypt_{MSI_VERSION}/VeraCrypt_Setup_x64_{MSI_VERSION}.msi")
MSI_SIGNER = "IDRIX"            # Authenticode 서명자(인증서 주체)에 이 문자열이 있어야 실행
# 핀한 SHA-256(VeraCrypt_Setup_x64_1.26.31.msi). 실측으로 공식 GitHub 다운로드·사용자 업로드가
# 동일함을 확인. 버전(MSI_VERSION)을 올리면 이 값도 함께 바꿉니다. 빈 문자열이면 해시 검사 생략.
MSI_SHA256 = "6b0dbcc1d6910ec9f045689dd29172b4ae825b5fdcdae1a2d5f1e5b692782265"

# 1.26.18 부터 VeraCrypt 최소 사양이 Windows 10 1809(17763) — 그 전 빌드(1607 LTSB 14393 등)는
# 1.26.18 직전 판인 1.26.15 로(1.26.16·17 은 없음, 릴리스 노트 확인 2026-12-26). 해시·서명(IDRIX)은
# 직접 받아 확인한 값. 사용자 결정: 오래된 Windows 10 도 막지 않음.
LEGACY_MAX_BUILD = 17763
LEGACY_MSI_VERSION = "1.26.15"
LEGACY_MSI_URL = (f"https://github.com/veracrypt/VeraCrypt/releases/download/"
                  f"VeraCrypt_{LEGACY_MSI_VERSION}/VeraCrypt_Setup_x64_{LEGACY_MSI_VERSION}.msi")
LEGACY_MSI_SHA256 = "b04253864adad522669ad69e94e55945a0736a8c4aeb6742357228120d342cf7"


def legacy_windows() -> bool:
    """VeraCrypt 1.26.18+ 를 못 쓰는 Windows(10 의 1809 전 빌드, 또는 그보다 오래됨)인가."""
    try:
        from .inventory import windows_version
        v = windows_version()
    except Exception:  # noqa: BLE001
        return False
    return v is not None and v.build > 0 and (v.major < 10 or v.build < LEGACY_MAX_BUILD)


def _verify_legacy_msi(path: Path, signer: str) -> bool:
    if _sha256(path).lower() != LEGACY_MSI_SHA256:
        log.error("구판 MSI 해시가 핀한 값과 다릅니다 — 설치하지 않습니다: %s", path.name)
        return False
    return _signed_by(path, signer)
_install_tried = False


def _download(url: str, dest: Path, timeout: int) -> bool:
    import urllib.request

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "syncnote"})
        with netssl.urlopen(req, timeout=timeout) as r, dest.open("wb") as f:  # noqa: S310
            shutil.copyfileobj(r, f)
    except Exception as exc:  # noqa: BLE001 — 네트워크 차단·지연 등: 설치 안 함
        log.error("VeraCrypt MSI 를 내려받지 못했습니다(%s): %s", url, exc)
        dest.unlink(missing_ok=True)
        return False
    return dest.exists() and dest.stat().st_size > 0


def _sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify_msi(path: Path, signer: str) -> bool:
    """핀한 SHA-256(버전 고정이라 알 때)과 Authenticode 서명(서명자)을 둘 다 확인."""
    if MSI_SHA256 and _sha256(path).lower() != MSI_SHA256.lower():
        log.error("MSI 해시가 핀한 값과 다릅니다 — 설치하지 않습니다: %s", path.name)
        return False
    return _signed_by(path, signer)


def _signed_by(path: Path, signer: str) -> bool:
    """Authenticode 서명이 유효하고 서명자가 signer 인지(powershell). 아니면 실행하지 않습니다."""
    ps = (f"$s = Get-AuthenticodeSignature -LiteralPath '{path}'; "
          f"if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -like '*{signer}*') "
          f"{{ exit 0 }} else {{ Write-Output $s.Status; Write-Output $s.SignerCertificate.Subject; exit 1 }}")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60, creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.error("MSI 서명을 확인하지 못했습니다: %s", exc)
        return False
    if r.returncode != 0:
        log.error("MSI 서명이 유효하지 않거나 서명자가 %s 가 아닙니다 — 설치하지 않습니다: %s",
                  signer, (r.stdout or "").strip())
    return r.returncode == 0


def wizard_script() -> Path:
    return Path(__file__).resolve().parents[2] / "scripts" / "vault_wizard_install.ps1"


WIZARD_HARD_CAP_S = 2700              # 드라이버의 절대 상한(45분) — 파이썬은 이보다 오래 기다림


def _run_wizard(msi: Path, timeout: int) -> None:
    """실제 MSI 설치 마법사 창을 띄우고 버튼을 눌러 설치(사용자 결정 2026-12-13, /qn 무음 설치 안 씀).
    scripts/vault_wizard_install.ps1 이 관리자 아니면 스스로 UAC 승격합니다. 성공은 find_tools() 로 판정.

    멈추면(사용자 결정 2026-12-15) 드라이버가 설치 창마다 스크린샷·글자를 남기고 창을 닫은 뒤 종료 코드 5 —
    여기서 올리고 이슈로(report_stuck_install). SYNCNOTE_WIZARD_HIDDEN_DESKTOP=1 이면 보이지 않는 데스크톱에서."""
    import tempfile

    stuck_dir = Path(tempfile.mkdtemp(prefix="vc-stuck-"))
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(wizard_script()),
           "-Msi", str(msi), "-TimeoutSec", str(max(60, int(timeout))),
           "-HardCapSec", str(WIZARD_HARD_CAP_S), "-StuckDir", str(stuck_dir)]
    demo = os.environ.get("SYNCNOTE_WIZARD_STEP_DELAY_MS", "")
    if demo.isdigit() and int(demo) > 0:           # 보여 주기: 단계마다 기다림(사람이 보게)
        cmd += ["-StepDelayMs", demo]
    if os.environ.get("SYNCNOTE_WIZARD_FORCE_UID") == "1":   # 시험: 이름 찾기 없이 컨트롤 id 로만
        cmd += ["-ForceUidFallback"]
    if os.environ.get("SYNCNOTE_WIZARD_CHAOS_X") == "1":     # 시험: 페이지마다 X 를 한 번 → 팝업 → 되돌아옴
        cmd += ["-ChaosX"]
    if os.environ.get("SYNCNOTE_WIZARD_HIDDEN_DESKTOP") == "1":   # 보이지 않는 데스크톱에서(실측 2026-12-15)
        cmd += ["-HiddenDesktop"]
    try:
        # 드라이버는 스스로 끝남(멈춤 타이머·45분 상한) — 그보다 오래 기다려야 종료 코드 5 를 받음
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=WIZARD_HARD_CAP_S + 300, creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.error("VeraCrypt 설치 마법사 자동화가 끝나지 않았습니다: %s", exc)
        return
    if r.returncode == 5:      # 멈춤: 스크린샷·글자를 남기고 창을 닫았음 → 올리고 이슈로
        report_stuck_install(stuck_dir)
        return
    shutil.rmtree(stuck_dir, ignore_errors=True)
    if r.returncode == 4:      # 설치는 됐는데 마지막 화면이 안 닫혀 강제로 닫음(WM_CLOSE·프로세스 종료)
        log.warning("VeraCrypt 는 설치됐지만 마지막 설치 화면을 강제로 닫았습니다: %s",
                    (r.stdout or "").strip()[-400:])
    elif r.returncode != 0:
        log.error("VeraCrypt 설치 마법사 자동화 실패(code %s): %s", r.returncode,
                  (r.stdout or r.stderr or "").strip()[-800:])


DIAG_TAG = "diagnostics"              # 멈춘 설치 창 스크린샷을 올리는 릴리스


def report_stuck_install(stuck_dir: Path, *, uploader=None, cfg=None) -> str:
    """멈춘 설치의 스크린샷(설치 창만)을 GitHub 릴리스(diagnostics)에 올리고 이슈(incident)로 알림.
    올리기에 실패해도 이슈는 남김(로컬 경로와 창 글자로). 반환: 이슈 메시지(시험용)."""
    stuck_dir = Path(stuck_dir)
    try:
        text = (stuck_dir / "windows.txt").read_text(encoding="utf-8")
    except OSError:
        text = "(창 글자를 못 읽음)"
    pngs = sorted(stuck_dir.glob("window*.png"))
    links: list[str] = []
    up_err = ""
    try:
        if uploader is None or cfg is None:
            from .config import load
            from .release import ReleaseUploader

            cfg = cfg or load(lenient=True)
            spec = str(cfg.get("incidents.repo", "") or "").strip()
            owner, repo = (spec.split("/", 1) if "/" in spec
                           else (str(cfg.get("github.owner", "")), str(cfg.get("github.repo", ""))))
            uploader = uploader or ReleaseUploader(owner=owner, repo=repo)
        machine = str(getattr(cfg, "machine_label", "") or "pc")
        stamp = time.strftime("%Y%m%d_%H%M%S")
        for i, png in enumerate(pngs, 1):
            res = uploader.upload(png, DIAG_TAG, prefix=f"{machine}_vcstuck_{stamp}_")
            url = str((res.get("assets") or [{}])[0].get("browser_download_url") or "")
            if url:
                links.append(f"![설치 창 {i}]({url})")
    except Exception as exc:  # noqa: BLE001 — 올리기 실패해도 이슈는 냄
        up_err = str(exc)[:200]
    nl = "\n"
    shots = (nl.join(links) if links else
             f"(스크린샷 올리기 실패: {up_err or '알 수 없음'} — PC 에 남김: {stuck_dir})")
    msg = ("VeraCrypt 설치 창이 멈춰 스크린샷을 남기고 창을 닫았습니다(설치는 롤백, 다음 실행에서 다시)." + nl
           + shots + nl + "창 글자:" + nl + text[:1200])
    log.error(msg, extra={"incident": "SYS.DISK.VAULT_INSTALL_STUCK"})
    if links:
        shutil.rmtree(stuck_dir, ignore_errors=True)
    return msg


def local_msi() -> Path | None:
    """PC 에 미리 둔 MSI(오프라인·망 차단 PC 용). env SYNCNOTE_VERACRYPT_MSI_PATH 먼저,
    없으면 저장소 옆 tools/veracrypt/*.msi. tools/ 는 .gitignore 라 저장소에 올라가지 않습니다."""
    env = os.environ.get("SYNCNOTE_VERACRYPT_MSI_PATH")
    cands = [Path(env)] if env else []
    root = Path(__file__).resolve().parents[2]
    cands += sorted((root / "tools" / "veracrypt").glob("*.msi"))
    for c in cands:
        if c.is_file():
            return c
    return None


def part_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "vendor" / "veracrypt"


def reassemble_parts(dest_dir: Path) -> Path | None:
    """저장소에 넣어 둔 조각(vendor/veracrypt/<이름>.001..)을 하나의 MSI 로 합칩니다.

    클론만 하면 외부 다운로드 없이 설치할 수 있게 조각을 저장소에 둡니다(README 참고). 조각은
    그대로 두고 dest_dir 에 복원본을 만듭니다. 조각이 없으면 None(그때는 다운로드로).
    """
    parts = sorted(p for p in part_dir().glob("*.msi.[0-9][0-9][0-9]") if p.is_file())
    if not parts:
        return None
    name = parts[0].name.rsplit(".", 1)[0]          # <...>.msi.001 -> <...>.msi
    dest = Path(dest_dir) / name
    with dest.open("wb") as out:
        for p in parts:
            out.write(p.read_bytes())
    return dest


def install_veracrypt(*, timeout: int = 180, url: str | None = None, download=_download,
                      verify=_verify_msi, run=_run_wizard, legacy: bool | None = None,
                      verify_legacy=_verify_legacy_msi) -> bool:
    """VeraCrypt 를 설치합니다(doctor·setup 전용 — 녹화 경로에서는 부르지 않습니다).

    순서(사용자 결정 2026-12-12):
      0) 이미 설치돼 있으면 아무것도 하지 않음(find_tools 최상단).
      1) 이 프로세스에서 한 번만 시도(캐싱 가드).
      2) PC 에 미리 둔 MSI(tools/veracrypt/ 또는 SYNCNOTE_VERACRYPT_MSI_PATH)가 있으면 그것으로,
         없으면 공식 MSI 를 내려받아 — 둘 다 **SHA-256 핀 + Authenticode 서명(IDRIX) 확인** 후
         실제 설치 마법사 창을 띄워 UI Automation 으로 Next·동의·Install·Finish 를 누릅니다(/qn 무음
         설치 안 씀 — 2026-12-13). 관리자가 아니면 UAC(RunAs)로 승격. UAC 를 띄울 수 없는 세션이면
         실패하고 넘어갑니다.
    """
    global _install_tried
    if find_tools() is not None:          # 0) 최상단: 이미 있으면 설치 로직을 타지 않음
        return True
    if not _is_windows():
        return False
    if _install_tried:                    # 1) 프로세스당 1회
        return False
    _install_tried = True
    if legacy is None:
        legacy = legacy_windows()

    local = local_msi()
    if local is not None:
        log.warning("VeraCrypt 가 없어 미리 둔 MSI 로 설치합니다(서명 확인 후 설치 마법사 자동 진행): %s", local)
        if verify(local, MSI_SIGNER):
            run(local, timeout)
        return find_tools() is not None

    import tempfile

    work = Path(tempfile.mkdtemp(prefix="vc-"))
    try:
        # 저장소 조각은 최신판(1.26.18+ 계열) — 1809 전 Windows 에서는 쓰지 않고 구판을 받음
        parts_msi = None if legacy else reassemble_parts(work)
        if parts_msi is not None:
            log.warning("VeraCrypt 가 없어 저장소 조각을 합쳐 설치합니다(서명 확인 후 설치 마법사 자동 진행): %s", parts_msi.name)
            if verify(parts_msi, MSI_SIGNER):
                run(parts_msi, timeout)
            return find_tools() is not None
        msi_url = url or os.environ.get("SYNCNOTE_VERACRYPT_MSI_URL") or (LEGACY_MSI_URL if legacy else MSI_URL)
        if legacy:
            log.warning("Windows 10 1809 전 빌드라 VeraCrypt %s(이 빌드를 지원하는 마지막 판)를 받습니다",
                        LEGACY_MSI_VERSION)
        tmp = work / Path(msi_url).name.split("?")[0]
        log.warning("VeraCrypt 가 없어 공식 MSI 로 설치합니다(서명 확인 후 설치 마법사 자동 진행): %s", msi_url)
        if not download(msi_url, tmp, timeout):
            return False
        check = verify_legacy if (legacy and msi_url == LEGACY_MSI_URL) else verify
        if not check(tmp, MSI_SIGNER):
            return False
        run(tmp, timeout)
    finally:
        try:
            shutil.rmtree(work, ignore_errors=True)
        except OSError:
            pass
    return find_tools() is not None


def reset_install_attempt() -> None:
    """설치를 다시 시도할 수 있게(관리자가 설치한 뒤 등). 주로 테스트·긴 실행용."""
    global _install_tried
    _install_tried = False


def _size_bytes(s: str) -> int:
    units = {"K": 1 << 10, "M": 1 << 20, "G": 1 << 30, "T": 1 << 40}
    s = s.strip().upper()
    return int(float(s[:-1]) * units[s[-1]]) if s[-1:] in units else int(s)


def create_cmd(t: Tools, container: Path, password: str, *, dynamic: bool, filesystem: str) -> list[str]:
    cmd = [str(t.formatter), "/create", str(container), "/password", password,
           "/size", DEFAULT_SIZE if dynamic else FIXED_SIZE,
           "/encryption", "AES", "/hash", "sha512", "/filesystem", filesystem,
           "/quick", "/force", "/silent"]
    if dynamic:
        cmd.insert(cmd.index("/quick"), "/dynamic")
    return cmd


def mount_cmd(t: Tools, container: Path, password: str, letter: str, *,
              backup_header: bool = False) -> list[str]:
    """backup_header: 볼륨 끝에 내장된 백업 헤더로(/m bk). 실측: 주 헤더가 깨지면 보통 마운트는
    코드 1 인데 백업 헤더로는 내용 그대로 열림 — 쓰는 중 예기치 않은 종료 대비."""
    cmd = [str(t.veracrypt), "/volume", str(container), "/letter", letter, "/password", password,
           "/hash", "sha512", "/quit", "/silent", "/nowaitdlg"]
    if backup_header:
        cmd[cmd.index("/quit"):cmd.index("/quit")] = ["/m", "bk"]
    return cmd


def dismount_cmd(t: Tools, letter: str) -> list[str]:
    return [str(t.veracrypt), "/dismount", letter, "/quit", "/silent", "/force"]


def free_letter() -> str:
    """비어 있는 드라이브 글자(Z 부터 거꾸로). 없으면 VaultUnavailable."""
    used = 0
    if os.name == "nt":
        used = ctypes.windll.kernel32.GetLogicalDrives()
    for i in range(25, 3, -1):                    # Z..E
        if not used & (1 << i):
            return chr(65 + i)
    raise VaultUnavailable("빈 드라이브 글자가 없습니다")


def _visible_windows(pid: int) -> list[str]:
    """pid 가 가진 보이는 최상위 창들의 '제목 | 안쪽 글자'. Windows 가 아니면 []."""
    if not _is_windows():
        return []
    user32 = ctypes.windll.user32
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    found: list[str] = []

    def text_of(h) -> str:
        n = user32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(h, buf, n + 1)
        return buf.value

    def on_top(h, _l):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(h, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(h):
            parts: list[str] = []

            def on_child(c, _l2):
                t = text_of(c).strip()
                if t:
                    parts.append(t)
                return True

            user32.EnumChildWindows(h, proc(on_child), None)
            found.append(" | ".join([text_of(h)] + parts))
        return True

    user32.EnumWindows(proc(on_top), None)
    return found


def _run(cmd: list[str], *, timeout: int = 300) -> subprocess.CompletedProcess:
    """VeraCrypt 를 /silent 로 실행. 창이 하나라도 뜨면 = 오류 대화상자 → 곧바로 끝내고 실패.

    /silent 여도 VeraCrypt Format 은 오류를 모달 대화상자로 띄우고 OK 를 누를 때까지 기다립니다
    (실측: 'container file size ... greater than the available disk free space'). 녹화 PC 에는
    누를 사람이 없어 timeout(최대 900초)까지 멈춰 있었습니다. 정상 실행에서는 창이 뜨지 않습니다
    (실측: 만들기·마운트 중 VeraCrypt 창 없음). 암호가 명령줄에 들어가므로 명령은 로그에 남기지 않습니다.
    """
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    deadline = time.time() + timeout
    while True:
        try:
            out, err = p.communicate(timeout=0.5)
            return subprocess.CompletedProcess(cmd, p.returncode, out, err)
        except subprocess.TimeoutExpired:
            pass
        dialog = _visible_windows(p.pid)
        if dialog or time.time() >= deadline:
            p.kill()
            out, err = p.communicate()
            why = (f"VeraCrypt 가 대화상자를 띄워 멈춰 끝냈습니다: {' / '.join(dialog)}" if dialog
                   else f"VeraCrypt 가 {timeout}초 안에 끝나지 않아 끝냈습니다")
            log.error(why)
            return subprocess.CompletedProcess(cmd, -1, out, (err or "") + why)


# ---------------------------------------------------------------------------
#  컨테이너 하나 = 세그먼트 하나
# ---------------------------------------------------------------------------

@dataclass
class Vault:
    container: Path
    key_file: Path
    letter: str = ""

    @property
    def name(self) -> str:
        return self.container.stem

    @property
    def mounted_root(self) -> Path:
        return Path(f"{self.letter}:\\")

    def password(self) -> str:
        """봉인한 암호 파일에서. 없거나 깨졌으면(예기치 않은 종료) 키링 백업에서 — 그리고 파일을 되살림."""
        try:
            return unprotect(self.key_file.read_bytes()).decode("utf-8")
        except Exception as exc:  # noqa: BLE001 — 파일 없음·깨짐·DPAPI 실패: 키링으로
            e = keyring_get(self.name)
            if not e or not e.get("pw"):
                raise
            log.warning("암호 파일을 못 읽어 키링 백업으로 엽니다(%s): %s", self.name, exc)
            _restore_key_file(self.key_file, str(e["pw"]))
            return str(e["pw"])


def key_path(state_dir: Path, name: str) -> Path:
    return Path(state_dir) / KEY_DIR / f"{name}.key"


def create(overflow_base: Path, state_dir: Path, name: str, *, tools: Tools | None = None,
           run=_run) -> Vault:
    """<다른 드라이브>\\sync-note-overflow\\.v\\<name>.hc 를 만들고 암호를 봉인해 둡니다."""
    t = tools or ensure_tools()
    vdir = Path(overflow_base) / VAULT_DIR
    vdir.mkdir(parents=True, exist_ok=True)
    hide(Path(overflow_base))
    hide(vdir)
    container = vdir / f"{name}{SUFFIX}"
    fs = filesystem_of(container)
    dynamic = fs.upper() == "NTFS"
    # 자리가 모자라면 VeraCrypt 가 대화상자를 띄우고 멈춥니다(실측) — 미리 보고 바로 물러섬.
    need = _size_bytes(FIXED_SIZE) + (64 << 20) if not dynamic else (1 << 30)
    try:
        free = shutil.disk_usage(vdir).free
    except OSError:
        free = None
    if free is not None and free < need:
        raise VaultUnavailable(f"다른 드라이브 빈 공간이 모자랍니다({free >> 20}MB < {need >> 20}MB)")
    password = secrets.token_urlsafe(32)
    kp = key_path(state_dir, name)
    # 순서(정규화 C): 암호 파일(디스크까지) → 키링('만드는 중') → 포맷 → 주인 기록 → 키링('정상').
    # 포맷 도중 전원이 나가도 암호는 두 곳에 이미 있음. 만들다 만 것은 reconcile_gone 이 바로 정리.
    durable_write(kp, protect(password.encode("utf-8")))
    keyring_backup(Vault(container, kp), password, state="creating")
    r = None
    try:
        r = run(create_cmd(t, container, password, dynamic=dynamic,
                           filesystem="NTFS" if dynamic else "exFAT"), timeout=900)
    finally:
        if r is None or r.returncode != 0 or not container.exists():
            kp.unlink(missing_ok=True)                 # 실패·예외면 암호도 남기지 않음
            keyring_forget(name)
            if r is not None and r.returncode != 0:
                container.unlink(missing_ok=True)      # 끊긴 반쪽 컨테이너
    if r.returncode != 0 or not container.exists():
        raise VaultUnavailable(f"암호 컨테이너를 만들지 못했습니다(코드 {r.returncode})")
    hide(container)
    if dynamic and not owner_only(container):
        log.warning("컨테이너 접근 목록을 좁히지 못했습니다(암호화는 그대로): %s", container.name)
    write_owner(container)                          # 주인(이 PC·사용자)·지문 — 남의 것을 안 건드리게
    v = Vault(container, kp)
    keyring_backup(v, password)                     # 예기치 않은 종료 대비 — GitHub 확인 뒤 지움
    return v


# ---------------------------------------------------------------------------
#  뒷정리: 주인이 죽은 마운트, 짝 잃은 컨테이너·암호, 대화상자에 멈춘 고아 VeraCrypt
# ---------------------------------------------------------------------------
MOUNTS_FILE = "mounts.json"               # <state>/vault_keys/ 아래 — 이 PC 에서 우리가 연 마운트
REAPER_TASK = r"\Sync Note\VaultReaper"   # scripts/vault_reaper_task.ps1 이 등록(SYSTEM)
_mounts_lock = threading.Lock()


def _mounts_path(key_dir: Path) -> Path:
    return Path(key_dir) / MOUNTS_FILE


def _read_mounts(key_dir: Path) -> dict:
    try:
        return json.loads(_mounts_path(key_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _note_mount(v: Vault, letter: str | None) -> None:
    """마운트한 글자·PID 를 적어 둠(해제하면 지움). 프로세스가 마운트한 채 죽으면 다음 마운트가
    실패합니다(실측: 코드 0 인데 글자가 안 생기고 15초 뒤 실패 → 지킴이가 재부팅 때까지 못 지움).
    그래서 지킴이가 이 기록으로 주인 없는 마운트를 먼저 내립니다(release_stale)."""
    kd = Path(v.key_file).parent
    try:
        with _mounts_lock:
            m = _read_mounts(kd)
            if letter:
                m[v.name] = {"letter": letter, "pid": os.getpid(),
                             "pid_started": _proc_started(os.getpid())}
            else:
                m.pop(v.name, None)
            durable_write_text(_mounts_path(kd), json.dumps(m, ensure_ascii=False))
    except OSError as exc:
        log.debug("마운트 기록 실패(동작에는 영향 없음): %s", exc)


def _proc_started(pid: int) -> float:
    try:
        import psutil
        return float(psutil.Process(pid).create_time())
    except Exception:  # noqa: BLE001
        return 0.0


def _owner_alive(rec: dict) -> bool:
    try:
        from .recorder.lock import _alive
        return _alive(int(rec.get("pid") or 0), float(rec.get("pid_started") or 0.0))
    except Exception:  # noqa: BLE001 — 모르면 살아 있다고 봄(남의 마운트를 내리지 않게)
        return True


def _is_veracrypt_letter(letter: str) -> bool:
    if not _is_windows():
        return False
    buf = ctypes.create_unicode_buffer(1024)
    if not ctypes.windll.kernel32.QueryDosDeviceW(f"{letter}:", buf, 1024):
        return False
    return "veracrypt" in buf.value.lower()


def release_stale(state_dir: Path, *, tools: Tools | None = None, run=None) -> int:
    """주인 프로세스가 죽었는데 남은 우리 마운트를 내림. 내린 수."""
    kd = Path(state_dir) / KEY_DIR
    m = _read_mounts(kd)
    if not m:
        return 0
    t = tools or find_tools()
    n = 0
    for name, rec in list(m.items()):
        if _owner_alive(rec):
            continue
        letter = str(rec.get("letter") or "")
        if t is not None and letter and _is_veracrypt_letter(letter):
            r = (run or _run)(dismount_cmd(t, letter))
            if r.returncode != 0:
                log.warning("주인 없는 암호 컨테이너 마운트를 내리지 못했습니다(%s:): %s", letter, name)
                continue
            log.info("주인 없는 암호 컨테이너 마운트를 내렸습니다(%s:): %s", letter, name)
            n += 1
        with _mounts_lock:
            cur = _read_mounts(kd)
            cur.pop(name, None)
            try:
                durable_write_text(_mounts_path(kd), json.dumps(cur, ensure_ascii=False))
            except OSError:
                pass
    return n


# ---------------------------------------------------------------------------
#  세 가지 상태(사용자 결정 2026-12-14): 있음 / 확실히 없음 / 모름
# ---------------------------------------------------------------------------
# '모름'(예외·드라이브 준비 안 됨·키링 백엔드 오류)을 '없음'으로 다루면 멀쩡한 컨테이너를 지웁니다.
# 그래서 지우거나 덮어쓰는 결정은 ABSENT(확인된 없음)일 때만 — UNKNOWN 이면 아무것도 하지 않습니다.
FOUND, ABSENT, UNKNOWN = "found", "absent", "unknown"
OWNER_SUFFIX = ".owner"                    # <name>.hc.owner — 비밀 아님: 지문·PC·사용자


@dataclass(frozen=True)
class Probe:
    state: str
    value: object = None
    error: str = ""

    @property
    def found(self) -> bool:
        return self.state == FOUND

    @property
    def absent(self) -> bool:
        return self.state == ABSENT


def probe_keyring(name: str) -> Probe:
    """키링 항목. 꺼졌거나 모듈이 없으면 '없다고 확인할 수 없음' = UNKNOWN."""
    k = _kr()
    if k is None:
        return Probe(UNKNOWN, error="키링을 쓸 수 없음")
    try:
        raw = k.get_password(_svc(name), _KR_USER)
    except Exception as exc:  # noqa: BLE001 — 백엔드 오류: 없다고 단정하지 않음
        return Probe(UNKNOWN, error=f"키링 오류: {exc}")
    if raw is None:
        return Probe(ABSENT)
    try:
        e = json.loads(raw)
    except ValueError:
        return Probe(UNKNOWN, error="키링 항목이 깨짐")
    if not isinstance(e, dict) or not e.get("pw"):
        return Probe(UNKNOWN, error="키링 항목에 암호가 없음")
    return Probe(FOUND, e)


def probe_file(path: Path) -> Probe:
    """파일이 있나. 폴더를 읽을 수 있고 파일이 없을 때만 ABSENT."""
    path = Path(path)
    try:
        path.stat()
        return Probe(FOUND, path)
    except FileNotFoundError:
        # 가장 가까운 '있는' 상위 폴더를 실제로 읽을 수 있으면 확실히 없음. 드라이브째 없거나
        # 못 읽으면 모름(빠진 USB 를 '없음'으로 보면 안 됨).
        anc = path.parent
        try:
            while not anc.exists():
                if anc.parent == anc:
                    return Probe(UNKNOWN, error=f"드라이브 없음: {anc}")
                anc = anc.parent
            with os.scandir(anc) as it:
                next(it, None)
            return Probe(ABSENT)
        except OSError as exc:
            return Probe(UNKNOWN, error=f"폴더를 읽을 수 없음: {exc}")
    except OSError as exc:
        return Probe(UNKNOWN, error=str(exc))


def probe_listing(base: Path) -> Probe:
    """<base>/.v 의 컨테이너 목록. 드라이브가 없거나 못 읽으면 UNKNOWN, 폴더만 없으면 ABSENT(빈 목록)."""
    vdir = Path(base) / VAULT_DIR
    root = Path(Path(base).anchor or base)
    try:
        if not root.exists():
            return Probe(UNKNOWN, error=f"드라이브 없음: {root}")
        with os.scandir(vdir) as it:
            return Probe(FOUND, sorted(Path(e.path) for e in it
                                       if e.name.lower().endswith(SUFFIX) and e.is_file()))
    except FileNotFoundError:
        return Probe(ABSENT, [])
    except OSError as exc:
        return Probe(UNKNOWN, error=f"목록을 읽을 수 없음({vdir}): {exc}")


@functools.lru_cache(maxsize=1)
def _machine_id() -> str:
    if not _is_windows():
        return os.uname().nodename if hasattr(os, "uname") else ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            return str(winreg.QueryValueEx(k, "MachineGuid")[0])
    except OSError:
        return ""


@functools.lru_cache(maxsize=1)
def _user_sid() -> str:
    if not _is_windows():
        return f"uid:{os.getuid()}" if hasattr(os, "getuid") else ""
    try:
        # 이름 칸은 cp949 일 수 있으나 쓰는 것은 마지막 칸(SID, ASCII)뿐
        r = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=15, creationflags=_NO_WINDOW)
        return r.stdout.strip().split(",")[-1].strip().strip('"')
    except (OSError, subprocess.SubprocessError):
        return ""


def fingerprint(container: Path) -> str:
    """VeraCrypt 헤더 앞 64바이트(암호화 안 된 무작위 salt)의 SHA-256. 컨테이너마다 다르고
    마운트·쓰기·복사·이름 바꾸기에도 그대로(실측) — 이름·경로가 아닌 정체."""
    import hashlib

    with Path(container).open("rb") as f:
        return hashlib.sha256(f.read(64)).hexdigest()


def owner_path(container: Path) -> Path:
    return Path(str(container) + OWNER_SUFFIX)


def write_owner(container: Path) -> None:
    """이 컨테이너의 주인(이 PC·이 사용자)과 지문. 다른 PC·사용자의 것을 건드리지 않으려고."""
    try:
        o = {"v": 1, "fp": fingerprint(container), "machine": _machine_id(), "user": _user_sid(),
             "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
        write_hidden_text(owner_path(container), json.dumps(o))
    except OSError as exc:
        log.warning("컨테이너 주인 기록을 남기지 못했습니다(%s): %s", Path(container).name, exc)


def probe_owner(container: Path) -> Probe:
    p = probe_file(owner_path(container))
    if not p.found:
        return p
    try:
        o = json.loads(owner_path(container).read_text(encoding="utf-8"))
        return Probe(FOUND, o) if isinstance(o, dict) else Probe(UNKNOWN, error="주인 기록이 깨짐")
    except (OSError, ValueError) as exc:
        return Probe(UNKNOWN, error=f"주인 기록을 못 읽음: {exc}")


def is_mine(owner: dict) -> bool:
    m, u = _machine_id(), _user_sid()
    return bool(m and u) and owner.get("machine") == m and owner.get("user") == u


QUARANTINE_DIR = ".quarantine"


def quarantine(container: Path, why: str) -> Path | None:
    """지우지 않고 .v/.quarantine/ 로 옮기고 이슈. 사람이 보고 판단하게(사용자 결정: 지우는 건
    GitHub 확인 게이트만)."""
    c = Path(container)
    qdir = c.parent / QUARANTINE_DIR
    try:
        qdir.mkdir(exist_ok=True)
        hide(qdir)
        dest = qdir / f"{c.stem}.{time.strftime('%Y%m%d%H%M%S')}{SUFFIX}"
        c.replace(dest)
        op = owner_path(c)
        if op.exists():
            op.replace(owner_path(dest))
    except OSError as exc:
        log.warning("격리하지 못했습니다(그대로 둠, %s): %s", c.name, exc)
        return None
    log.error("암호 컨테이너를 격리했습니다(지우지 않음) — %s: %s", why, dest,
              extra={"incident": "SYS.DISK.VAULT_QUARANTINED"})
    return dest


def prune_orphans(overflow_bases: list[Path], state_dir: Path, *, min_age_s: float = 3600) -> int:
    """짝 잃은 컨테이너 정리 — **지우지 않습니다.** 되살리거나(키링) 격리만. 처리한 수.

    컨테이너마다 세 가지 상태로(Probe) 판단합니다. 하나라도 UNKNOWN 이면 아무것도 안 함:
      암호 파일 있음                         → 그대로
      암호 파일 확실히 없음 + 키링 있음       → 암호 파일 되살림
      둘 다 확실히 없음 + 주인이 나(이 PC·사용자) → 격리(.v/.quarantine) + 이슈
      주인이 다른 PC·사용자이거나 주인 기록 없음 → 건드리지 않음(공유 USB 의 남의 녹화)
    컨테이너가 없는 암호 파일은 지우지 않습니다(빠진 드라이브·기록 안 된 드라이브에 있을 수 있음).
    만드는 중을 건드리지 않게 min_age_s 보다 오래된 것만."""
    now = time.time()
    kd = Path(state_dir) / KEY_DIR
    mounted = set(_read_mounts(kd))
    done = 0
    for base in overflow_bases:
        lst = probe_listing(base)
        if not lst.found:
            if lst.state == UNKNOWN:
                log.debug("넘김 폴더 확인 보류(%s): %s", base, lst.error)
            continue
        for c in lst.value:
            try:
                if now - c.stat().st_mtime <= min_age_s or c.stem in mounted:
                    continue
            except OSError:
                continue
            kf = probe_file(key_path(state_dir, c.stem))
            if kf.state != ABSENT:
                continue                          # 있음 또는 모름 — 손대지 않음
            kr = probe_keyring(c.stem)
            if kr.found:
                _restore_key_file(key_path(state_dir, c.stem), str(kr.value["pw"]))
                log.warning("암호 파일이 없는 컨테이너를 키링 백업으로 되살렸습니다: %s", c.name)
                done += 1
                continue
            if kr.state != ABSENT:
                log.info("키링을 확인할 수 없어 보류합니다(%s): %s", c.name, kr.error)
                continue
            ow = probe_owner(c)
            if not ow.found or not is_mine(ow.value):
                log.debug("내 것이 아니거나 주인 기록이 없어 건드리지 않습니다: %s (%s)", c.name, ow.state)
                continue
            ext = next((pw for src, pw in iter_password_sources(c.stem, c, key_path(state_dir, c.stem))
                        if src == "external"), None)
            if ext:                                  # 이 PC 밖(A1)에서 찾음 — 격리 대신 되살림(맞는지는 열 때)
                _restore_key_file(key_path(state_dir, c.stem), ext)
                keyring_backup(Vault(c, key_path(state_dir, c.stem)), ext)
                log.warning("이 PC 의 암호 출처를 모두 잃어 GitHub 의 녹화 정보로 되살렸습니다: %s", c.name)
                done += 1
                continue
            if quarantine(c, "암호 파일·키링 백업·외부 출처가 모두 없어 열 수 없음") is not None:
                done += 1
    return done


# ---------------------------------------------------------------------------
#  4단계 정규화: 실패를 세고(일시·모름), 영구 실패는 격리, 사라진 것은 유예 뒤 키링 정리
# ---------------------------------------------------------------------------
RECONCILE_FILE = "vault_reconcile.json"     # <state>/ 아래
STUCK_AFTER = 12                            # 연속 실패 수(지킴이 5분 주기 ≈ 1시간) → 이슈
GONE_GRACE_S = 30 * 24 * 3600               # 사라진 컨테이너의 키링 백업을 지우기까지


def _rstate(state_dir: Path) -> dict:
    try:
        d = json.loads((Path(state_dir) / RECONCILE_FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _rsave(state_dir: Path, d: dict) -> None:
    try:
        durable_write_text(Path(state_dir) / RECONCILE_FILE, json.dumps(d, ensure_ascii=False, indent=1))
    except OSError as exc:
        log.debug("정리 상태를 적지 못함: %s", exc)


def note_failure(state_dir: Path, name: str, err: str) -> int:
    """일시·모름 실패를 셈. STUCK_AFTER 번 연속이면 이슈 한 번(지우지는 않음). 지금까지 횟수."""
    d = _rstate(state_dir)
    f = d.setdefault("fail", {}).setdefault(name, {"n": 0, "first": time.time(), "reported": False})
    f["n"] = int(f.get("n", 0)) + 1
    f["last_err"] = str(err)[:300]
    if f["n"] >= STUCK_AFTER and not f.get("reported"):
        f["reported"] = True
        log.error("암호 컨테이너를 %d번 연속 열지 못했습니다(지우지 않음, 사람 확인 필요): %s — %s",
                  f["n"], name, err, extra={"incident": "SYS.DISK.VAULT_STUCK"})
    _rsave(state_dir, d)
    return int(f["n"])


def note_success(state_dir: Path, name: str) -> None:
    d = _rstate(state_dir)
    if name in d.get("fail", {}):
        d["fail"].pop(name, None)
        _rsave(state_dir, d)


def note_once(state_dir: Path, key: str, msg: str, *args, incident: str) -> None:
    """같은 것에 대해 이슈를 한 번만(경고 수준)."""
    d = _rstate(state_dir)
    seen = d.setdefault("reported", [])
    if key in seen:
        return
    seen.append(key)
    _rsave(state_dir, d)
    log.warning(msg, *args, extra={"incident": incident})


def _locate_anywhere(e: dict, bases: list[Path]) -> Probe:
    """키링 항목의 컨테이너가 있나(격리 폴더 포함, 지문으로). 기록된 드라이브가 꽂혀 있고 읽히는데
    어디에도 없을 때만 ABSENT — 드라이브가 없거나 못 읽으면 UNKNOWN."""
    try:
        c = keyring_locate(e)
    except OSError as exc:
        return Probe(UNKNOWN, error=str(exc))
    if c is not None:
        return Probe(FOUND, c)
    want = str(e.get("fp") or "")
    for b in bases:                                # 격리된 것도 '있음'
        q = Path(b) / VAULT_DIR / QUARANTINE_DIR
        try:
            for x in (q.glob(f"*{SUFFIX}") if q.is_dir() else []):
                if want and fingerprint(x) == want:
                    return Probe(FOUND, x)
        except OSError as exc:
            return Probe(UNKNOWN, error=str(exc))
    recorded = Path(str(e.get("container") or ""))
    drive = (e.get("drive") or {})
    serial = int(drive.get("serial") or 0)
    roots = [Path(str(drive.get("root") or recorded.anchor or ""))]
    if _is_windows() and serial:
        try:
            from .storage import list_drives
            roots = [r for r, _k in list_drives() if _volume_info(r).get("serial") == serial] or []
        except Exception as exc:  # noqa: BLE001
            return Probe(UNKNOWN, error=str(exc))
    for r in roots:
        rel = str(e.get("rel") or "")
        vdir = (Path(r) / rel).parent if rel else recorded.parent
        lst = probe_listing(vdir.parent)
        if lst.found or lst.absent:
            return Probe(ABSENT)                   # 그 드라이브를 읽었는데 없음
    return Probe(UNKNOWN, error="기록된 드라이브가 꽂혀 있지 않음")


def reconcile_gone(state_dir: Path, bases: list[Path], *, now: float | None = None) -> int:
    """키링에는 있는데 컨테이너가 확실히 사라진 것: 바로 이슈 한 번, GONE_GRACE_S 뒤 키링·암호 파일 정리.
    다시 나타나면 기록을 지움. 정리한 수."""
    now = time.time() if now is None else now
    d = _rstate(state_dir)
    gone = d.setdefault("gone", {})
    n = 0
    for name in keyring_names():
        kr = probe_keyring(name)
        if not kr.found:
            continue
        where = _locate_anywhere(kr.value, bases)
        if where.found or where.state == UNKNOWN:
            if where.found and name in gone:
                gone.pop(name, None)
            continue
        if kr.value.get("state") == "creating":     # 포맷 도중 끊김 — 담긴 것이 없으니 유예 없이 정리
            keyring_forget(name)
            key_path(state_dir, name).unlink(missing_ok=True)
            gone.pop(name, None)
            log.info("만들다 끊긴 컨테이너의 키링 백업·암호 파일을 정리했습니다: %s", name)
            n += 1
            continue
        g = gone.setdefault(name, {"since": now})
        if not g.get("reported"):
            g["reported"] = True
            log.warning("키링에는 있는데 컨테이너가 사라졌습니다(드라이브는 꽂혀 있음): %s — %d일 뒤 백업 정리",
                        name, GONE_GRACE_S // 86400, extra={"incident": "SYS.DISK.VAULT_GONE"})
        if now - float(g["since"]) >= GONE_GRACE_S:
            keyring_forget(name)
            key_path(state_dir, name).unlink(missing_ok=True)
            gone.pop(name, None)
            log.info("사라진 컨테이너의 키링 백업·암호 파일을 정리했습니다(유예 끝): %s", name)
            n += 1
    _rsave(state_dir, d)
    return n


def reap_orphans(*, run=subprocess.run) -> bool:
    """대화상자에 멈춘 고아 VeraCrypt 가 있을 수 있으면 SYSTEM 작업(VaultReaper)을 깨움.
    VeraCrypt 메모리 보호 때문에 같은 사용자도 못 죽입니다(실측 'Access is denied').
    작업은 /silent 로 우리가 띄웠고 부모가 죽었거나 20분 넘은 것만 죽입니다."""
    if not _is_windows():
        return False
    try:
        r = run(["tasklist", "/FI", "IMAGENAME eq VeraCrypt*", "/NH"], capture_output=True, text=True,
                errors="replace", timeout=30, creationflags=_NO_WINDOW)
        if "veracrypt" not in (r.stdout or "").lower():
            return False
        r = run(["schtasks", "/run", "/tn", REAPER_TASK], capture_output=True, text=True,
                errors="replace", timeout=30, creationflags=_NO_WINDOW)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("VaultReaper 를 깨우지 못했습니다: %s", exc)
        return False


# ---------------------------------------------------------------------------
#  키링 백업 — 예기치 않은 종료에도 열 수 있게(사용자 결정 2026-12-14)
# ---------------------------------------------------------------------------
# Windows 자격 증명 관리자(keyring). 서비스 이름을 따로 둬 secrets.py(sync-note) 와 섞이지 않게.
# 항목마다: 암호, 컨테이너 경로, 드라이브(루트·볼륨 이름·일련번호 — USB 글자가 바뀌어도 찾게),
# 마운트 글자. 키링은 항목을 나열할 수 없어 '_index' 항목에 이름 목록을 둡니다.
# 항목마다 서비스 이름을 따로(sync-note-vault/<이름>): Windows keyring 은 한 서비스에 사용자가 여럿이면
# 대상 이름을 '서비스' 와 '사용자@서비스' 로 번갈아 써서, 지우고 쓰는 순서에 따라 옛 값이 남았음(실측).
# 지우는 때: GitHub 릴리스·태그에 올라간 것을 확인하고 컨테이너를 지운 뒤(destroy forget_key).
KEYRING_SERVICE = "sync-note-vault"
_KR_INDEX = "_index"
_KR_USER = "vault"


def _svc(name: str) -> str:
    return f"{KEYRING_SERVICE}/{name}"
_kr_lock = threading.Lock()


def _kr():
    """keyring 모듈. 끄였거나(SYNCNOTE_VAULT_KEYRING=0 — 테스트) 없으면 None."""
    if os.environ.get("SYNCNOTE_VAULT_KEYRING", "1") == "0":
        return None
    try:
        import keyring  # type: ignore
        return keyring
    except Exception:  # noqa: BLE001
        return None


def _volume_info(path: Path) -> dict:
    """드라이브 루트·볼륨 이름·일련번호(USB 글자가 바뀌어도 같은 드라이브를 찾으려고)."""
    root = Path(Path(path).anchor or path)
    info = {"root": str(root), "label": "", "serial": 0}
    if not _is_windows():
        return info
    name = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    serial = ctypes.c_ulong()
    if ctypes.windll.kernel32.GetVolumeInformationW(str(root), name, 261, ctypes.byref(serial),
                                                    None, None, fs, 261):
        info["label"], info["serial"] = name.value, int(serial.value)
    return info


def _kr_read(user: str):
    k = _kr()
    if k is None:
        return None
    try:
        raw = k.get_password(_svc(user), _KR_USER)
        return json.loads(raw) if raw else None
    except Exception as exc:  # noqa: BLE001 — 키링 문제는 동작을 막지 않음(파일이 1차)
        log.debug("키링 읽기 실패(%s): %s", user, exc)
        return None


def _kr_write(user: str, value) -> bool:
    k = _kr()
    if k is None:
        return False
    try:
        k.set_password(_svc(user), _KR_USER, json.dumps(value, ensure_ascii=False, separators=(",", ":")))
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("키링에 백업하지 못했습니다(%s): %s", user, exc)
        return False


def _cred_targets(prefix: str) -> list[str] | None:
    """Windows 자격 증명 관리자에서 대상 이름이 prefix 로 시작하는 것들. 못 읽으면 None."""
    if not _is_windows():
        return None
    from ctypes import wintypes

    class _CRED(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                    ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                    ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                    ("CredentialBlob", ctypes.c_void_p), ("Persist", wintypes.DWORD),
                    ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    adv = ctypes.windll.advapi32
    count = wintypes.DWORD()
    arr = ctypes.POINTER(ctypes.POINTER(_CRED))()
    if not adv.CredEnumerateW(prefix + "*", 0, ctypes.byref(count), ctypes.byref(arr)):
        return [] if ctypes.GetLastError() == 1168 else None      # ERROR_NOT_FOUND = 없음(확인됨)
    try:
        return [arr[i].contents.TargetName or "" for i in range(count.value)]
    finally:
        adv.CredFree(arr)


def _kr_enumerable() -> bool:
    """진짜 Windows 자격 증명 관리자(WinVaultKeyring)면 목록 항목 없이 바로 나열할 수 있음."""
    k = _kr()
    try:
        return k is not None and type(k.get_keyring()).__name__ == "WinVaultKeyring"
    except Exception:  # noqa: BLE001
        return False


def keyring_names() -> list[str]:
    """키링에 백업된 컨테이너 이름들(3단계 정규화).

    Windows 에서는 자격 증명을 'sync-note-vault/' 로 바로 나열합니다 — 따로 두던 '_index' 목록은
    쓰기 실패·크기 한도(2560바이트)로 실제 항목과 어긋날 수 있었습니다. 나열할 수 없는 키링(다른
    OS·테스트)만 목록 항목을 씁니다."""
    if _kr_enumerable():
        t = _cred_targets(KEYRING_SERVICE + "/")
        if t is not None:
            pre = KEYRING_SERVICE + "/"
            return sorted({x[len(pre):] for x in t if x.startswith(pre)} - {_KR_INDEX, ""})
    return [str(n) for n in (_kr_read(_KR_INDEX) or []) if n]


def _drop_legacy_index(k) -> None:
    """나열할 수 있게 됐으면 옛 '_index' 항목은 필요 없음 — 지워 둠(두 곳 모두 지워짐)."""
    try:
        if k.get_password(_svc(_KR_INDEX), _KR_USER) is not None:
            k.delete_password(_svc(_KR_INDEX), _KR_USER)
    except Exception:  # noqa: BLE001
        pass


def keyring_get(name: str) -> dict | None:
    e = _kr_read(name)
    return e if isinstance(e, dict) else None


def keyring_backup(v: Vault, password: str, letter: str = "", *, state: str = "ok") -> bool:
    """마운트 가능한 키(암호)와 드라이브 정보를 키링에. 실패해도 동작은 계속(파일이 1차)."""
    if _kr() is None:
        return False
    c = Path(v.container)
    vol = _volume_info(c)
    try:
        rel = str(c.relative_to(Path(vol["root"])))
    except ValueError:
        rel = str(c)
    try:
        fp = fingerprint(c) if state != "creating" else ""
    except OSError:
        fp = ""
    entry = {"v": 1, "pw": password, "fp": fp, "state": state, "container": str(c), "rel": rel, "drive": vol,
             "letter": letter, "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
    with _kr_lock:
        if not _kr_write(v.name, entry):
            return False
        if _kr_enumerable():
            _drop_legacy_index(_kr())
        else:
            names = keyring_names()
            if v.name not in names:
                _kr_write(_KR_INDEX, names + [v.name])
    return True


def keyring_set_letter(name: str, letter: str) -> None:
    with _kr_lock:
        e = keyring_get(name)
        if e is not None and e.get("letter") != letter:
            e["letter"] = letter
            _kr_write(name, e)


def keyring_forget(name: str) -> None:
    """GitHub 확인 뒤(또는 빈 준비분) — 키링 백업과 목록에서 지움."""
    k = _kr()
    if k is None:
        return
    with _kr_lock:
        try:
            k.delete_password(_svc(name), _KR_USER)
        except Exception:  # noqa: BLE001 — 이미 없음
            pass
        if _kr_enumerable():
            _drop_legacy_index(k)
            return
        names = [n for n in keyring_names() if n != name]
        if names:
            _kr_write(_KR_INDEX, names)
        else:
            # 비면 목록 항목 자체를 지움. Windows keyring 은 갱신할 때마다 옛 값을 '사용자@서비스'
            # 로 옮겨 두는데(실측), 지우기만이 두 곳을 다 지웁니다 — 흔적이 남지 않게.
            try:
                k.delete_password(_svc(_KR_INDEX), _KR_USER)
            except Exception:  # noqa: BLE001
                pass


def keyring_locate(e: dict) -> Path | None:
    """키링 항목의 컨테이너가 지금 어디 있나: 적힌 경로 → 같은 일련번호 드라이브 → 다른 드라이브.
    적힌 경로가 아닌 후보는 지문이 키링과 같을 때만(같은 상대 경로의 남의 컨테이너를 잡지 않게).
    지문이 없는 옛 항목은 적힌 경로·같은 일련번호 드라이브까지만."""
    want = str(e.get("fp") or "")

    def same(cand: Path) -> bool:
        try:
            return bool(want) and fingerprint(cand) == want
        except OSError:
            return False

    c = Path(str(e.get("container") or ""))
    try:
        if str(c) and c.exists() and (not want or same(c)):
            return c
    except OSError:
        pass
    rel = str(e.get("rel") or "")
    if not rel or not _is_windows():
        return None
    serial = int((e.get("drive") or {}).get("serial") or 0)
    roots = [Path(f"{d}:\\") for d in "DEFGHIJKLMNOPQRSTUVWXYZC" if Path(f"{d}:\\").exists()]
    for r in roots:
        cand = r / rel
        try:
            if not cand.exists():
                continue
        except OSError:
            continue
        if same(cand) or (not want and serial and _volume_info(r).get("serial") == serial):
            return cand
    return None


def keyring_bases() -> list[Path]:
    """키링에 적힌 컨테이너들이 지금 있는 넘김 폴더(<드라이브>/sync-note-overflow)."""
    out: list[Path] = []
    for n in keyring_names():
        e = keyring_get(n)
        c = keyring_locate(e) if e else None
        if c is not None:
            b = c.parent.parent                      # .../sync-note-overflow/.v/<name>.hc
            if b not in out:
                out.append(b)
    return out


def _restore_key_file(kp: Path, password: str) -> None:
    try:
        durable_write(kp, protect(password.encode("utf-8")))
    except Exception as exc:  # noqa: BLE001
        log.warning("암호 파일을 되살리지 못했습니다(%s): %s", kp.name, exc)


# 외부(이 PC 밖) 암호 출처 — 정규화 A1. (이름, 컨테이너) → [암호]. 설정을 아는 쪽(cli)이 등록.
_EXTERNAL_SOURCES: list = []


def set_external_sources(sources: list) -> None:
    _EXTERNAL_SOURCES[:] = list(sources)


# --- A1: 올라간 녹화 파일을 가리키는 '열쇠 위치'(escrow) -----------------------------------
# 사용자 결정: 컨테이너 암호는 그 컨테이너에서 나온 녹화 파일 메타데이터(syncnote_vault_password)에
# 들어가 GitHub 에 올라감. 그 파일의 위치(저장소·태그·에셋)를 컨테이너 옆 주인 기록(USB, 비밀
# 아님)과 키링 항목에 적어 두면, 이 PC 의 암호 파일·키링을 다 잃어도 GitHub 에서 앞부분 64KB 만
# 받아 암호를 찾을 수 있음. 새로 드러나는 것 없음(이미 올라간 메타데이터).
ESCROW_MAX = 3
ESCROW_HEAD_BYTES = 64 * 1024
# 앞부분을 이만큼씩 늘려 가며 읽음 — 보통 64KB 안(실측), 챕터·첨부가 큰 mkv 대비로 1MB·8MB 까지.
ESCROW_HEAD_STEPS = (64 * 1024, 1024 * 1024, 8 * 1024 * 1024)
PASSWORD_TAG = "syncnote_vault_password"


def note_escrow(state_dir: Path, uploaded: Path, pointer: dict) -> bool:
    """방금 올린 파일이 마운트된 우리 컨테이너 안에 있으면, 그 컨테이너의 주인 기록·키링에 위치를 적음."""
    from pathlib import PureWindowsPath

    drive = PureWindowsPath(str(uploaded)).drive.rstrip(":").upper()   # 마운트는 늘 Windows 드라이브 글자
    if not drive:
        return False
    name = next((n for n, rec in _read_mounts(Path(state_dir) / KEY_DIR).items()
                 if str(rec.get("letter") or "").upper() == drive), None)
    if not name:
        return False
    e = keyring_get(name)
    c = Path(str(e.get("container"))) if e and e.get("container") else None
    ptr = {k: str(pointer.get(k) or "") for k in ("repo", "tag", "asset")}
    if not all(ptr.values()):
        return False
    done = False
    if c is not None:
        ow = probe_owner(c)
        if ow.found:
            o = dict(ow.value)
            lst = [x for x in o.get("escrow", []) if x != ptr]
            o["escrow"] = ([ptr] + lst)[:ESCROW_MAX]
            try:
                write_hidden_text(owner_path(c), json.dumps(o))
                done = True
            except OSError as exc:
                log.debug("열쇠 위치를 주인 기록에 못 적음(%s): %s", name, exc)
    if e is not None:
        lst = [x for x in e.get("escrow", []) if x != ptr]
        e["escrow"] = ([ptr] + lst)[:ESCROW_MAX]
        with _kr_lock:
            done = _kr_write(name, e) or done
    return done


def escrow_pointers(name: str, container: Path) -> list[dict]:
    """컨테이너 옆 주인 기록(USB — 이 PC 를 잃어도 남음) → 키링 순으로 모은 열쇠 위치."""
    out: list[dict] = []
    ow = probe_owner(container)
    if ow.found:
        out += [x for x in ow.value.get("escrow", []) if isinstance(x, dict)]
    kr = probe_keyring(name)
    if kr.found:
        out += [x for x in kr.value.get("escrow", []) if isinstance(x, dict) and x not in out]
    return out


def password_from_head(data: bytes, *, ffprobe: str | None = None) -> str:
    """올라간 파일 앞부분에서 syncnote_vault_password. tracks.json(따로 올린 경우)이면 extra_tags,
    아니면 mkv 앞부분을 ffprobe 로(앞 64KB 로 읽힘 — 실측). 없으면 ''."""
    s = data.lstrip()
    if s[:1] == b"{":
        try:
            j = json.loads(data.decode("utf-8"))
            return str((j.get("extra_tags") or {}).get(PASSWORD_TAG) or "")
        except (ValueError, UnicodeDecodeError, AttributeError):
            return ""
    if not ffprobe:
        return ""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="vc-head-") as d:
        f = Path(d) / "head.mkv"
        f.write_bytes(data)
        try:
            r = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format_tags", "-of", "json", str(f)],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=60, creationflags=_NO_WINDOW)
            tags = (json.loads(r.stdout or "{}").get("format") or {}).get("tags") or {}
        except (OSError, subprocess.SubprocessError, ValueError):
            return ""
    for k, val in tags.items():
        if str(k).lower() == PASSWORD_TAG:
            return str(val)
    return ""


def iter_password_sources(name: str, container: Path, key_file: Path, *,
                          typed: list[str] | tuple = ()):
    """복구 사다리(정규화 B) — 지킴이의 mount 와 살리기 도구가 같은 순서로 씀. **게으르게**:
    앞 단계에서 열리면 뒤 단계(특히 네트워크인 외부 출처)는 아예 부르지 않음.
      1) 암호 파일  2) 키링(그 이름)  3) 키링(지문이 같은 다른 이름)  4) 외부 출처(A1)  5) 사람이 입력
    같은 암호는 한 번만."""
    seen: set[str] = set()

    def fresh(pw) -> bool:
        if not pw or str(pw) in seen:
            return False
        seen.add(str(pw))
        return True

    try:
        pw = unprotect(Path(key_file).read_bytes()).decode("utf-8")
        if fresh(pw):
            yield "file", pw
    except Exception as exc:  # noqa: BLE001 — 없음·깨짐: 다음 출처로
        log.debug("암호 파일을 못 읽음(%s): %s", name, exc)
    kr = probe_keyring(name)
    if kr.found and fresh(kr.value["pw"]):
        yield "keyring", str(kr.value["pw"])
    try:
        fp = fingerprint(container)
    except OSError:
        fp = ""
    if fp:
        for n in keyring_names():
            if n == name:
                continue
            o = probe_keyring(n)
            if o.found and o.value.get("fp") == fp and fresh(o.value["pw"]):
                yield "keyring", str(o.value["pw"])
    for src in list(_EXTERNAL_SOURCES):
        try:
            got = list(src(name, Path(container)) or ())
        except Exception as exc:  # noqa: BLE001 — 외부 출처 실패는 다음으로
            log.debug("외부 암호 출처 실패(%s): %s", name, exc)
            continue
        for pw in got:
            if fresh(pw):
                yield "external", str(pw)
    for pw in typed:
        if fresh(pw):
            yield "typed", str(pw)


def password_sources(name: str, container: Path, key_file: Path, *,
                     typed: list[str] | tuple = ()) -> list[tuple[str, str]]:
    """사다리 전체를 목록으로(보고·테스트용). 실제 열기는 iter_password_sources 로 게으르게."""
    return list(iter_password_sources(name, container, key_file, typed=typed))


def _ladder_open(t: Tools, container: Path, sources, *, run, wait_s: float):
    """사다리를 따라 열기: 출처마다 주 헤더로 먼저(앞 출처로 열리면 뒤는 안 부름), 모두 안 되면
    지금까지 나온 암호들로 백업 헤더. ((글자, 출처, 암호, 백업헤더?) | None, 시도 코드들)."""
    tried: list[tuple[str, str]] = []
    codes: list[int] = []
    for src, pw in sources:
        tried.append((src, pw))
        letter, code = _try_mount(t, container, pw, backup_header=False, run=run, wait_s=wait_s)
        if letter:
            return (letter, src, pw, False), codes
        codes.append(code)
    for src, pw in tried:
        letter, code = _try_mount(t, container, pw, backup_header=True, run=run, wait_s=wait_s)
        if letter:
            return (letter, src, pw, True), codes
        codes.append(code)
    return None, codes


def _password_candidates(v: Vault) -> list[tuple[str, str]]:
    return password_sources(v.name, v.container, v.key_file)  # 보고·옛 호출용(열기는 게으른 사다리)


def _repair_secrets(v: Vault, src: str, pw: str) -> None:
    """열린 암호로 다른 쪽을 맞춤. 키링은 '확실히 없음'이거나 값이 다를 때만 덮음."""
    if src != "file":
        log.warning("암호 파일이 아닌 %s 출처로 열었습니다 — 암호 파일·키링을 고칩니다: %s", src, v.name)
        _restore_key_file(v.key_file, pw)
        kr = probe_keyring(v.name)
        if kr.absent or (kr.found and kr.value.get("pw") != pw):
            keyring_backup(v, pw)
        return
    kr = probe_keyring(v.name)
    if kr.absent or (kr.found and kr.value.get("pw") != pw):
        if kr.found:
            log.warning("키링 백업 암호가 달라 맞춥니다(암호 파일 쪽이 열림): %s", v.name)
        keyring_backup(v, pw)


def _mount_root(letter: str) -> Path:
    return Path(f"{letter}:\\")


def _try_mount(t: Tools, container: Path, pw: str, *, backup_header: bool = False, run=_run,
               wait_s: float = 15.0) -> tuple[str, int]:
    """한 번 시도. (열린 드라이브 글자 | '', VeraCrypt 종료 코드)."""
    letter = free_letter()
    r = run(mount_cmd(t, container, pw, letter, backup_header=backup_header))
    root = _mount_root(letter)
    deadline = time.time() + wait_s
    while r.returncode == 0 and not root.exists() and time.time() < deadline:
        time.sleep(0.5)
    return (letter if r.returncode == 0 and root.exists() else ""), int(r.returncode)


def mount(v: Vault, *, tools: Tools | None = None, run=_run, wait_s: float = 15.0) -> Vault:
    """마운트 — 복구 사다리(iter_password_sources)를 게으르게 따라가며 주 헤더 → 백업 헤더.
    암호 파일이 아닌 출처로 열리면 암호 파일·키링을 고침. 모두 거부되고 파일이 확실히 있으면
    VaultRejected(영구), 시도할 암호가 없거나 그 밖의 실패는 VaultUnavailable(일시)."""
    t = tools or ensure_tools()
    opened, codes = _ladder_open(t, v.container, iter_password_sources(v.name, v.container, v.key_file),
                                 run=run, wait_s=wait_s)
    if opened:
        letter, src, pw, bk = opened
        v.letter = letter
        _note_mount(v, letter)
        keyring_set_letter(v.name, letter)
        _repair_secrets(v, src, pw)
        if bk:
            log.warning("주 헤더로 안 열려 백업 헤더로 열었습니다(예기치 않은 종료로 헤더 손상?): %s",
                        v.name, extra={"incident": "SYS.DISK.VAULT_BACKUP_HEADER"})
        return v
    if not codes:
        raise VaultUnavailable(f"열 암호가 없습니다(암호 파일·키링·외부 출처 모두 없음/모름): {v.name}")
    if all(c == 1 for c in codes) and probe_file(v.container).found:
        raise VaultRejected(f"가진 암호가 모두 거부됐습니다({len(codes)}번 시도): {v.name}")
    raise VaultUnavailable(f"암호 컨테이너를 마운트하지 못했습니다(코드 {codes}): {v.name}")


def dismount(v: Vault, *, tools: Tools | None = None, run=_run) -> bool:
    if not v.letter:
        return True
    t = tools or ensure_tools()
    r = run(dismount_cmd(t, v.letter))
    if r.returncode == 0:
        _note_mount(v, None)
        keyring_set_letter(v.name, "")
        v.letter = ""
        return True
    log.error("암호 컨테이너 해제 실패(코드 %s): %s", r.returncode, v.name)
    return False


def destroy(v: Vault, *, forget_key: bool = False, keep_key_file: bool = False, **kw) -> bool:
    """해제하고 컨테이너와 봉인한 암호 파일을 지웁니다(사용자 결정: 업로드·전사가 끝나면).

    forget_key: 키링 백업도 지움. 부르는 쪽이 'GitHub 릴리스·태그에 올라간 것을 확인했다'
    (지킴이, cli._verify_on_github) 또는 '아무것도 안 담긴 준비분'일 때만 True. 기본은 남김 —
    확인 없이 지운 경우에도 백업은 남아 있게(안전한 쪽)."""
    if v.letter and not dismount(v, **kw):
        return False
    try:
        v.container.unlink(missing_ok=True)
        if not keep_key_file:                         # 복사본이 남았으면 암호를 남김(siblings)
            v.key_file.unlink(missing_ok=True)
        owner_path(v.container).unlink(missing_ok=True)
    except OSError as exc:
        log.error("암호 컨테이너를 지우지 못했습니다(%s): %s", v.name, exc)
        return False
    if forget_key:
        keyring_forget(v.name)
    return True


def _backfill(v: Vault) -> None:
    """이 기능 전에 만든 컨테이너: 암호를 쥐고 있으니 내 것 — 키링·주인 기록을 채움.
    키링은 '확실히 없음'일 때만 씀(모름인데 덮으면 맞는 백업을 틀린 값으로 바꿀 수 있음)."""
    try:
        kr = probe_keyring(v.name)
        if kr.absent:
            keyring_backup(v, v.password())
        elif kr.found and kr.value.get("state") == "creating" and probe_file(v.container).found:
            # 포맷 도중 부모가 죽어도 VeraCrypt Format 은 끝까지 만들 수 있음(실측) — 마무리 기록
            keyring_backup(v, v.password())
        if probe_file(owner_path(v.container)).absent:
            write_owner(v.container)
    except Exception as exc:  # noqa: BLE001
        log.debug("백필 생략(%s): %s", v.name, exc)


MINE, NOT_MINE, LOOKALIKE = "mine", "not_mine", "lookalike"


def identity(c: Path) -> tuple[str, str]:
    """이 컨테이너가 '내 그 이름의 것'인가(2단계 정규화: 이름이 아니라 지문으로). (판정, 이유).

      MINE       내 것(또는 주인 기록·지문 기록이 없는 옛 것 — 열어 봄, 열기는 파괴적이지 않음)
      NOT_MINE   주인 기록이 다른 PC·사용자
      LOOKALIKE  이름은 같지만 키링·주인 기록의 지문과 내용이 다름
      UNKNOWN    지문을 읽을 수 없음 — 예: 마운트돼 있어 VeraCrypt 가 파일을 잠금(실측). '다름'이 아님."""
    ow = probe_owner(c)
    if ow.found and not is_mine(ow.value):
        return NOT_MINE, "다른 PC·사용자의 컨테이너(주인 기록)"
    kr = probe_keyring(c.stem)
    want = str(kr.value.get("fp") or "") if kr.found else ""
    if not want and ow.found:
        want = str(ow.value.get("fp") or "")
    if want:
        try:
            if fingerprint(c) != want:
                return LOOKALIKE, "이름은 같지만 지문이 다른 컨테이너"
        except OSError as exc:
            return UNKNOWN, f"지문을 읽을 수 없음(마운트 중?): {exc}"
    return MINE, ""


def pending(overflow_bases: list[Path], state_dir: Path) -> list[Vault]:
    """아직 지워지지 않은 내 컨테이너들 — 위치마다 하나씩(같은 것의 복사본도 각각).

    암호 파일이 없어도 키링 백업이 있으면 포함하고 파일을 되살립니다(예기치 않은 종료 복구).
    이름이 같아도 지문·주인이 다르면 빼고 알림(identity)."""
    out: list[Vault] = []
    seen_paths: set[str] = set()
    for base in list(overflow_bases) + keyring_bases():
        lst = probe_listing(base)
        if not lst.found:
            continue
        for c in lst.value:
            key = os.path.normcase(str(c))
            if key in seen_paths:
                continue
            seen_paths.add(key)
            who, why = identity(c)
            if who == LOOKALIKE:                    # 이름은 내 것인데 내용이 다름 — 사람이 볼 일
                note_once(state_dir, f"lookalike:{os.path.normcase(str(c))}",
                          "이름은 같지만 지문이 다른 컨테이너를 건너뜁니다: %s", c,
                          incident="SYS.DISK.VAULT_LOOKALIKE")
                continue
            if who != MINE:                         # 남의 것, 또는 지금은 확인 못 함(다음 정리 때)
                log.debug("암호 컨테이너를 건너뜁니다(%s): %s", why, c)
                continue
            kp = key_path(state_dir, c.stem)
            if probe_file(kp).absent:
                kr = probe_keyring(c.stem)
                if kr.found:
                    _restore_key_file(kp, str(kr.value["pw"]))
                    log.warning("암호 파일이 없어 키링 백업으로 되살렸습니다: %s", c.stem)
            if kp.exists():
                v = Vault(c, kp)
                _backfill(v)
                out.append(v)
    return out


def siblings(v: Vault, vaults: list[Vault]) -> list[Vault]:
    """같은 이름(=같은 암호)을 쓰는 다른 위치의 컨테이너(복사본). 마지막 하나를 지울 때까지
    암호 파일·키링 백업을 남겨야 합니다 — 먼저 지우면 남은 복사본이 열 방법을 잃음."""
    me = os.path.normcase(str(v.container))
    return [o for o in vaults if o.name == v.name and os.path.normcase(str(o.container)) != me
            and o.container.exists()]


def metadata(v: Vault) -> dict:
    """올리는 파일의 메타데이터에 남길 것(사용자 결정). 세그먼트마다 다른 암호라 이미 올라간
    그 녹화만 열 수 있습니다."""
    return {"syncnote_vault": v.container.name, "syncnote_vault_password": v.password()}


def manifest(v: Vault, files: list[Path]) -> str:
    return json.dumps({"vault": v.container.name, "files": [str(f) for f in files]}, ensure_ascii=False)


def bases(layout) -> list[Path]:
    """컨테이너가 있을 수 있는 곳 — 넘겨 쓴 적 있는 드라이브의 sync-note-overflow."""
    from .storage import known_roots

    out = [Path(r).parent for r in known_roots(layout.state, existing_only=False)]
    # 3단계 정규화: 기록(overflow_roots.json)·키링에만 기대지 않고 모든 붙박이·이동식 드라이브의
    # <드라이브>\<넘김 폴더>\.v 를 직접 봄 — 기록을 잃었거나 다른 글자로 꽂힌 USB 도 찾게.
    extra = keyring_bases() + scan_drives({b.name for b in out} | {DEFAULT_OVERFLOW_DIR})
    seen = {os.path.normcase(str(x)) for x in out}
    for b in extra:
        if os.path.normcase(str(b)) not in seen:
            seen.add(os.path.normcase(str(b)))
            out.append(b)
    return out


DEFAULT_OVERFLOW_DIR = "sync-note-overflow"


def scan_drives(dir_names: set[str]) -> list[Path]:
    r"""붙박이·이동식 드라이브에서 <드라이브>\<이름>\.v 가 있는 넘김 폴더. 빈 카드 리더·광학 드라이브가
    '디스크 없음' 대화상자를 띄우지 않게 오류 모드를 잠시 바꿈."""
    if not _is_windows():
        return []
    from .storage import list_drives

    k = ctypes.windll.kernel32
    old = ctypes.c_uint()
    SEM = 0x0001 | 0x8000                      # SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX
    k.SetThreadErrorMode(SEM, ctypes.byref(old))
    out: list[Path] = []
    try:
        for root, _kind in list_drives():
            for n in sorted(dir_names):
                b = Path(root) / n
                try:
                    if (b / VAULT_DIR).is_dir():
                        out.append(b)
                except OSError:
                    continue
    finally:
        k.SetThreadErrorMode(old.value, None)
    return out


def find(layout, name: str) -> Vault | None:
    for base in bases(layout):
        c = Path(base) / VAULT_DIR / f"{name}{SUFFIX}"
        kp = key_path(layout.state, name)
        if c.exists() and kp.exists():
            return Vault(c, kp)
    return None


def open_by_name(layout, name: str, **kw) -> Vault | None:
    """이름으로 찾아 마운트. 못 찾거나(드라이브 빠짐) 못 열면 None — 호출자가 다음에 다시."""
    v = find(layout, name)
    if v is None:
        return None
    try:
        return mount(v, **kw)
    except Exception as exc:  # noqa: BLE001
        log.warning("암호 컨테이너를 열지 못했습니다(%s): %s", name, exc)
        return None


# ---------------------------------------------------------------------------
#  격리된 컨테이너 살리기(사람이 실행: vault_rescue.bat / --rescue)
# ---------------------------------------------------------------------------
def quarantined(overflow_bases: list[Path]) -> list[Path]:
    out: list[Path] = []
    for b in overflow_bases:
        q = Path(b) / VAULT_DIR / QUARANTINE_DIR
        try:
            out += sorted(q.glob(f"*{SUFFIX}")) if q.is_dir() else []
        except OSError:
            continue
    return out


def _orig_name(q: Path) -> str:
    """격리 이름 '<이름>.<YYYYmmddHHMMSS>.hc' → '<이름>'."""
    stem = q.stem
    head, _, tail = stem.rpartition(".")
    return head if head and tail.isdigit() and len(tail) == 14 else stem


def rescue(layout, *, apply: bool = False, typed: list[str] | None = None, tools: Tools | None = None,
           run=_run, wait_s: float = 15.0, only: list[Path] | None = None) -> list[dict]:
    """격리된 컨테이너마다: 가진 암호(+입력한 암호)를 주 헤더 → 백업 헤더 순으로 시도해 열어 보고
    안의 파일 수·크기를 보고. apply 면 연 것을 .v 로 되돌리고 암호 파일·키링·주인 기록을 다시 씀 —
    그러면 지킴이가 보통 흐름(올림 → GitHub 교차확인 → 삭제)으로 처리합니다. 지우는 일은 없음."""
    t = tools or ensure_tools()
    st = Path(layout.state)
    rows: list[dict] = []
    for q in (only if only is not None else quarantined(bases(layout))):
        name = _orig_name(q)
        row: dict = {"path": str(q), "name": name, "result": "no_password", "via": "", "header": "",
                     "files": 0, "bytes": 0}
        try:
            row["fp"] = fingerprint(q)[:12]
        except OSError as exc:
            row.update(result=UNKNOWN, why=f"지문을 읽을 수 없음: {exc}")
            rows.append(row)
            continue
        opened, codes = _ladder_open(t, q, iter_password_sources(name, q, key_path(st, name),
                                                                 typed=list(typed or [])),
                                     run=run, wait_s=wait_s)
        if codes and not opened:
            row["result"] = "rejected"
        if opened:
            letter, src, pw, bk = opened
            root = _mount_root(letter)
            try:
                files = [f for f in root.rglob("*") if f.is_file() and "System Volume Information" not in f.parts]
                row["files"], row["bytes"] = len(files), sum(f.stat().st_size for f in files)
            except OSError:
                pass
            run(dismount_cmd(t, letter))
            row.update(result="opened", via=src, header="backup" if bk else "primary")
            if apply:
                dest = q.parent.parent / f"{name}{SUFFIX}"
                if dest.exists():
                    row["result"] = "conflict"
                else:
                    try:
                        q.replace(dest)
                        if owner_path(q).exists():
                            owner_path(q).replace(owner_path(dest))
                        else:
                            write_owner(dest)
                        kp = key_path(st, name)
                        _restore_key_file(kp, pw)
                        keyring_backup(Vault(dest, kp), pw)
                        row.update(result="restored", path=str(dest))
                        log.warning("격리된 암호 컨테이너를 살려 되돌렸습니다(%s, %s 헤더): %s",
                                    src, row["header"], dest)
                    except OSError as exc:
                        row.update(result="opened", why=f"되돌리지 못함: {exc}")
        rows.append(row)
    return rows


RESCUE_BACKOFF_S = (3600, 6 * 3600, 24 * 3600)   # 격리된 것을 다시 시도하는 간격(이후 24시간마다)


def auto_rescue(layout, *, now: float | None = None, tools: Tools | None = None, run=_run) -> int:
    """격리는 끝이 아님(정규화 B): 지킴이가 1시간 → 6시간 → 24시간 간격으로 다시 시도.
    자동 출처(암호 파일·키링·지문이 같은 키링·외부 출처)로 열리면 사람 확인 없이 되돌림 —
    사람이 입력하는 암호만 vault_rescue.bat. 되돌린 수."""
    now = time.time() if now is None else now
    st = Path(layout.state)
    d = _rstate(st)
    sched = d.setdefault("rescue", {})
    due: list[Path] = []
    for q in quarantined(bases(layout)):
        k = os.path.normcase(str(q))
        if float(sched.get(k, {}).get("next", 0)) <= now:
            due.append(q)
    if not due:
        return 0
    rows = rescue(layout, apply=True, tools=tools, run=run, only=due)
    n = 0
    for q, r in zip(due, rows, strict=True):          # rescue 는 대상마다 한 줄
        k = os.path.normcase(str(q))
        if r["result"] == "restored":
            sched.pop(k, None)
            n += 1
            continue
        tries = int(sched.get(k, {}).get("tries", 0)) + 1
        wait = RESCUE_BACKOFF_S[min(tries - 1, len(RESCUE_BACKOFF_S) - 1)]
        sched[k] = {"tries": tries, "next": now + wait, "last": r["result"]}
    d["rescue"] = {k: v for k, v in sched.items() if Path(k).exists()}   # 사라진(되돌린·옮긴) 것은 기록에서 뺌
    _rsave(st, d)
    return n


def report(layout) -> dict:
    """정리 상태 보고서(5단계 정규화) — **읽기만**(되살리기·백필·격리·이슈 없음). doctor·--report 용.

    컨테이너마다 세 가지 상태로 본 증거와 지킴이가 내릴 판단(verdict):
      ok          내 것, 암호 파일 있음
      restorable  암호 파일 없음 + 키링 있음 → 다음 정리 때 되살림
      unopenable  내 것인데 암호 파일·키링 모두 확실히 없음 → 격리 대상
      not_mine    다른 PC·사용자의 것, 또는 주인 기록·암호 모두 없음 → 건드리지 않음
      lookalike   이름은 같지만 지문이 다름 → 건드리지 않음
      unknown     하나라도 확인 못 함 → 아무것도 안 함
    stuck 은 연속 실패 수(4단계)."""
    st = Path(layout.state)
    kd = st / KEY_DIR
    mounted = _read_mounts(kd)
    fails = _rstate(st).get("fail", {})
    gone_rec = _rstate(st).get("gone", {})
    rows: list[dict] = []
    quarantined = 0
    seen: set[str] = set()
    try:
        bs = bases(layout)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"드라이브를 볼 수 없음: {exc}", "rows": [], "counts": {}}
    for b in bs:
        q = Path(b) / VAULT_DIR / QUARANTINE_DIR
        try:
            quarantined += len(list(q.glob(f"*{SUFFIX}"))) if q.is_dir() else 0
        except OSError:
            pass
        lst = probe_listing(b)
        if not lst.found:
            if lst.state == UNKNOWN:
                rows.append({"path": str(b), "verdict": UNKNOWN, "why": lst.error})
            continue
        for c in lst.value:
            k = os.path.normcase(str(c))
            if k in seen:
                continue
            seen.add(k)
            ow, kf, kr = probe_owner(c), probe_file(key_path(st, c.stem)), probe_keyring(c.stem)
            who, why = identity(c)
            if ow.found:
                owner = "mine" if is_mine(ow.value) else "other"
            else:
                owner = "none" if ow.absent else UNKNOWN
            if who in (LOOKALIKE, NOT_MINE, UNKNOWN):
                verdict = who
            elif kf.found:
                verdict = "ok"
            elif kf.absent and kr.found:
                verdict = "restorable"
            elif kf.absent and kr.absent:
                verdict = "unopenable" if owner == "mine" else "not_mine"
            else:
                verdict = UNKNOWN
            try:
                fp = fingerprint(c)[:12]
            except OSError:
                fp = "?"
            rows.append({"name": c.stem, "path": str(c), "fp": fp, "owner": owner, "key_file": kf.state,
                         "keyring": kr.state, "mounted": mounted.get(c.stem, {}).get("letter", ""),
                         "stuck": int(fails.get(c.stem, {}).get("n", 0)), "verdict": verdict,
                         "why": why or kf.error or kr.error})
    on_disk = {r.get("name") for r in rows}
    gone = [n for n in keyring_names() if n not in on_disk and n in gone_rec]
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    counts["stuck"] = sum(1 for r in rows if r.get("stuck", 0) >= STUCK_AFTER)
    return {"rows": rows, "counts": counts, "quarantined": quarantined, "gone": gone}


_VERDICT_KO = {"ok": "정상", "restorable": "되살릴 것", "unopenable": "열 방법 없음(격리 대상)",
               "not_mine": "남의 것", "lookalike": "이름만 같음", UNKNOWN: "확인 못 함"}


def status_line(layout) -> str:
    """doctor 용 한 줄: 설치 여부와 컨테이너 정리 상태(읽기만 — report)."""
    tools = find_tools()
    where = "설치됨" if tools else "없음(다른 드라이브로 넘길 때만 필요)"
    try:
        r = report(layout)
    except Exception as exc:  # noqa: BLE001
        return f"VeraCrypt {where} · 정리 상태 확인 실패: {exc}"
    c = r.get("counts", {})
    parts = [f"{_VERDICT_KO[k]} {c[k]}" for k in _VERDICT_KO if c.get(k)]
    if c.get("stuck"):
        parts.append(f"오래 못 엶 {c['stuck']}")
    if r.get("quarantined"):
        parts.append(f"격리됨 {r['quarantined']}")
    if r.get("gone"):
        parts.append(f"사라짐 {len(r['gone'])}")
    extra = f" · 암호 컨테이너: {', '.join(parts)}" if parts else ""
    return f"VeraCrypt {where}{extra}"


def live_capture() -> str:
    """라이브(검증된) 녹화·중계가 있으면 그 라벨, 없으면 ''. VB-CABLE 설치 게이트와 같은 판정."""
    try:
        from . import vbcable_fetch
        return vbcable_fetch._active_capture(vbcable_fetch._state_dir())
    except Exception:  # noqa: BLE001 — 확인 실패가 설치를 영원히 막지 않게
        return ""


def main(argv: list[str] | None = None) -> int:
    """녹화와 분리된 설치·점검 경로(doctor·setup 에서 부름). 녹화 중에는 쓰지 않습니다.

        python -m syncnote.vault            설치 여부만
        python -m syncnote.vault --install  없으면 설치(관리자가 아니면 UAC 승격)
        python -m syncnote.vault --report   암호 컨테이너 정리 상태(읽기만)
        python -m syncnote.vault --rescue [--yes]  격리된 컨테이너 살리기(--yes 면 되돌림)
    종료 코드: 0 설치됨/있음, 1 설치 실패, 3 라이브 녹화·중계 중이라 미룸.
    """
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if "--report" in args:
        return _print_report()
    if "--rescue" in args:
        return _cli_rescue(apply="--yes" in args)
    t = find_tools()
    if "--install" in args and t is None:
        try:                                         # 멈춤 이슈(SYS.DISK.VAULT_INSTALL_STUCK)가 실제로 올라가게
            from . import incidents
            from .config import load as _load
            from .paths import Layout as _Layout

            _cfg = _load(lenient=True)
            incidents.install(_cfg, _Layout(_cfg.data_dir))
        except Exception as exc:  # noqa: BLE001
            log.debug("이슈 보고 없이 진행: %s", exc)
        live = live_capture()
        if live:
            # 드라이버 설치(MSI 약 55초 디스크·CPU + 커널 드라이버 적재)를 라이브 녹음과 겹치지 않게
            # — VB-CABLE 과 같은 게이트(검증된 잠금: PID 생존 + 신선도). 다음 실행 때 다시.
            print(f"녹화/중계 중이라 VeraCrypt 설치를 미룹니다({live}) — 끝난 뒤 스크립트를 실행하면 설치합니다.")
            return 3
        print("VeraCrypt 가 없어 설치합니다(공식 MSI, 서명 확인 후 설치 마법사를 띄워 자동 진행)…")
        reset_install_attempt()
        install_veracrypt(timeout=int(os.environ.get("SYNCNOTE_VERACRYPT_TIMEOUT") or 300))
        t = find_tools()
    print(f"VeraCrypt: {'설치됨 — ' + str(t.veracrypt) if t else '설치되지 않음'}")
    if t is None and "--install" in args:
        print("설치하지 못했습니다. 관리자 PowerShell 에서 직접: "
              "winget install --id IDRIX.VeraCrypt -e  (또는 공식 MSI)", file=sys.stderr)
        return 1
    return 0


def _print_report() -> int:
    from .config import load
    from .paths import Layout

    r = report(Layout(load(lenient=True).data_dir))
    if r.get("error"):
        print(r["error"])
        return 1
    print(status_line_from(r))
    for row in r["rows"]:
        if "name" not in row:
            print(f"  [확인 못 함] {row['path']} — {row['why']}")
            continue
        print(f"  [{_VERDICT_KO.get(row['verdict'], row['verdict'])}] {row['name']}  지문 {row['fp']}  "
              f"주인 {row['owner']} · 암호 파일 {row['key_file']} · 키링 {row['keyring']}"
              + (f" · 마운트 {row['mounted']}:" if row["mounted"] else "")
              + (f" · 연속 실패 {row['stuck']}" if row["stuck"] else "")
              + (f"  ({row['why']})" if row["why"] else ""))
        print(f"      {row['path']}")
    for n in r.get("gone", []):
        print(f"  [사라짐] {n} — 키링에만 남음(유예 뒤 정리)")
    return 0


_RESCUE_KO = {"opened": "열림(되돌릴 수 있음)", "restored": "되돌림 — 지킴이가 이어서 처리",
              "rejected": "가진 암호로 안 열림", "no_password": "시도할 암호 없음",
              "conflict": "같은 이름이 이미 있어 그대로 둠", UNKNOWN: "확인 못 함"}


def _cli_rescue(*, apply: bool) -> int:
    import getpass
    import sys

    from .config import load
    from .paths import Layout

    cfg = load(lenient=True)
    layout = Layout(cfg.data_dir)
    try:
        from .cli import github_password_source
        set_external_sources([github_password_source(cfg)])      # 사다리 4단(A1)도 사람 손 없이
    except Exception as exc:  # noqa: BLE001
        log.debug("GitHub 열쇠 위치 출처 없이 진행: %s", exc)
    typed: list[str] = []

    def show(rows: list[dict]) -> None:
        if not rows:
            print("격리된 암호 컨테이너가 없습니다.")
        for r in rows:
            extra = (f" · {r['via']} 암호, {'백업' if r['header'] == 'backup' else '주'} 헤더 · "
                     f"파일 {r['files']}개 {r['bytes'] / 1e6:.1f}MB") if r["result"] in ("opened", "restored") else ""
            print(f"  [{_RESCUE_KO.get(r['result'], r['result'])}] {r['name']}  지문 {r.get('fp', '?')}{extra}")
            print(f"      {r['path']}" + (f"  ({r['why']})" if r.get("why") else ""))

    rows = rescue(layout, apply=False)
    show(rows)
    interactive = sys.stdin.isatty()
    stuck = [r for r in rows if r["result"] in ("rejected", "no_password")]
    while stuck and interactive:
        pw = getpass.getpass("  안 열린 것에 시도할 암호(올라간 녹화 파일 정보의 syncnote_vault_password 등, "
                             "빈 줄이면 건너뜀): ")
        if not pw:
            break
        typed.append(pw)
        rows = rescue(layout, apply=False, typed=typed)
        show(rows)
        stuck = [r for r in rows if r["result"] in ("rejected", "no_password")]
    if not any(r["result"] == "opened" for r in rows):
        if stuck:
            print("  안 열리면: VeraCrypt 를 직접 열어 '백업 헤더 사용'으로 시도하거나, 그 녹화의 올라간 "
                  "파일 정보(syncnote_vault_password)에서 암호를 찾아 다시 실행하세요.")
        return 0 if not stuck else 1
    if not apply and interactive:
        apply = input("  열린 것을 되돌려 지킴이가 이어서 올리게 할까요? (Y/N) ").strip().lower() == "y"
    if apply:
        show([r for r in rescue(layout, apply=True, typed=typed) if r["result"] != "no_password"])
    return 0


def status_line_from(r: dict) -> str:
    c = r.get("counts", {})
    parts = [f"{_VERDICT_KO[k]} {c[k]}" for k in _VERDICT_KO if c.get(k)]
    if r.get("quarantined"):
        parts.append(f"격리됨 {r['quarantined']}")
    return "암호 컨테이너: " + (", ".join(parts) if parts else "없음")


if __name__ == "__main__":
    raise SystemExit(main())
