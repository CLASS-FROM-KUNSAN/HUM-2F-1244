"""Tailscale 복구 설치 — 수단을 정해진 순서로 시도하고, 다 안 되면 저장소에 내장한 설치기를 씁니다.

실시간 송출(stream)은 Tailscale 이 있어야 링크를 엽니다. 강의실 PC 에서 Tailscale 이 지워졌거나
winget 이 없거나 망이 막혀도 되살릴 수 있게, VeraCrypt(vault.install_veracrypt)와 같은 틀로:

  0) 이미 있으면 아무것도 안 함(tailnet.find_exe).  프로세스당 한 번만 시도.
  1) PC 에 미리 둔 설치 파일: env SYNCNOTE_TAILSCALE_INSTALLER_PATH, 없으면 tools/tailscale/*
  2) 공식 배포(https://pkgs.tailscale.com/stable/?mode=json 으로 최신 이름을 받음) —
     이 기기 종류에 맞는 것: Windows = MSIs[amd64|arm64|x86], 안 되면 작은 설치기 Exes[0]
     (setup-full 363MB 는 받지 않음) / macOS = .pkg / Linux = 공식 install.sh(배포판을 스스로 골라
     pkgs 페이지의 배포판별 명령과 같은 일을 함), 안 되면 정적 tarball.
     받은 파일은 서버의 <파일>.sha256 과 맞아야 하고, Windows·macOS 는 서명자(Tailscale Inc.)도 확인.
  3) winget (Windows)
  4) 저장소 내장 설치기: vendor/tailscale/ (조각 <이름>.001.. 도 됨) — SHA256SUMS 에 고정한 해시 + 서명.

설치 성공은 명령의 종료 코드가 아니라 **설치 뒤 tailscale 실행 파일이 실제로 보이는가**로 판정합니다.
녹화 경로에서는 부르지 않습니다(설치는 UAC·수 분이 걸림) — setup·doctor·stream 스크립트 전용.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ..logging_setup import get as get_logger

log = get_logger("stream.ts_install")

PKGS = "https://pkgs.tailscale.com/stable/"
INSTALL_SH = "https://tailscale.com/install.sh"
SIGNER = "Tailscale Inc."
WINGET_ID = "Tailscale.Tailscale"
ENV_PATH = "SYNCNOTE_TAILSCALE_INSTALLER_PATH"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_install_tried = False


@dataclass
class Attempt:
    method: str
    ok: bool
    detail: str = ""


@dataclass
class InstallResult:
    ok: bool
    method: str
    exe: str | None = None
    attempts: list[Attempt] = field(default_factory=list)

    def summary(self) -> str:
        steps = " → ".join(f"{a.method}:{'O' if a.ok else 'X'}" for a in self.attempts) or "-"
        return f"{'설치됨' if self.ok else '설치 못 함'} ({self.method}) [{steps}]"


# ---------------------------------------------------------------------------
# 기기 종류
# ---------------------------------------------------------------------------
def normalize_arch(raw: str, system: str) -> str:
    m = (raw or "").strip().lower()
    if m in ("amd64", "x86_64", "x64"):
        return "amd64"
    if m in ("arm64", "aarch64"):
        return "arm64"
    if m in ("x86", "i386", "i486", "i586", "i686", "386"):
        return "x86" if system == "Windows" else "386"
    if m.startswith("armv") or m == "arm":
        return "arm"
    return m


def detect_arch(system: str) -> str:
    if system == "Windows":
        # 32비트 Python 이 64비트 Windows 에서 돌면 PROCESSOR_ARCHITECTURE 는 x86 — 실제 기기는 W6432 에
        raw = os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") \
            or platform.machine()
    else:
        raw = platform.machine()
    return normalize_arch(raw, system)


_EXTS = {"Windows": (".msi", ".exe"), "Darwin": (".pkg",), "Linux": (".tgz",)}


# ---------------------------------------------------------------------------
# 실제 동작(테스트에서는 바꿔 끼움)
# ---------------------------------------------------------------------------
def _find() -> str | None:
    from .tailnet import TailscaleError, find_exe
    try:
        return find_exe()
    except TailscaleError:
        return None


def _which(name: str) -> str | None:
    return shutil.which(name)


def _fetch_json(url: str, timeout: int) -> dict:
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "syncnote"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — 고정한 https 주소
        return json.loads(r.read().decode("utf-8"))


def _fetch_text(url: str, timeout: int) -> str:
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "syncnote"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        return r.read().decode("utf-8", "replace")


def _download(url: str, dest: Path, timeout: int) -> bool:
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "syncnote"})
        with urllib.request.urlopen(req, timeout=timeout) as r, Path(dest).open("wb") as f:  # noqa: S310
            shutil.copyfileobj(r, f, 1 << 20)
    except Exception as exc:  # noqa: BLE001 — 망 차단·지연: 다음 수단으로
        log.warning("내려받지 못했습니다(%s): %s", url, exc)
        Path(dest).unlink(missing_ok=True)
        return False
    return Path(dest).exists() and Path(dest).stat().st_size > 0


def _verify(path: Path, signer: str) -> bool:
    """서명자 확인. Windows = Authenticode, macOS .pkg = pkgutil. tarball 은 서명이 없어 해시만."""
    path = Path(path)
    if path.suffix.lower() in (".msi", ".exe"):
        if os.name != "nt":
            return False
        from ..vault import _signed_by
        return _signed_by(path, signer)
    if path.suffix.lower() == ".pkg":
        try:
            r = subprocess.run(["pkgutil", "--check-signature", str(path)], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return r.returncode == 0 and signer in (r.stdout or "")
    return True


def _is_admin() -> bool:
    if os.name == "nt":
        from ..vault import is_admin
        return is_admin()
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _run(cmd: list[str], timeout: int) -> int:
    """설치 명령. Windows 에서 관리자가 아니면 UAC(RunAs)로 한 번 올려 끝날 때까지 기다림(winget 은 스스로)."""
    if os.name == "nt" and Path(cmd[0]).stem.lower() != "winget" and not _is_admin():
        arglist = ",".join("'" + str(a).replace("'", "''") + "'" for a in cmd[1:])
        ps = (f"$p = Start-Process -FilePath '{str(cmd[0]).replace(chr(39), chr(39) * 2)}' "
              f"-ArgumentList {arglist} -Verb RunAs -Wait -PassThru; exit $p.ExitCode")
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps]
    log.info("실행: %s", subprocess.list2cmdline([str(c) for c in cmd]))
    try:
        return subprocess.run([str(c) for c in cmd], timeout=timeout,
                              creationflags=_NO_WINDOW if os.name == "nt" else 0).returncode
    except subprocess.TimeoutExpired:
        log.warning("설치가 %d초 안에 끝나지 않았습니다", timeout)
        return -1
    except OSError as exc:
        log.warning("설치 명령을 실행하지 못했습니다: %s", exc)
        return -1


def _sudo_ok() -> bool:
    """암호 없이 sudo 가 되는가(묻는 sudo 로 멈추지 않게)."""
    try:
        return subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---------------------------------------------------------------------------
# 파일 위치
# ---------------------------------------------------------------------------
def _repo() -> Path:
    return Path(__file__).resolve().parents[3]


def local_dir() -> Path:
    return _repo() / "tools" / "tailscale"           # .gitignore — PC 마다 미리 둔 파일


def vendor_dir() -> Path:
    return _repo() / "vendor" / "tailscale"          # 저장소에 넣어 둔 마지막 수단


def read_sums(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        bits = line.split()
        if len(bits) >= 2 and len(bits[0]) == 64:
            out[bits[-1].lstrip("*")] = bits[0].lower()
    return out


def assemble_bytes(d: Path, name: str) -> bytes | None:
    """vendor 안의 파일 하나(통째, 또는 <이름>.001.. 조각)를 바이트로."""
    whole = Path(d) / name
    if whole.is_file():
        return whole.read_bytes()
    parts = sorted(p for p in Path(d).glob(f"{name}.[0-9][0-9][0-9]") if p.is_file())
    return b"".join(p.read_bytes() for p in parts) if parts else None


def _find_7z() -> str | None:
    """PC 에 설치된 7-Zip(py7zr 가 없을 때의 대안)."""
    for n in ("7z", "7za"):
        if found := shutil.which(n):
            return found
    for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMW6432"),
                 os.environ.get("PROGRAMFILES(X86)")):
        if base and (p := Path(base) / "7-Zip" / "7z.exe").is_file():
            return str(p)
    return None


def extract_7z(archive: Path, password: str, member: str, dest_dir: Path) -> Path | None:
    """암호 7z 에서 member 하나를 꺼냅니다. py7zr(requirements) 먼저, 없거나 실패하면 PC 의 7-Zip."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / member
    try:
        import py7zr
        with py7zr.SevenZipFile(archive, "r", password=password) as z:
            z.extract(path=dest_dir, targets=[member])
        if out.is_file():
            return out
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001 — 암호 불일치·손상: 7-Zip 으로 한 번 더, 그래도 안 되면 포기
        log.warning("내장 설치기 압축을 풀지 못했습니다(py7zr): %s", exc)
    exe = _find_7z()
    if exe:
        try:
            subprocess.run([exe, "x", "-y", f"-p{password}", f"-o{dest_dir}", str(archive), member],
                           capture_output=True, timeout=300, creationflags=_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("내장 설치기 압축을 풀지 못했습니다(7-Zip): %s", exc)
    return out if out.is_file() else None


_ARCH_TOKENS = ("amd64", "arm64", "x86", "386", "arm")
_LOCK_TAG = b"syncnote/vendor-lock/v1|"
_LOCK_ROUNDS = 200_000


def normalize_name_rule(name: str) -> str:
    """파일 이름 규칙을 정규화: 'Tailscale_Setup-1.106.6-AMD64.MSI' -> 'tailscale|setup|1.106.6|amd64|msi'.

    소문자·구분자(_→-) 통일 뒤 (낱말들, 버전, 기기 종류, 확장자) 로 나눕니다. 없는 칸은 '-'."""
    import re

    base = Path(str(name).strip().lower()).name.replace("_", "-")
    stem, _, ext = base.rpartition(".")
    toks = [t for t in stem.split("-") if t]
    ver = next((t for t in toks if re.fullmatch(r"\d+(?:\.\d+)+", t)), "-")
    arch = next((t for t in toks if t in _ARCH_TOKENS), "-")
    words = [t for t in toks if t not in (ver, arch)]
    return "|".join([*words, ver, arch, ext or "-"])


def archive_password(name: str, sha: str) -> str:
    """저장소 내장 7z 의 암호 — 설치기 해시와 파일 이름 규칙을 함께 정규화해 만든 값.

    해시만으로는 열리지 않습니다(사용자 결정: 단순 해시 암호 금지). PBKDF2-HMAC-SHA512(해시,
    프로그램 고유 태그 + 정규화한 이름 규칙, 20만 회) → base64url 86자. 이 프로그램은 같은 계산으로
    엽니다. 가리기이지 비밀은 아닙니다 — 규칙이 이 코드에 있으므로 코드를 읽는 사람은 만들 수 있습니다.
    """
    import base64
    import hashlib

    raw = hashlib.pbkdf2_hmac("sha512", sha.strip().lower().encode("ascii"),
                              _LOCK_TAG + normalize_name_rule(name).encode("utf-8"), _LOCK_ROUNDS)
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _embedded_order(sums: dict[str, str], arch: str) -> list[tuple[str, str]]:
    """내장 설치기 시도 순서: 이 기기 종류의 MSI(오프라인으로 설치됨) → exe(설치 중 MSI 를 받음).
    다른 기기 종류의 MSI 는 뺍니다(arm64 PC 에 amd64 MSI 를 돌리지 않음)."""
    def arch_of(name: str) -> str:
        return normalize_name_rule(name).split("|")[-2]

    items = [(n, s) for n, s in sums.items()
             if not (n.lower().endswith(".msi") and arch_of(n) not in ("-", arch))]
    return sorted(items, key=lambda kv: (not kv[0].lower().endswith(".msi"), kv[0]))


def embedded_payload(d: Path, name: str, sha: str, work: Path) -> Path | None:
    """저장소 내장 설치기를 work 에 꺼내 경로를 돌려줍니다. 해시가 SHA256SUMS 와 다르면 None.

    저장소에는 설치기를 그대로 두지 않고, archive_password(해시 + 파일 이름 규칙)로 잠근 7z 를
    조각(<이름>.7z.001..)으로 둡니다 — 이 프로그램이 같은 규칙으로 암호를 만들어 스스로 엽니다. 7z 분할 조각은
    아카이브를 그대로 자른 것이라 순서대로 이으면 원래 .7z 가 됩니다. (예전 방식: 설치기 통째·조각도 읽음)
    """
    work = Path(work)
    data = assemble_bytes(d, name)
    if data is not None:
        out = work / name
        out.write_bytes(data)
    else:
        arc = assemble_bytes(d, f"{Path(name).stem}.7z")
        if arc is None:
            return None
        a = work / f"{Path(name).stem}.7z"
        a.write_bytes(arc)
        out = extract_7z(a, archive_password(name, sha), name, work / "unpacked")
        a.unlink(missing_ok=True)
        if out is None:
            log.error("내장 설치기 %s 를 열지 못했습니다(잠금 규칙이 맞지 않거나 손상)", name)
            return None
    if _sha256_file(out) != sha:
        log.error("내장 설치기 %s 의 해시가 SHA256SUMS 와 다릅니다 — 실행하지 않습니다", name)
        out.unlink(missing_ok=True)
        return None
    return out


def _sha256_bytes(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    from ..vault import _sha256
    return _sha256(path)


# ---------------------------------------------------------------------------
# 설치
# ---------------------------------------------------------------------------
def _cmd_for(path: Path, *, root: bool) -> list[str]:
    s = path.suffix.lower()
    if s == ".msi":
        return ["msiexec", "/i", str(path), "/quiet", "/norestart"]
    if s == ".exe":
        return [str(path), "/quiet", "/norestart"]
    if s == ".pkg":
        return (["installer"] if root else ["sudo", "-n", "installer"]) + ["-pkg", str(path), "-target", "/"]
    raise ValueError(path)


def reset_install_attempt() -> None:
    global _install_tried
    _install_tried = False


def install_tailscale(*, system: str | None = None, arch: str | None = None,
                      as_root: bool | None = None, sudo_ok: bool | None = None,
                      timeout: int = 900, find=_find, fetch_json=_fetch_json,
                      fetch_text=_fetch_text, download=_download, verify=_verify,
                      run=_run, catalog=None, os_release: dict | None = None) -> InstallResult:
    from . import ts_catalog

    if catalog is None:
        catalog = ts_catalog.load
    global _install_tried
    exe = find()
    if exe:
        return InstallResult(True, "already", exe)
    if _install_tried:
        return InstallResult(False, "skipped")
    _install_tried = True

    system = system or platform.system()
    arch = arch or detect_arch(system)
    if as_root is None:
        as_root = _is_admin()
    attempts: list[Attempt] = []
    exts = _EXTS.get(system, ())

    def done(method: str) -> InstallResult | None:
        found = find()
        attempts[-1].ok = bool(found)
        return InstallResult(True, method, found, attempts) if found else None

    def need_root() -> bool:
        """Linux·macOS 의 시스템 설치는 root 가 필요. 암호를 묻는 sudo 로 멈추지 않게 미리 봄."""
        nonlocal sudo_ok
        if system == "Windows" or as_root:
            return True
        if sudo_ok is None:
            sudo_ok = _sudo_ok()
        return bool(sudo_ok)

    def install_file(method: str, path: Path) -> InstallResult | None:
        attempts.append(Attempt(method, False, path.name))
        if not need_root():
            attempts[-1].detail += " (root·암호 없는 sudo 없음)"
            return None
        if path.suffix.lower() == ".tgz":
            return _install_tarball(path, method)
        if not verify(path, SIGNER):
            attempts[-1].detail += " (서명 확인 실패)"
            return None
        code = run(_cmd_for(path, root=bool(as_root)), timeout)
        attempts[-1].detail += f" (종료 {code})"
        return done(method)

    def _install_tarball(path: Path, method: str) -> InstallResult | None:
        import tarfile
        out = path.parent / "x"
        with tarfile.open(path) as tf:
            for m in tf.getmembers():
                if m.isfile() and Path(m.name).name in ("tailscale", "tailscaled"):
                    m.name = Path(m.name).name            # 경로 조작 방지 — 이름만
                    tf.extract(m, out)
        pre = [] if as_root else ["sudo", "-n"]
        for b in ("tailscale", "tailscaled"):
            if (out / b).exists():
                run(pre + ["install", "-m", "0755", str(out / b), "/usr/local/bin/"], timeout)
        log.warning("tarball 로 실행 파일만 깔았습니다 — tailscaled 서비스는 따로 켜야 합니다")
        return done(method)

    def distro_repo(rec, source: str) -> InstallResult | None:
        from . import ts_catalog

        attempts.append(Attempt("distro-repo", False, f"{rec.id} ({rec.family}, {source})"))
        if not need_root():
            attempts[-1].detail += " (root·암호 없는 sudo 없음)"
            return None
        key_file = list_file = ""
        if rec.family == "apt":
            key_file, list_file = str(work / "tailscale.key"), str(work / "tailscale.list")
            if not (download(rec.key_url, Path(key_file), 60) and download(rec.repo_url, Path(list_file), 60)):
                attempts[-1].detail += " (키·목록 못 받음)"
                return None
            # 목록이 가리키는 곳은 Tailscale 배포 서버뿐이어야 함
            urls = re.findall(r"https?://[^\s\]]+", Path(list_file).read_text(encoding="utf-8", errors="replace"))
            if not urls or any(not u.startswith(PKGS) for u in urls):
                attempts[-1].detail += " (목록이 다른 서버를 가리킴)"
                return None
        pre = [] if as_root else ["sudo", "-n"]
        for cmd in ts_catalog.recipe_commands(rec, key_file=key_file, list_file=list_file):
            code = run(pre + cmd, timeout)
            if code != 0 and cmd[:3] == ["dnf", "config-manager", "--add-repo"]:
                # 페이지는 dnf4 문법 — dnf5(Fedora 41+)는 addrepo --from-repofile=
                code = run(pre + ["dnf", "config-manager", "addrepo", f"--from-repofile={cmd[3]}"], timeout)
            if code != 0 and cmd[0] != "systemctl":
                attempts[-1].detail += f" ({' '.join(cmd[:3])} 종료 {code})"
                break
        return done("distro-repo")

    def official(method: str, name: str, work: Path) -> InstallResult | None:
        url = PKGS + name
        dest = work / name
        attempts.append(Attempt(method, False, name))
        try:
            want = fetch_text(url + ".sha256", 60).split()[0].lower()
        except Exception as exc:  # noqa: BLE001
            attempts[-1].detail += f" (해시 못 받음: {exc})"
            return None
        if not download(url, dest, timeout):
            attempts[-1].detail += " (내려받기 실패)"
            return None
        if _sha256_file(dest) != want:
            log.error("내려받은 %s 의 해시가 서버 값과 다릅니다 — 실행하지 않습니다", name)
            attempts[-1].detail += " (해시 불일치)"
            return None
        attempts.pop()                                   # install_file 이 같은 이름으로 다시 적음
        return install_file(method, dest)

    work = Path(tempfile.mkdtemp(prefix="ts-"))
    try:
        # 1) PC 에 미리 둔 파일
        env = os.environ.get(ENV_PATH)
        local = [Path(env)] if env else []
        if local_dir().is_dir():
            local += sorted(p for p in local_dir().iterdir() if p.suffix.lower() in exts)
        for p in local:
            if p.is_file() and (r := install_file("local", p)):
                return r

        # 2) 공식 배포 — 최신 이름은 색인에서
        index: dict = {}
        try:
            index = fetch_json(PKGS + "?mode=json", 60) or {}
        except Exception as exc:  # noqa: BLE001
            attempts.append(Attempt("official-index", False, str(exc)))
        cat = None
        if not index:
            # 색인 주소가 막히면 배포 페이지 링크로(살아 있는 페이지 → 저장소 사본)
            cat = catalog()
            index = cat.index() if cat is not None else {}
        if system == "Windows":
            msi = (index.get("MSIs") or {}).get(arch)
            if msi and (r := official("official-msi", msi, work)):
                return r
            small = [e for e in (index.get("Exes") or []) if "-full-" not in e]
            if small and (r := official("official-exe", small[0], work)):
                return r
        elif system == "Darwin":
            pkg = (index.get("MacZips") or {}).get("universal-package")
            if pkg and (r := official("official-pkg", pkg, work)):
                return r
        elif system == "Linux":
            # 2-a) 이 배포판의 공식 저장소 — 배포 페이지의 배포판별 명령을 정규화한 레시피(ts_catalog)
            cat = cat or catalog()
            osr = ts_catalog.read_os_release() if os_release is None else os_release
            rec = None
            if cat is not None:
                rec = next((x for t in ts_catalog.linux_targets(osr) if (x := cat.recipe(t))), None)
            if rec is not None and (r := distro_repo(rec, cat.source)):
                return r
            attempts.append(Attempt("official-script", False, INSTALL_SH))
            if need_root():
                script = work / "install.sh"
                if download(INSTALL_SH, script, 120):
                    code = run((["sh"] if as_root else ["sudo", "-n", "sh"]) + [str(script)], timeout)
                    attempts[-1].detail += f" (종료 {code})"
                    if r := done("official-script"):
                        return r
            else:
                attempts[-1].detail += " (root·암호 없는 sudo 없음)"
            tgz = (index.get("Tarballs") or {}).get(arch)
            if tgz and (r := official("official-tarball", tgz, work)):
                return r

        # 3) winget
        if system == "Windows" and (winget := _which("winget")):
            attempts.append(Attempt("winget", False))
            code = run([winget, "install", "--id", WINGET_ID, "-e", "--silent",
                        "--accept-package-agreements", "--accept-source-agreements", "--force"], timeout)
            attempts[-1].detail = f"종료 {code}"
            if r := done("winget"):
                return r

        # 4) 저장소 내장 — 마지막 수단
        sums = vendor_dir() / "SHA256SUMS"
        if sums.is_file():
            for name, sha in _embedded_order(read_sums(sums), arch):
                if Path(name).suffix.lower() not in exts:
                    continue
                dest = embedded_payload(vendor_dir(), name, sha, work)
                if dest is None:
                    attempts.append(Attempt("embedded", False, f"{name} (못 엶·해시 불일치)"))
                    continue
                log.warning("다른 수단이 모두 안 돼 저장소에 내장한 설치기로 설치합니다: %s", name)
                if r := install_file("embedded", dest):
                    return r
    finally:
        shutil.rmtree(work, ignore_errors=True)

    res = InstallResult(False, attempts[-1].method if attempts else "none", None, attempts)
    log.error("Tailscale 을 설치하지 못했습니다: %s", res.summary())
    return res


def pack_vendor(src: Path, out_dir: Path | None = None, volume: str = "16m") -> list[Path]:
    """설치기 하나를 저장소 내장 형식으로 잠급니다(개발 PC 에서 7-Zip 으로 한 번).

    <out_dir>/<이름>.7z.001.. 을 만들고 SHA256SUMS 에 해시를 넣습니다(같은 이름 줄은 바꿈).
    LZMA2·AES-256·헤더 암호화·`-mf=off`(BCJ2 필터면 py7zr 가 못 열어 7-Zip 없는 PC 에서 실패)."""
    src = Path(src)
    out_dir = Path(out_dir or vendor_dir())
    exe = _find_7z()
    if exe is None:
        raise RuntimeError("7-Zip(7z.exe)이 필요합니다 — 잠그는 것은 개발 PC 에서만 합니다")
    sha = _sha256_file(src)
    for old in out_dir.glob(f"{src.stem}.7z.[0-9][0-9][0-9]"):
        old.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([exe, "a", "-t7z", "-m0=LZMA2", "-mx=3", "-mf=off", "-mhe=on",
                        f"-p{archive_password(src.name, sha)}", f"-v{volume}",
                        str(out_dir / f"{src.stem}.7z"), str(src)],
                       capture_output=True, timeout=1800, cwd=str(src.parent))
    if r.returncode != 0:
        raise RuntimeError(f"7-Zip 실패(종료 {r.returncode})")
    sums_path = out_dir / "SHA256SUMS"
    sums = read_sums(sums_path) if sums_path.is_file() else {}
    sums[src.name] = sha
    sums_path.write_text("".join(f"{v}  {k}\n" for k, v in sorted(sums.items())), encoding="utf-8")
    return sorted(out_dir.glob(f"{src.stem}.7z.[0-9][0-9][0-9]"))


def _live_capture() -> str:
    """라이브(검증된) 녹화·중계가 있으면 그 라벨 — VeraCrypt·VB-CABLE 설치 게이트와 같은 판정."""
    try:
        from ..vault import live_capture
        return live_capture()
    except Exception:  # noqa: BLE001 — 확인 실패가 설치를 영원히 막지 않게
        return ""


def _can_install_unattended(system: str) -> bool:
    """사람이 없는 실행(작업 스케줄러): 묻지 않고 설치할 수 있을 때만 — UAC·암호 sudo 창으로 멈추지 않게."""
    if _is_admin():
        return True
    return system != "Windows" and _sudo_ok()


def print_catalog() -> int:
    from . import ts_catalog

    cat = ts_catalog.load()
    if cat is None:
        print("배포 페이지도 저장소 사본도 읽지 못했습니다.")
        return 1
    idx = cat.index()
    print(f"출처: {cat.source}  (구획 {len(cat.sections)}개)")
    print("Windows MSI :", ", ".join(f"{k}={v}" for k, v in idx.get("MSIs", {}).items()))
    print("Windows EXE :", ", ".join(idx.get("Exes", [])))
    print("macOS       :", (idx.get("MacZips") or {}).get("universal-package", "-"))
    print("Android     :", (idx.get("APKs") or {}).get("universal", "-"), "(이 프로그램은 설치하지 않음)")
    print("Linux 정적  :", ", ".join(f"{k}={v}" for k, v in idx.get("Tarballs", {}).items()))
    for d in cat.distros():
        r = cat.recipe(d)
        print(f"  {d:22s} " + (f"{r.family:7s} {r.repo_url}" if r else "(레시피 없음 → install.sh / 정적)"))
    return 0


def main(argv: list[str] | None = None) -> int:
    """종료 코드: 0 있음·설치됨, 1 설치 실패, 3 녹화·중계 중이라 미룸, 4 묻지 않고는 설치할 수 없어 건너뜀."""
    import argparse
    ap = argparse.ArgumentParser(prog="python -m syncnote.stream.ts_install",
                                 description="Tailscale 이 없으면 복구 설치(있으면 아무것도 안 함)")
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--unattended", action="store_true",
                    help="사람이 없는 실행(작업 스케줄러): 관리자·암호 없는 sudo 일 때만 설치(UAC 안 띄움)")
    ap.add_argument("--catalog", action="store_true", help="배포 페이지를 정규화한 운영체제별 설치법 보기")
    ap.add_argument("--refresh-snapshot", action="store_true",
                    help="(개발용) 배포 페이지를 다시 받아 vendor/tailscale/pkgs-stable.html 갱신")
    ap.add_argument("--pack", metavar="FILE", help="(개발용) 설치기를 vendor/tailscale/ 내장 형식으로 잠금")
    ap.add_argument("--volume", default="16m", help="--pack 조각 크기(기본 16m)")
    args = ap.parse_args(argv)
    if args.pack:
        parts = pack_vendor(Path(args.pack), volume=args.volume)
        print(f"잠금: {Path(args.pack).name} -> {len(parts)}조각 ({parts[0].name} ..)")
        return 0
    if args.refresh_snapshot:
        from . import ts_catalog
        print(f"갱신: {ts_catalog.refresh_snapshot()}")
        return 0
    if args.catalog:
        return print_catalog()
    exe = _find()
    if exe:
        print(f"Tailscale: 이미 있음  {exe}")
        return 0
    live = _live_capture()
    if live:
        print(f"녹화/중계 중이라 Tailscale 설치를 미룹니다({live}) — 끝난 뒤 다시 시도합니다.")
        return 3
    if args.unattended and not _can_install_unattended(platform.system()):
        print("Tailscale 이 없지만 관리자 권한 없이 실행 중이라 설치하지 않습니다(사람이 실행하는 스크립트에서 설치).")
        return 4
    r = install_tailscale(timeout=args.timeout)
    print(f"Tailscale: {r.summary()}" + (f"  {r.exe}" if r.exe else ""))
    for a in r.attempts:
        print(f"  - {a.method:16s} {'O' if a.ok else 'X'}  {a.detail}")
    return 0 if r.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
