"""Windows 10 1607 LTSB(빌드 14393) 반드시 지원 — tar.exe·winget 없이도 설치되는 경로."""

from __future__ import annotations

import hashlib
import io
import os
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from syncnote import cli, gh_fetch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def test_setup_gets_git_and_gh_without_winget():
    t = (SCRIPTS / "setup.bat").read_bytes().decode("ascii")
    assert '"%PY%" -m syncnote.git_fetch' in t and '"%PY%" -m syncnote.gh_fetch' in t
    assert "winget install" not in t, "winget 은 fetcher 안의 둘째 수단으로만"


def test_bootstrap_python_extracts_without_tar_exe():
    t = (SCRIPTS / "bootstrap_python.ps1").read_bytes().decode("utf-8")
    assert "exit 5" not in t, "tar.exe 가 없다고 멈추지 않음"
    assert "_expand_targz.ps1" in t and "Expand-TarGz" in t
    assert (SCRIPTS / "_expand_targz.ps1").read_bytes().isascii()   # PS 5.1 은 BOM 없는 파일을 ANSI 로 읽음


def _tgz(path: Path, members: dict[str, bytes], fmt) -> None:
    with tarfile.open(path, "w:gz", format=fmt) as t:
        d = tarfile.TarInfo("python/DLLs")
        d.type = tarfile.DIRTYPE
        t.addfile(d)
        for n, data in members.items():
            ti = tarfile.TarInfo(n)
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))


def _expand(arc: Path, out: Path) -> subprocess.CompletedProcess:
    ps = f". '{SCRIPTS / '_expand_targz.ps1'}'; Expand-TarGz -Archive '{arc}' -Into '{out}'"
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=120)


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell 5.1 해석기")
@pytest.mark.parametrize("fmt", [tarfile.GNU_FORMAT, tarfile.PAX_FORMAT])
def test_powershell_extractor_matches_python_tarfile(tmp_path, fmt):
    members = {"python/python.exe": b"MZ" * 3000, "python/Lib/" + "a" * 130 + "/m.py": b"x=1\n",
               "python/empty.txt": b"", "python/big.bin": os.urandom(200_000)}
    arc = tmp_path / "a.tar.gz"
    _tgz(arc, members, fmt)
    r = _expand(arc, tmp_path / "out")
    assert r.returncode == 0, r.stderr
    for n, data in members.items():
        assert (tmp_path / "out" / n).read_bytes() == data
    assert (tmp_path / "out" / "python" / "DLLs").is_dir()


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell 5.1 해석기")
def test_powershell_extractor_refuses_escaping_paths(tmp_path):
    arc = tmp_path / "evil.tar.gz"
    with tarfile.open(arc, "w:gz") as t:
        ti = tarfile.TarInfo("../evil.txt")
        ti.size = 3
        t.addfile(ti, io.BytesIO(b"bad"))
    r = _expand(arc, tmp_path / "out")
    assert r.returncode != 0 and "refusing" in (r.stdout + r.stderr)
    assert not (tmp_path / "evil.txt").exists()


# ---------------------------------------------------------------------------
# gh_fetch — winget 없이 공식 zip
# ---------------------------------------------------------------------------
def _gh_zip(path: Path) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("bin/gh.exe", b"MZ-gh")
        z.writestr("LICENSE", b"MIT")
    data = buf.getvalue()
    path.write_bytes(data)
    return data


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _release(name="gh_9.9.9_windows_amd64.zip", size=0):
    return {"assets": [{"name": name, "size": size, "browser_download_url": f"https://github.com/x/{name}"},
                       {"name": "gh_9.9.9_windows_arm64.zip", "size": 1, "browser_download_url": "https://github.com/x/a"},
                       {"name": "gh_9.9.9_checksums.txt", "size": 1, "browser_download_url": "https://github.com/x/sums"}]}


def test_install_zip_checks_sha_and_unpacks(tmp_path):
    data = _gh_zip(tmp_path / "src.zip")
    sha = hashlib.sha256(data).hexdigest()

    def opener(url):
        if url.endswith("sums"):
            return _Resp(f"{sha}  gh_9.9.9_windows_amd64.zip\n{'0' * 64}  other\n".encode())
        return _Resp(data)

    ok = subprocess.CompletedProcess([], 0, "gh version 9.9.9", "")
    exe = gh_fetch.install_zip(tmp_path / "tools", api=lambda: _release(size=len(data)), opener=opener,
                               run=lambda *a, **k: ok, arch="amd64", say=lambda m: None)
    assert Path(exe) == tmp_path / "tools" / "gh" / "bin" / "gh.exe" and Path(exe).read_bytes() == b"MZ-gh"


def test_install_zip_refuses_wrong_sha(tmp_path):
    data = _gh_zip(tmp_path / "src.zip")

    def opener(url):
        return _Resp(f"{'0' * 64}  gh_9.9.9_windows_amd64.zip\n".encode() if url.endswith("sums") else data)

    with pytest.raises(OSError):
        gh_fetch.install_zip(tmp_path / "tools", api=lambda: _release(size=len(data)), opener=opener,
                             run=lambda *a, **k: None, arch="amd64", say=lambda m: None)
    assert not (tmp_path / "tools" / "gh").exists()


def test_pick_asset_by_device_type():
    z, c = gh_fetch.pick_asset(_release(), "arm64")
    assert z["name"].endswith("_windows_arm64.zip") and c["name"].endswith("_checksums.txt")


def test_extract_refuses_escaping_zip(tmp_path):
    zp = tmp_path / "e.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("../../evil.exe", b"x")
    with pytest.raises(OSError):
        gh_fetch.extract(zp, tmp_path / "out")


def test_install_falls_back_to_winget_only_when_zip_fails(tmp_path):
    calls = []

    def run(cmd, **k):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    exe, tried = gh_fetch.install(tmp_path / "tools", root=tmp_path, platform="win32",
                                  which=lambda n: "winget.exe" if n == "winget" else None, run=run,
                                  api=lambda: (_ for _ in ()).throw(OSError("offline")), say=lambda m: None)
    assert [t[0] for t in tried] == ["찾기", "공식 zip", "winget"] and calls and calls[0][0] == "winget.exe"


def test_on_path_adds_downloaded_gh(tmp_path):
    exe = tmp_path / "data" / "tools" / "gh" / "bin" / "gh.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"x")
    env = {"PATH": "C:\\Windows"}
    got = gh_fetch.on_path(data_dir=tmp_path / "data", root=tmp_path, which=lambda n: None, env=env)
    assert got == str(exe) and env["PATH"].startswith(str(exe.parent))


def test_error_dialogs_are_turned_off_on_windows(monkeypatch):
    seen = []
    if os.name != "nt":
        pytest.skip("Windows 전용")
    import ctypes
    monkeypatch.setattr(ctypes.windll.kernel32, "SetErrorMode", lambda m: seen.append(m) or 0)
    cli._quiet_windows_error_boxes()
    assert seen and seen[0] & 0x0001 and seen[0] & 0x8000


