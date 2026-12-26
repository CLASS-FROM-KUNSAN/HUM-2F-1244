"""GitHub CLI(gh) 복구 — winget 없이(관리자 불필요) 공식 릴리스 zip 으로.

Windows 10 1607 LTSB(빌드 14393) 같은 PC 에는 winget(앱 설치 관리자)이 없어 setup.bat 의
`winget install GitHub.cli` 가 '없음' 으로 끝났습니다(사용자 결정 2026-12-26: 14393 반드시 지원).
git_fetch(MinGit)와 같은 틀로:

  0) 이미 있으면 끝(PATH·data_dir/tools/gh·레포 tools/gh).
  1) 공식 릴리스(api.github.com/repos/cli/cli/releases/latest)의 이 기기 종류 zip
     (gh_<버전>_windows_<amd64|arm64|386>.zip)을 받아, 같은 릴리스의 checksums.txt 의 SHA-256 과
     맞는지 확인 → data_dir/tools/gh 에 풂(바깥을 가리키는 경로 거부, 실패하면 쓰던 것으로 되돌림).
  2) winget(있으면).

gh 는 토큰을 저장하지 않은 PC 에서 이슈를 올리는 길입니다(incidents.GhTransport).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

from . import git_fetch

API_LATEST = "https://api.github.com/repos/cli/cli/releases/latest"
WINGET_ARGS = ["install", "--id", "GitHub.cli", "-e", "--silent",
               "--accept-package-agreements", "--accept-source-agreements"]


def _say(msg: str) -> None:
    print(msg, flush=True)


def _arch() -> str:
    raw = (os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or "").upper()
    return {"AMD64": "amd64", "ARM64": "arm64", "X86": "386"}.get(raw, "amd64")


def _api_json(url: str = API_LATEST, timeout: float = 60) -> dict:
    if not url.startswith("https://api.github.com/"):
        raise OSError(f"허용 밖 주소: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": git_fetch.USER_AGENT,
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — 고정 https 주소
        return json.loads(r.read().decode("utf-8"))


def _text(url: str, opener: Callable = git_fetch._open) -> str:
    with opener(url) as r:
        return r.read().decode("utf-8", "replace")


def candidates(*, root: Path | None = None, data_dir: Path | None = None) -> list[Path]:
    root = root or git_fetch.repo_root()
    out = []
    if data_dir is not None:
        out.append(Path(data_dir) / "tools" / "gh" / "bin" / "gh.exe")
    out.append(root / "tools" / "gh" / "bin" / "gh.exe")
    return out


def find_gh(*, root: Path | None = None, data_dir: Path | None = None,
            which: Callable = shutil.which) -> str | None:
    found = which("gh")
    if found:
        return found
    return next((str(p) for p in candidates(root=root, data_dir=data_dir) if p.is_file()), None)


def pick_asset(release: dict, arch: str) -> tuple[dict, dict]:
    """(zip 자산, checksums 자산). 없으면 예외."""
    assets = release.get("assets") or []
    want = f"_windows_{arch}.zip"
    z = next((a for a in assets if str(a.get("name", "")).endswith(want)), None)
    c = next((a for a in assets if str(a.get("name", "")).endswith("_checksums.txt")), None)
    if z is None or c is None:
        raise OSError(f"릴리스에 {want} 또는 checksums.txt 가 없습니다")
    return z, c


def sha_for(checksums: str, name: str) -> str:
    for line in checksums.splitlines():
        bits = line.split()
        if len(bits) >= 2 and bits[-1].lstrip("*") == name and len(bits[0]) == 64:
            return bits[0].lower()
    raise OSError(f"checksums.txt 에 {name} 이 없습니다")


def extract(zip_path: Path, into: Path) -> Path:
    into.mkdir(parents=True, exist_ok=True)
    base = into.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for m in z.namelist():
            t = (base / m).resolve()
            if t != base and base not in t.parents:
                raise OSError(f"압축 안 경로가 바깥을 가리킴: {m}")
        z.extractall(base)
    hits = sorted(base.glob("**/bin/gh.exe")) or sorted(base.glob("**/gh.exe"))
    if not hits:
        raise OSError("압축 안에 gh.exe 가 없습니다")
    return hits[0]


def install_zip(tools: Path, *, api: Callable = _api_json, opener: Callable = git_fetch._open,
                run: Callable = subprocess.run, arch: str | None = None,
                say: Callable[[str], None] = _say) -> str:
    rel = api()
    z, c = pick_asset(rel, arch or _arch())
    sha = sha_for(_text(c["browser_download_url"], opener), z["name"])
    work = tools / ".gh-install"
    shutil.rmtree(work, ignore_errors=True)
    try:
        say(f"GitHub CLI({z['name']})를 공식 릴리스에서 받습니다(약 15MB, 관리자 불필요)...")
        zp = git_fetch.download(work / z["name"], opener=opener, url=z["browser_download_url"],
                                sha256=sha, size=int(z.get("size") or 0))
        exe = extract(zp, work / "new")
        p = run([str(exe), "--version"], capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60)
        if p.returncode != 0:
            raise OSError("받은 gh.exe 가 실행되지 않습니다")
        gh_root = exe.parent.parent                # <root>\bin\gh.exe -> <root>
        git_fetch.swap_in(gh_root, tools / "gh")
        return str(tools / "gh" / "bin" / "gh.exe")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def install(tools: Path | None = None, *, root: Path | None = None, data_dir: Path | None = None,
            platform: str = sys.platform, which: Callable = shutil.which, run: Callable = subprocess.run,
            api: Callable = _api_json, opener: Callable = git_fetch._open,
            say: Callable[[str], None] = _say) -> tuple[str | None, list[tuple[str, str]]]:
    tried: list[tuple[str, str]] = []
    found = find_gh(root=root, data_dir=data_dir, which=which)
    if found:
        return found, [("찾기", f"있음: {found}")]
    tried.append(("찾기", "없음"))
    if platform != "win32":
        tried.append(("설치", "이 OS 는 패키지 관리자로 설치하세요(https://cli.github.com)"))
        return None, tried
    root = root or git_fetch.repo_root()
    tools = Path(tools) if tools is not None else (Path(data_dir) / "tools" if data_dir else root / "tools")
    try:
        exe = install_zip(tools, api=api, opener=opener, run=run, say=say)
        tried.append(("공식 zip", f"설치됨: {exe}"))
        return exe, tried
    except Exception as exc:  # noqa: BLE001 — 다음 수단으로
        tried.append(("공식 zip", str(exc) or type(exc).__name__))
    winget = which("winget")
    if not winget:
        tried.append(("winget", "winget 이 없음"))
        return None, tried
    say("winget 으로 GitHub CLI 를 설치합니다(둘째 수단)...")
    try:
        p = run([winget, *WINGET_ARGS], capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=900)
        tried.append(("winget", f"종료 코드 {p.returncode}"))
    except (OSError, subprocess.SubprocessError) as exc:
        tried.append(("winget", f"실행 실패: {exc}"))
    return find_gh(root=root, data_dir=data_dir, which=which), tried


def on_path(*, data_dir: Path | None = None, root: Path | None = None,
            which: Callable = shutil.which, env: dict | None = None) -> str | None:
    """받아 둔 gh 를 이 프로세스 PATH 앞에(다운로드 안 함). 시스템 gh 가 있으면 아무것도 안 함."""
    environ = os.environ if env is None else env
    if which("gh"):
        return which("gh")
    found = next((p for p in candidates(root=root, data_dir=data_dir) if p.is_file()), None)
    if found is None:
        return None
    d = str(found.parent)
    if d.lower() not in environ.get("PATH", "").lower():
        environ["PATH"] = d + os.pathsep + environ.get("PATH", "")
    return str(found)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="GitHub CLI(gh) 복구 — winget 없이 공식 zip")
    ap.add_argument("--dest", help="tools 폴더(기본: 데이터 폴더의 tools)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    data_dir = None
    if not a.dest:
        try:
            from .config import load
            data_dir = Path(load(lenient=True).data_dir)
        except Exception:  # noqa: BLE001
            data_dir = None
    exe, tried = install(Path(a.dest) if a.dest else None, data_dir=data_dir)
    for step, what in tried:
        _say(f"  - {step}: {what}")
    _say(f"gh: {exe}" if exe else "GitHub CLI 를 설치하지 못했습니다. 위 이유를 보세요.")
    return 0 if exe else 1


if __name__ == "__main__":
    raise SystemExit(main())
