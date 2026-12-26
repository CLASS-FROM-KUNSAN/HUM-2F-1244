"""git 복구(자동 업데이트의 필수 도구). updater 가 쓰고, 손으로도 부를 수 있습니다.

    python -m syncnote.git_fetch [--dest tools]

교실 PC 는 `git pull` 로 스스로 업데이트합니다. 누가 git 프로그램을 지우면 업데이트가
멈추므로, 이때 **조용히**(관리자 권한·창 없이) 공식 MinGit(설치가 필요 없는 git-for-windows
배포본)을 받아 두고 그걸로 대신 돌립니다. ffmpeg·SoX 와 같은 '정규화 폴백/롤백' 흐름입니다:

    0) 이미 쓸 수 있는 git(환경변수 GIT · PATH · tools\\git · winget 이 둔 곳)이 있으면 끝
    1) 없으면 공식 MinGit zip 을 직접 — 크기·SHA-256 을 대조하고, 임시 폴더에 풀어 실행이
       되는지 본 뒤 tools\\git 와 바꿔 끼웁니다(도중 실패하면 쓰던 것을 그대로 되돌리고,
       받다 만 파일·임시 폴더는 지웁니다). 주소는 https 이고 github 릴리스로 가는
       리다이렉트만 따라갑니다.

관리자 권한이 필요 없게 '쓸 수 있는 폴더'(기본은 데이터 폴더의 tools)에 둡니다 — 교실 PC 의
로그온 작업은 권한이 낮아(Limited) Program Files 에 못 쓰기 때문입니다. Windows 가 아니면
설치하지 않고 설치 명령을 알려 줍니다(apt/brew).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import netssl

# 핀: git-for-windows v2.56.1.windows.2 의 MinGit 64비트 zip(설치 불필요).
# 값은 GitHub 릴리스 자산의 digest(sha256)·size 를 그대로 옮긴 것(2026-12-01).
GIT_VERSION = "2.56.1.2"
GIT_URL = ("https://github.com/git-for-windows/git/releases/download/"
           "v2.56.1.windows.2/MinGit-2.56.1.2-64-bit.zip")
GIT_SHA256 = "e9a9cad9be796c049d2bf709aadb728d85615011675b8e0c67548bda66f30d28"
GIT_SIZE = 52_686_313
# 핀된 MinGit zip 이 사라지거나(404) 해시가 바뀌면 단일 소스라 복구가 막힙니다. 그때를 위한
# 둘째 소스(관리자 권한 있는 맥락에서만 쓸 수 있음 — Limited 작업에선 실패해도 그냥 넘어감).
WINGET_ID = "Git.Git"
# --force: 레지스트리 고아 상태(폴더 삭제됐지만 설치됨 기록 남음)에서 winget 이 재설치를
# 거부하는 걸 뚫는다. winget 1.4+ 전용, 구버전은 무시(해 없음). ffmpeg_fetch 와 같은 패턴.
WINGET_ARGS = ["install", "--id", WINGET_ID, "-e", "--silent",
               "--accept-package-agreements", "--accept-source-agreements", "--force"]
USER_AGENT = "syncnote-setup (git recovery)"
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

LINUX_HINT = "sudo apt install git"
MAC_HINT = "brew install git  (또는 xcode-select --install)"


def _say(msg: str) -> None:
    print(msg, flush=True)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# 찾기
# ---------------------------------------------------------------------------
def candidates(*, root: Path | None = None, data_dir: Path | None = None,
               env: dict | None = None,
               which: Callable[[str], str | None] = shutil.which) -> list[Path]:
    env = os.environ if env is None else env
    out: list[Path] = []
    if env.get("GIT"):
        out.append(Path(env["GIT"]))
    w = which("git")
    if w:
        out.append(Path(w))
    root = root or repo_root()
    for base in (root, data_dir):
        if base is not None:
            gdir = Path(base) / "tools" / "git"
            out += sorted(gdir.glob("**/cmd/git.exe"))
            out += sorted(gdir.glob("**/git.exe"))
    local = env.get("LOCALAPPDATA")
    if local:
        wg = Path(local) / "Microsoft" / "WinGet"
        out.append(wg / "Links" / "git.exe")
        out += sorted((wg / "Packages").glob("Git.Git*/**/cmd/git.exe"))
    seen, uniq = set(), []
    for p in out:
        if str(p) not in seen:
            seen.add(str(p))
            uniq.append(p)
    return uniq


def works(path: Path | str, *, run: Callable = subprocess.run) -> bool:
    """실행해서 git 이 맞는지(버전 줄)."""
    try:
        p = run([str(path), "--version"], capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=30, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return False
    return p.returncode == 0 and "git version" in ((p.stdout or "") + (p.stderr or "")).lower()


def find_git(*, root: Path | None = None, data_dir: Path | None = None,
             run: Callable = subprocess.run, which: Callable = shutil.which,
             env: dict | None = None, check: bool = True) -> str | None:
    """쓸 수 있는 git. 없으면 None. check=False 면 파일이 있는지만 봅니다(빠름)."""
    for p in candidates(root=root, data_dir=data_dir, env=env, which=which):
        if Path(p).exists() and (not check or works(p, run=run)):
            return str(p)
    return None


# ---------------------------------------------------------------------------
# 설치(조용한 MinGit zip)
# ---------------------------------------------------------------------------
@dataclass
class Result:
    ok: bool
    git: str = ""
    tried: list[tuple[str, str]] = field(default_factory=list)   # (단계, 결과·이유)


class _GuardRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_host(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def host_ok(url: str) -> bool:
    from urllib.parse import urlsplit

    u = urlsplit(str(url))
    host = (u.hostname or "").lower()
    return u.scheme == "https" and (
        host == "github.com" or host.endswith(".githubusercontent.com"))


def _check_host(url: str) -> None:
    if not host_ok(url):
        raise OSError(f"허용 밖 주소로 가려 함: {str(url).split('?')[0]}")


def _open(url: str, timeout: float = 120):
    _check_host(url)
    fetch = netssl.build_opener(_GuardRedirect).open   # 네트워크 열기(파일 open 이 아님)
    return fetch(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout)


def download(dest: Path, *, opener: Callable = _open, url: str | None = None,
             sha256: str | None = None, size: int | None = None) -> Path:
    """dest 로 받고 크기·SHA-256 확인. 다르면 지우고 예외(받다 만 .part 도 지움)."""
    url = url or GIT_URL
    sha256 = sha256 or GIT_SHA256
    size = GIT_SIZE if size is None else size
    part = dest.with_suffix(dest.suffix + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    n = 0
    try:
        with opener(url) as resp, part.open("wb") as fh:
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                fh.write(chunk)
                h.update(chunk)
                n += len(chunk)
        if size and n != size:
            raise OSError(f"크기가 다릅니다(받음 {n} / 예상 {size}) — 웹 페이지가 왔거나 끊겼습니다")
        if h.hexdigest() != sha256:
            raise OSError(f"SHA-256 이 다릅니다(받음 {h.hexdigest()[:16]}…) — 쓰지 않습니다")
        part.replace(dest)
        return dest
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def extract(zip_path: Path, into: Path) -> Path:
    """zip 을 풀고 git.exe 경로(cmd\\git.exe 우선). 바깥을 가리키는 경로가 있으면 거부."""
    into.mkdir(parents=True, exist_ok=True)
    base = into.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for m in z.namelist():
            t = (base / m).resolve()
            if t != base and base not in t.parents:
                raise OSError(f"압축 안 경로가 바깥을 가리킴: {m}")
        z.extractall(base)
    hits = sorted(base.glob("**/cmd/git.exe")) or sorted(base.glob("**/git.exe"))
    if not hits:
        raise OSError("압축 안에 git.exe 가 없습니다")
    return hits[0]


def swap_in(new_dir: Path, dest: Path) -> None:
    """dest 를 new_dir 로 바꿉니다. 도중에 실패하면 쓰던 것을 되돌립니다(정규화 롤백)."""
    old = dest.with_name(dest.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    had = dest.exists()
    if had:
        dest.replace(old)
    try:
        shutil.move(str(new_dir), str(dest))
    except OSError:
        shutil.rmtree(dest, ignore_errors=True)
        if had:
            old.replace(dest)                       # 롤백
        raise
    shutil.rmtree(old, ignore_errors=True)


def install_zip(tools: Path, *, opener: Callable = _open, run: Callable = subprocess.run,
                say: Callable[[str], None] = _say) -> str:
    """공식 MinGit zip → 확인 → tools\\git. 성공하면 git.exe 경로.

    MinGit zip 은 최상위에 cmd\\git.exe 를 바로 담고 있어, 풀어서 '그 git 루트'(cmd 의 부모)를
    tools\\git 와 바꿔 끼웁니다 — 결과는 tools\\git\\cmd\\git.exe.
    """
    work = tools / ".git-install"
    shutil.rmtree(work, ignore_errors=True)
    try:
        say(f"git(MinGit {GIT_VERSION})을 git-for-windows 에서 받습니다(약 50MB)...")
        z = download(work / "mingit.zip", opener=opener)
        exe = extract(z, work / "new")
        if not works(exe, run=run):
            raise OSError("받은 git.exe 가 실행되지 않습니다")
        git_root = exe.parent.parent              # <root>\cmd\git.exe -> <root>
        swap_in(git_root, tools / "git")
        got = tools / "git" / "cmd" / "git.exe"
        return str(got if got.exists() else next((tools / "git").glob("**/git.exe")))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def install(tools: Path | None = None, *, platform: str = sys.platform,
            root: Path | None = None, data_dir: Path | None = None,
            run: Callable = subprocess.run, which: Callable = shutil.which,
            opener: Callable = _open, env: dict | None = None,
            say: Callable[[str], None] = _say) -> Result:
    """git 을 찾고, 없으면 조용히 MinGit 으로 복구. tools 기본은 쓸 수 있는 폴더.

    tools 를 주면 거기에, 아니면 data_dir/tools(쓰기 가능, 조용) → 없으면 레포 tools 순.
    """
    root = root or repo_root()
    if tools is not None:
        tools = Path(tools)
    elif data_dir is not None:
        tools = Path(data_dir) / "tools"
    else:
        tools = root / "tools"
    r = Result(False)
    found = find_git(root=root, data_dir=data_dir, run=run, which=which, env=env)
    if found:
        r.ok, r.git = True, found
        r.tried.append(("찾기", f"있음: {found}"))
        return r
    r.tried.append(("찾기", "없음"))
    if platform != "win32":
        hint = MAC_HINT if platform == "darwin" else LINUX_HINT
        r.tried.append(("설치", f"이 OS 는 직접 설치하세요: {hint}"))
        return r
    # 1순위: 조용한 MinGit zip(관리자 불필요, data_dir 에). 핀 자산 404·해시 드리프트 등으로
    # 실패하면 2순위로 winget(둘째 소스)을 시도합니다.
    try:
        r.git = install_zip(tools, opener=opener, run=run, say=say)
        r.ok = True
        r.tried.append(("MinGit zip", f"설치됨: {r.git}"))
        return r
    except Exception as exc:                        # noqa: BLE001 — 복구 실패도 호출부를 안 세움
        r.tried.append(("MinGit zip", str(exc) or type(exc).__name__))
    why = winget_install(which=which, run=run, say=say)
    found = find_git(root=root, data_dir=data_dir, run=run, which=which, env=env)
    if found:
        r.ok, r.git = True, found
        r.tried.append(("winget", "설치됨"))
    else:
        r.tried.append(("winget", why or "설치했다는데 찾지 못함"))
    return r


def winget_install(*, which: Callable = shutil.which, run: Callable = subprocess.run,
                   say: Callable[[str], None] = _say) -> str:
    """winget 으로 git 설치(둘째 소스). 실패 이유를 돌려줌(성공은 다시 찾아서 판정).

    winget 의 git 은 시스템 설치라 관리자 권한이 필요할 수 있습니다 — 권한 없는(Limited)
    맥락이면 실패하지만, 그건 그냥 넘어가고(복구는 호출부를 안 세움) MinGit 이 1순위입니다.
    """
    exe = which("winget")
    if not exe:
        return "winget 이 없음"
    say("winget 으로 git 을 설치합니다(둘째 소스)...")
    try:
        p = run([exe, *WINGET_ARGS], capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=900)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"winget 실행 실패: {exc}"
    return "" if p.returncode == 0 else f"winget 종료 코드 {p.returncode}"


def on_path(*, data_dir: Path | None = None, root: Path | None = None,
            which: Callable = shutil.which, env: dict | None = None) -> str | None:
    """이미 있는 git(시스템 또는 받아 둔 번들)을 이 프로세스 PATH 에 올립니다(다운로드 안 함).

    git 이 지워진 뒤 updater 가 data_dir/tools/git 에 MinGit 을 받아 두면, 이 프로세스의
    bare 'git' 호출(remote_ops·incidents·doctor·release_sources)도 그걸 찾게 PATH 앞에
    붙입니다. PATH 로 git 이 이미 잡히면 아무것도 안 합니다. 멱등.
    """
    environ = os.environ if env is None else env
    sys_git = which("git")
    if sys_git:
        return sys_git                              # 시스템/PATH git 이 이미 있음
    found = find_git(root=root, data_dir=data_dir, which=which, env=env, check=False)
    if not found:
        return None
    gdir = str(Path(found).parent)
    cur = environ.get("PATH", "")
    if gdir.lower() not in cur.lower():
        environ["PATH"] = gdir + os.pathsep + cur
    return found


def ensure_git(*, data_dir: Path | None = None, root: Path | None = None,
               platform: str = sys.platform, run: Callable = subprocess.run,
               which: Callable = shutil.which, opener: Callable = _open,
               env: dict | None = None, say: Callable[[str], None] = _say) -> str | None:
    """쓸 수 있는 git 경로. 없으면 조용히 복구해서 돌려줍니다(실패하면 None)."""
    r = install(None, platform=platform, root=root, data_dir=data_dir, run=run,
                which=which, opener=opener, env=env, say=say)
    return r.git if r.ok else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="git 복구(자동 업데이트의 필수 도구)")
    ap.add_argument("--dest", help="tools 폴더(기본: 레포의 tools)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    r = install(Path(a.dest) if a.dest else None)
    for step, what in r.tried:
        _say(f"  - {step}: {what}")
    _say(f"git: {r.git}" if r.ok else "git 을 복구하지 못했습니다. 위 이유를 보세요.")
    return 0 if r.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
