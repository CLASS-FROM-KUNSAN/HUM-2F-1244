r"""실기기 인벤토리 — 이슈에 필수로 붙이는 시스템·드라이버·장치·프로그램·저장공간·폴더 크기.

사용자 결정(2026-12-26): 이슈로 로그를 올릴 때 아래를 **모두 필수로** 올림. 올리는 곳은 지금 설정의
이슈 저장소(공개) 그대로 — 개인정보 가리기는 하지 않음(사용자 판단). 단 비밀값(토큰·비밀번호 꼴)만은
가립니다: 공개 이슈에 토큰이 찍히면 누구나 저장소에 쓸 수 있게 됨.

  1. 시스템 정보   systeminfo
  2. 드라이버 정보 Win32_PnPSignedDriver
  3. 전체 장치 목록 Get-PnpDevice
  4. 전체 프로그램 목록 Uninstall 레지스트리(64·32비트·사용자) + 스토어 앱(Get-AppxPackage)
  5. 전체 저장공간 Win32_LogicalDisk + Get-PhysicalDisk
  6. 폴더 크기 — 사용자가 준 명령 그대로(FOLDER_SIZE_PS)를 사용자 홈·녹화 데이터·프로그램 폴더·C:\ 에서

수집은 오래 걸릴 수 있어(C:\ 전체를 훑으면 수십 분) 이슈를 올리는 자리(녹화 프로세스일 수 있음)에서
하지 않습니다. `python -m syncnote.inventory --collect` 가 따로 모아 상태 폴더에 두고(latest.md),
incidents 가 새 이슈마다 그것을 댓글로 나눠 붙입니다. 녹화·중계 중이면 모으지 않습니다.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .logging_setup import get as get_logger

log = get_logger("inventory")

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 사용자가 준 명령 그대로(바꾸지 말 것). 표로 보이게 출력 형식만 뒤에 붙입니다.
FOLDER_SIZE_PS = (
    'Get-ChildItem | ForEach-Object { $size = if ($_.PSIsContainer) { (Get-ChildItem $_.FullName -Recurse '
    '-File -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum } else { $_.Length }; '
    '[PSCustomObject]@{ Name = $_.Name; Type = if ($_.PSIsContainer) { "Folder" } else { "File" }; '
    '"Size(MB)" = [math]::Round($size / 1MB, 2) } } | Sort-Object "Size(MB)" -Descending'
)

_PS_SECTIONS = {
    "드라이버 정보": (
        "Get-CimInstance Win32_PnPSignedDriver | Sort-Object DeviceClass, DeviceName | "
        "Format-Table DeviceClass, DeviceName, Manufacturer, DriverProviderName, DriverVersion, DriverDate, "
        "InfName -AutoSize | Out-String -Width 400"),
    "전체 장치 목록": (
        "Get-PnpDevice | Sort-Object Class, FriendlyName | "
        "Format-Table Status, Class, FriendlyName, InstanceId -AutoSize | Out-String -Width 400"),
    "전체 프로그램 목록": (
        "$k = 'HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',"
        "'HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',"
        "'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*'; "
        "Get-ItemProperty $k -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName } | "
        "Sort-Object DisplayName | Format-Table DisplayName, DisplayVersion, Publisher, InstallDate -AutoSize | "
        "Out-String -Width 400; '--- 스토어 앱 ---'; "
        "Get-AppxPackage -ErrorAction SilentlyContinue | Sort-Object Name | "
        "Format-Table Name, Version, Publisher -AutoSize | Out-String -Width 400"),
    "전체 저장공간": (
        "Get-CimInstance Win32_LogicalDisk | Format-Table DeviceID, DriveType, FileSystem, VolumeName, "
        "@{n='Size(GB)';e={[math]::Round($_.Size/1GB,1)}}, @{n='Free(GB)';e={[math]::Round($_.FreeSpace/1GB,1)}} "
        "-AutoSize | Out-String -Width 300; "
        "Get-PhysicalDisk -ErrorAction SilentlyContinue | Format-Table FriendlyName, MediaType, BusType, "
        "HealthStatus, @{n='Size(GB)';e={[math]::Round($_.Size/1GB,1)}} -AutoSize | Out-String -Width 300"),
}

# 공개 이슈에 찍히면 안 되는 비밀값만(개인정보는 사용자 결정으로 가리지 않음)
_SECRETS = re.compile(
    r"(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"(?i:(?:token|password|passwd|secret|api[_-]?key)\s*[:=]\s*)\S+)")


def scrub_secrets(text: str) -> str:
    return _SECRETS.sub("[비밀값 가림]", text)


# ---------------------------------------------------------------------------
# Windows 버전(1번 지원 판정, 3번 doctor 보고)
# ---------------------------------------------------------------------------
@dataclass
class WinVersion:
    major: int = 0
    build: int = 0
    ubr: int = 0
    product: str = ""
    display: str = ""          # 22H2 등
    arch: str = ""

    @property
    def name(self) -> str:
        if self.major >= 10:
            return "Windows 11" if self.build >= 22000 else "Windows 10"
        return self.product or "Windows(10 미만)"

    @property
    def supported(self) -> bool:
        """Windows 10 이상(1607·14393 포함 — 반드시 지원). 그 아래도 막지는 않음."""
        return self.major >= 10

    @property
    def old_win10(self) -> bool:
        """1809(17763) 전 Windows 10 — tar.exe(1803~)·winget(LTSB 없음) 없이 호환 경로를 탐."""
        return self.major == 10 and 0 < self.build < 17763

    def line(self) -> str:
        edition = self.product.replace("Windows 10", "").replace("Windows 11", "").strip()
        bits = [self.name, edition, self.display, f"빌드 {self.build}.{self.ubr}" if self.build else "",
                self.arch]
        return " ".join(b for b in bits if b)


def windows_version() -> WinVersion | None:
    """레지스트리에서 읽음. Windows 가 아니면 None. CurrentMajorVersionNumber 는 10 부터만 있음."""
    if os.name != "nt":
        return None
    import winreg

    v = WinVersion(arch=os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE", ""))
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
            def get(name, default=None):
                try:
                    return winreg.QueryValueEx(k, name)[0]
                except OSError:
                    return default
            v.major = int(get("CurrentMajorVersionNumber", 0) or 0)
            v.build = int(str(get("CurrentBuildNumber", get("CurrentBuild", "0")) or 0))
            v.ubr = int(get("UBR", 0) or 0)
            v.product = str(get("ProductName", "") or "")
            v.display = str(get("DisplayVersion", get("ReleaseId", "")) or "")
            if not v.major:
                cur = str(get("CurrentVersion", "") or "")          # 6.1=7, 6.3=8.1
                v.major = int(cur.split(".")[0]) if cur[:1].isdigit() else 0
    except OSError:
        pass
    return v


# ---------------------------------------------------------------------------
# 수집
# ---------------------------------------------------------------------------
def state_dir() -> Path:
    from .config import load
    from .paths import Layout

    cfg = load(lenient=True)
    return Path(Layout(cfg.data_dir).state) / "inventory"


def folder_roots() -> list[tuple[str, Path]]:
    roots: list[tuple[str, Path]] = [("사용자 홈", Path.home())]
    try:
        from .config import load
        roots.append(("녹화 데이터 폴더", Path(load(lenient=True).data_dir)))
    except Exception:  # noqa: BLE001
        pass
    roots.append(("프로그램(저장소) 폴더", Path(__file__).resolve().parents[2]))
    roots.append(("C:\\ 드라이브 루트", Path((os.environ.get("SYSTEMDRIVE") or "C:") + "\\")))
    return roots


def _powershell(script: str, timeout: int, cwd: Path | None = None) -> str:
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
           "[Console]::OutputEncoding = [Text.Encoding]::UTF8; $ProgressPreference = 'SilentlyContinue'; "
           + script]
    r = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=str(cwd) if cwd else None,
                       creationflags=_NO_WINDOW)
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace").strip()
    return out + (f"\n[stderr]\n{err[-2000:]}" if err and not out.strip() else "")


def _systeminfo(timeout: int) -> str:
    r = subprocess.run(["systeminfo"], capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
    for enc in ("oem", "mbcs", "utf-8"):
        try:
            return r.stdout.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return r.stdout.decode("utf-8", "replace")


def collect(*, heavy: bool = True, section_timeout: int = 600, root_timeout: int = 3600,
            ps=_powershell, sysinfo=_systeminfo, roots=None) -> dict:
    """모읍니다 → {"collected_at", "sections": [[제목, 본문, 초]], "skipped": [...]}.
    heavy=False 면 C:\\ 루트 폴더 크기를 건너뜀(시간이 오래 걸림)."""
    sections: list[list] = []
    skipped: list[str] = []

    def run(title: str, fn) -> None:
        t0 = time.time()
        try:
            text = fn()
        except subprocess.TimeoutExpired:
            text = "(시간 초과로 수집하지 못함)"
        except Exception as exc:  # noqa: BLE001 — 한 칸이 실패해도 나머지는 올림
            text = f"(수집 실패: {type(exc).__name__}: {exc})"
        sections.append([title, scrub_secrets(text.strip()), round(time.time() - t0, 1)])

    run("시스템 정보", lambda: sysinfo(section_timeout))
    for title, script in _PS_SECTIONS.items():
        run(title, lambda s=script: ps(s, section_timeout))
    for label, root in (roots if roots is not None else folder_roots()):
        title = f"폴더 크기 — {label} ({root})"
        if not heavy and label.startswith("C:"):
            skipped.append(title)
            continue
        if not Path(root).is_dir():
            sections.append([title, "(폴더 없음)", 0.0])
            continue
        run(title, lambda r=root: ps(FOLDER_SIZE_PS + " | Format-Table -AutoSize | Out-String -Width 300",
                                     root_timeout, cwd=r))
    return {"collected_at": time.time(), "sections": sections, "skipped": skipped}


def render(inv: dict, machine: str = "") -> str:
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(inv.get("collected_at", 0)))
    out = [f"## 실기기 인벤토리{f' — {machine}' if machine else ''} ({when} 수집)", ""]
    for title, body, sec in inv.get("sections", []):
        out += [f"<details><summary>{title} ({sec}초)</summary>", "", "```", body or "(비어 있음)", "```",
                "</details>", ""]
    for s in inv.get("skipped", []):
        out.append(f"- {s}: 녹화·중계 중이라 이번엔 생략")
    return "\n".join(out)


def save(inv: dict, d: Path | None = None) -> Path:
    d = Path(d or state_dir())
    d.mkdir(parents=True, exist_ok=True)
    p = d / "latest.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(inv, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)
    return p


def load_latest(d: Path | None = None) -> dict | None:
    try:
        return json.loads((Path(d or state_dir()) / "latest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def chunks(text: str, limit: int = 60000) -> list[str]:
    """GitHub 댓글 한도(65536자) 아래로 나눔. 코드 블록 안에서 자르면 닫고 다음 조각에서 다시 엶."""
    out: list[str] = []
    cur: list[str] = []
    size = 0
    in_code = False
    for line in text.splitlines():
        while len(line) > limit - 100:              # 한 줄이 너무 길면 쪼갬
            head, line = line[:limit - 100], line[limit - 100:]
            cur, size, in_code = _push(out, cur, size, in_code, head, limit)
        cur, size, in_code = _push(out, cur, size, in_code, line, limit)
    if cur:
        out.append("\n".join(cur))
    return out


def _push(out, cur, size, in_code, line, limit):
    if size + len(line) + 1 > limit - 10:
        if in_code:
            cur.append("```")
        out.append("\n".join(cur))
        cur, size = (["```"] if in_code else []), (4 if in_code else 0)
    cur.append(line)
    size += len(line) + 1
    if line.strip() == "```":
        in_code = not in_code
    return cur, size, in_code


def comments(inv: dict, machine: str = "") -> list[str]:
    parts = chunks(render(inv, machine))
    n = len(parts)
    return [f"{p}\n\n_(인벤토리 {i}/{n})_" if n > 1 else p for i, p in enumerate(parts, 1)]


# ---------------------------------------------------------------------------
# 따로 모으기(분리된 프로세스)
# ---------------------------------------------------------------------------
STALE_SEC = 24 * 3600


def _live_capture() -> str:
    try:
        from .vault import live_capture
        return live_capture()
    except Exception:  # noqa: BLE001
        return ""


def spawn_collector(d: Path | None = None) -> bool:
    """뒤에서 모으기 시작(기다리지 않음). 이미 모으는 중이거나 녹화·중계 중이면 안 함."""
    d = Path(d or state_dir())
    lock = d / "collecting"
    try:
        if lock.exists() and time.time() - lock.stat().st_mtime < 3 * 3600:
            return False
    except OSError:
        pass
    if _live_capture():
        return False
    try:
        d.mkdir(parents=True, exist_ok=True)
        lock.write_text(str(os.getpid()), encoding="utf-8")
        # DETACHED_PROCESS 를 같이 넣으면 Windows 가 CREATE_NO_WINDOW 를 무시함. 그러면 .venv 의 python.exe 가 진짜
        # python 을 다시 띄울 때 물려줄 콘솔이 없어 검은 창이 새로 뜸(2026-12-27). 이것만으로도 이 창을 닫아도 계속 돎.
        flags = (_NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) if os.name == "nt" else 0
        subprocess.Popen([sys.executable, "-m", "syncnote.inventory", "--collect"], creationflags=flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, start_new_session=(os.name != "nt"))
        return True
    except OSError as exc:
        log.debug("인벤토리 수집을 시작하지 못했습니다: %s", exc)
        return False


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m syncnote.inventory", description="실기기 인벤토리")
    ap.add_argument("--collect", action="store_true", help="모아서 상태 폴더에 저장(녹화·중계 중이면 안 함)")
    ap.add_argument("--print", action="store_true", help="마지막 수집본 출력")
    ap.add_argument("--os", action="store_true", help="Windows 버전과 지원 여부만")
    args = ap.parse_args(argv)
    if args.os:
        v = windows_version()
        if v is None:
            print("Windows 아님")
            return 0
        print(f"{v.line()}  ({'지원' if v.supported else '지원하지 않음 — Windows 10 이상 필요'})")
        return 0 if v.supported else 2
    if args.collect:
        d = state_dir()
        try:
            live = _live_capture()
            if live:
                print(f"녹화/중계 중이라 인벤토리를 모으지 않습니다({live}).")
                return 3
            inv = collect(heavy=True)
            print(f"저장: {save(inv, d)}  ({sum(s[2] for s in inv['sections']):.0f}초)")
            return 0
        finally:
            try:
                (d / "collecting").unlink(missing_ok=True)
            except OSError:
                pass
    inv = load_latest()
    if inv is None:
        print("수집본 없음 — `python -m syncnote.inventory --collect`")
        return 1
    print(render(inv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
