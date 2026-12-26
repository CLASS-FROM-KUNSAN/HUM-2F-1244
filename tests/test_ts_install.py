"""Tailscale 복구 설치: 수단을 차례로 시도하고, 다 안 되면 저장소에 내장한 설치기를 씁니다."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from syncnote.stream import ts_install as ti

INDEX = {
    "Version": "1.106.6",
    "MSIs": {"amd64": "tailscale-setup-1.106.6-amd64.msi", "arm64": "tailscale-setup-1.106.6-arm64.msi",
             "x86": "tailscale-setup-1.106.6-x86.msi"},
    "Exes": ["tailscale-setup-1.106.6.exe", "tailscale-setup-full-1.106.6.exe"],
    "MacZips": {"universal-package": "Tailscale-1.106.7-macos.pkg"},
    "Tarballs": {"amd64": "tailscale_1.106.6_amd64.tgz"},
}


class World:
    """가짜 PC: installed 가 되면 find 가 경로를 줌. 각 수단의 성공 여부를 정함."""

    def __init__(self, tmp_path, *, works=(), net=True, index=INDEX):
        self.tmp = tmp_path
        self.works = set(works)
        self.net = net
        self.index = index
        self.installed = False
        self.ran: list[str] = []
        self.downloaded: list[str] = []

    def find(self):
        return "C:/Program Files/Tailscale/tailscale.exe" if self.installed else None

    def fetch_json(self, url, timeout):
        if not self.net:
            raise OSError("offline")
        return self.index

    def fetch_text(self, url, timeout):
        if not self.net:
            raise OSError("offline")
        name = Path(url).name.removesuffix(".sha256")
        return f"{hashlib.sha256(name.encode()).hexdigest()}  {name}\n"

    def download(self, url, dest, timeout):
        if not self.net:
            return False
        self.downloaded.append(Path(url).name)
        Path(dest).write_bytes(Path(url).name.encode())       # 내용 = 이름 → 해시가 맞음
        return True

    def verify(self, path, signer):
        return True

    def run(self, cmd, timeout):
        label = " ".join(str(c) for c in cmd)
        self.ran.append(label)
        for w in self.works:
            if w in label:
                self.installed = True
                return 0
        return 1603

    def kw(self):
        return {"find": self.find, "fetch_json": self.fetch_json, "fetch_text": self.fetch_text,
                    "download": self.download, "verify": self.verify, "run": self.run,
                "catalog": lambda: None, "os_release": {}}


@pytest.fixture(autouse=True)
def _no_local(monkeypatch, tmp_path):
    monkeypatch.delenv("SYNCNOTE_TAILSCALE_INSTALLER_PATH", raising=False)
    monkeypatch.setattr(ti, "local_dir", lambda: tmp_path / "tools-none")
    monkeypatch.setattr(ti, "vendor_dir", lambda: tmp_path / "vendor-none")
    monkeypatch.setattr(ti, "_which", lambda name: None)       # winget 없음(기본)
    ti.reset_install_attempt()


def test_already_installed_does_nothing(tmp_path):
    w = World(tmp_path)
    w.installed = True
    r = ti.install_tailscale(system="Windows", arch="amd64", **w.kw())
    assert r.ok and r.method == "already" and w.ran == [] and w.downloaded == []


@pytest.mark.parametrize("arch", ["amd64", "arm64", "x86"])
def test_windows_downloads_msi_for_this_device(tmp_path, arch):
    w = World(tmp_path, works=["msiexec"])
    r = ti.install_tailscale(system="Windows", arch=arch, **w.kw())
    assert r.ok and r.method == "official-msi"
    assert w.downloaded == [INDEX["MSIs"][arch]]
    assert "/quiet" in w.ran[0] and INDEX["MSIs"][arch] in w.ran[0]


def test_bad_checksum_is_never_run(tmp_path):
    w = World(tmp_path, works=["msiexec", ".exe"])
    w.fetch_text = lambda url, timeout: "0" * 64
    r = ti.install_tailscale(system="Windows", arch="amd64", **w.kw())
    assert not r.ok and w.ran == []           # 해시가 다르면 아무것도 실행하지 않음


def test_falls_back_to_small_exe_then_winget(tmp_path, monkeypatch):
    w = World(tmp_path, works=["winget"])
    monkeypatch.setattr(ti, "_which", lambda name: "winget.exe" if name == "winget" else None)
    r = ti.install_tailscale(system="Windows", arch="amd64", **w.kw())
    assert r.ok and r.method == "winget"
    assert [a.method for a in r.attempts] == ["official-msi", "official-exe", "winget"]
    assert w.downloaded == [INDEX["MSIs"]["amd64"], INDEX["Exes"][0]]   # full(363MB) 은 받지 않음


def _vendor(tmp_path, name=b"tailscale-setup-1.104.2.exe", parts=1):
    d = tmp_path / "vendor"
    d.mkdir()
    data = b"MZ-embedded-installer" * 10
    if parts == 1:
        (d / name.decode()).write_bytes(data)
    else:
        step = len(data) // parts + 1
        for i in range(parts):
            (d / f"{name.decode()}.{i + 1:03d}").write_bytes(data[i * step:(i + 1) * step])
    (d / "SHA256SUMS").write_text(f"{hashlib.sha256(data).hexdigest()}  {name.decode()}\n", encoding="utf-8")
    return d


@pytest.mark.parametrize("parts", [1, 3])
def test_offline_uses_embedded_installer_last(tmp_path, monkeypatch, parts):
    d = _vendor(tmp_path, parts=parts)
    monkeypatch.setattr(ti, "vendor_dir", lambda: d)
    w = World(tmp_path, works=["tailscale-setup-1.104.2.exe"], net=False)
    r = ti.install_tailscale(system="Windows", arch="amd64", **w.kw())
    assert r.ok and r.method == "embedded"
    assert r.attempts[-1].method == "embedded"
    assert "/quiet" in w.ran[-1]


def _vendor_7z(tmp_path, *, password=None, volume=97,
               names=("tailscale-setup-1.104.2.exe",)):
    """저장소 방식: 설치기마다 (해시+파일 이름 규칙) 비밀번호로 7z(AES·헤더 암호화)로 잠그고 조각으로."""
    py7zr = pytest.importorskip("py7zr")
    d = tmp_path / "vendor"
    d.mkdir()
    sums = []
    for name in names:
        data = name.encode() * 40
        sha = hashlib.sha256(data).hexdigest()
        src = tmp_path / "src" / name
        src.parent.mkdir(exist_ok=True)
        src.write_bytes(data)
        arc = tmp_path / f"{name}.whole.7z"
        pw = password(name, sha) if callable(password) else (password or ti.archive_password(name, sha))
        with py7zr.SevenZipFile(arc, "w", password=pw, header_encryption=True) as z:
            z.write(src, name)
        blob = arc.read_bytes()
        for i in range(0, len(blob), volume):
            (d / f"{Path(name).stem}.7z.{i // volume + 1:03d}").write_bytes(blob[i:i + volume])
        sums.append(f"{sha}  {name}")
    (d / "SHA256SUMS").write_text("".join(f"{x}\n" for x in sums), encoding="utf-8")
    return d


def test_archive_password_is_not_the_plain_hash_and_follows_file_rules():
    sha = "ab" * 32
    pw = ti.archive_password("tailscale-setup-1.106.6-amd64.msi", sha)
    assert pw != sha and sha not in pw and len(pw) >= 40
    assert pw == ti.archive_password("Tailscale_Setup-1.106.6-AMD64.MSI", sha.upper())   # 정규화
    assert pw != ti.archive_password("tailscale-setup-1.106.6-arm64.msi", sha)          # 규칙이 들어감
    assert pw != ti.archive_password("tailscale-setup-1.106.6-amd64.msi", "cd" * 32)    # 해시가 들어감
    assert ti.normalize_name_rule("tailscale-setup-1.106.6-amd64.msi") == "tailscale|setup|1.106.6|amd64|msi"
    assert ti.normalize_name_rule("tailscale-setup-1.104.2.exe") == "tailscale|setup|1.104.2|-|exe"


def test_7z_locked_with_the_plain_hash_is_refused(tmp_path, monkeypatch):
    d = _vendor_7z(tmp_path, password=lambda name, sha: sha)      # 예전 방식(해시 그대로)
    monkeypatch.setattr(ti, "vendor_dir", lambda: d)
    monkeypatch.setattr(ti, "_find_7z", lambda: None)
    w = World(tmp_path, works=[".exe"], net=False)
    assert not ti.install_tailscale(system="Windows", arch="amd64", **w.kw()).ok and w.ran == []


MSIS = ("tailscale-setup-1.104.2.exe", "tailscale-setup-1.106.6-amd64.msi")


def test_embedded_msi_for_this_device_is_used_offline_first(tmp_path, monkeypatch):
    d = _vendor_7z(tmp_path, names=MSIS)
    monkeypatch.setattr(ti, "vendor_dir", lambda: d)
    w = World(tmp_path, works=["msiexec"], net=False)
    r = ti.install_tailscale(system="Windows", arch="amd64", **w.kw())
    assert r.ok and r.method == "embedded" and "tailscale-setup-1.106.6-amd64.msi" in w.ran[0]


def test_embedded_exe_when_msi_fails(tmp_path, monkeypatch):
    d = _vendor_7z(tmp_path, names=MSIS)
    monkeypatch.setattr(ti, "vendor_dir", lambda: d)
    w = World(tmp_path, works=["tailscale-setup-1.104.2.exe"], net=False)
    r = ti.install_tailscale(system="Windows", arch="amd64", **w.kw())
    assert r.ok and "msiexec" in w.ran[0] and "1.104.2.exe" in w.ran[1]


def test_embedded_msi_for_another_device_is_skipped(tmp_path, monkeypatch):
    d = _vendor_7z(tmp_path, names=MSIS)
    monkeypatch.setattr(ti, "vendor_dir", lambda: d)
    w = World(tmp_path, works=["msiexec", ".exe"], net=False)
    r = ti.install_tailscale(system="Windows", arch="arm64", **w.kw())
    assert r.ok and not any("amd64.msi" in x for x in w.ran)    # arm64 PC 에 amd64 MSI 는 안 씀


def test_embedded_locked_7z_parts_are_unlocked_with_the_hash(tmp_path, monkeypatch):
    d = _vendor_7z(tmp_path)
    assert len(list(d.glob("*.7z.0*"))) > 1 and not list(d.glob("*.exe"))   # 실행 파일 그대로는 없음
    monkeypatch.setattr(ti, "vendor_dir", lambda: d)
    w = World(tmp_path, works=["tailscale-setup-1.104.2.exe"], net=False)
    r = ti.install_tailscale(system="Windows", arch="amd64", **w.kw())
    assert r.ok and r.method == "embedded" and "/quiet" in w.ran[-1]


def test_embedded_7z_locked_with_another_password_is_refused(tmp_path, monkeypatch):
    d = _vendor_7z(tmp_path, password="not-the-rule")
    monkeypatch.setattr(ti, "vendor_dir", lambda: d)
    monkeypatch.setattr(ti, "_find_7z", lambda: None)        # PC 의 7-Zip 으로 우회하지 않음
    w = World(tmp_path, works=[".exe"], net=False)
    r = ti.install_tailscale(system="Windows", arch="amd64", **w.kw())
    assert not r.ok and w.ran == []


def test_embedded_with_wrong_hash_is_refused(tmp_path, monkeypatch):
    d = _vendor(tmp_path)
    (d / "SHA256SUMS").write_text("0" * 64 + "  tailscale-setup-1.104.2.exe\n", encoding="utf-8")
    monkeypatch.setattr(ti, "vendor_dir", lambda: d)
    w = World(tmp_path, works=[".exe"], net=False)
    r = ti.install_tailscale(system="Windows", arch="amd64", **w.kw())
    assert not r.ok and w.ran == []


def test_local_file_first(tmp_path, monkeypatch):
    f = tmp_path / "pre.msi"
    f.write_bytes(b"x")
    monkeypatch.setenv("SYNCNOTE_TAILSCALE_INSTALLER_PATH", str(f))
    w = World(tmp_path, works=["pre.msi"])
    r = ti.install_tailscale(system="Windows", arch="amd64", **w.kw())
    assert r.ok and r.method == "local" and w.downloaded == []


def test_once_per_process(tmp_path):
    w = World(tmp_path, net=False)
    assert not ti.install_tailscale(system="Windows", arch="amd64", **w.kw()).ok
    again = ti.install_tailscale(system="Windows", arch="amd64", **w.kw())
    assert not again.ok and again.method == "skipped"


def test_linux_uses_official_script(tmp_path):
    w = World(tmp_path, works=["install.sh"])
    r = ti.install_tailscale(system="Linux", arch="amd64", as_root=True, **w.kw())
    assert r.ok and r.method == "official-script"


def test_linux_without_root_does_not_prompt(tmp_path):
    w = World(tmp_path, works=["install.sh"])
    r = ti.install_tailscale(system="Linux", arch="amd64", as_root=False, sudo_ok=False, **w.kw())
    assert not r.ok and w.ran == []           # 암호를 묻는 sudo 로 멈추지 않음


def test_macos_pkg(tmp_path):
    w = World(tmp_path, works=["installer"])
    r = ti.install_tailscale(system="Darwin", arch="arm64", as_root=True, **w.kw())
    assert r.ok and r.method == "official-pkg" and w.downloaded == ["Tailscale-1.106.7-macos.pkg"]


@pytest.mark.parametrize("raw,want", [("AMD64", "amd64"), ("x86_64", "amd64"), ("ARM64", "arm64"),
                                      ("aarch64", "arm64"), ("x86", "x86"), ("i686", "x86")])
def test_windows_arch_names(raw, want):
    assert ti.normalize_arch(raw, "Windows") == want


def test_vendored_hash_matches_file(tmp_path, monkeypatch):
    """저장소에 넣은 내장 설치기가 있으면 SHA256SUMS 와 실제 파일이 맞아야 함."""
    d = Path(ti.__file__).resolve().parents[3] / "vendor" / "tailscale"
    sums = d / "SHA256SUMS"
    if not sums.exists():
        pytest.skip("내장 설치기 없음")
    assert not list(d.glob("*.exe")) + list(d.glob("*.msi")), "설치기는 그대로 두지 않음 — 잠근 7z 조각만"
    pytest.importorskip("py7zr")
    # 강의실 PC 엔 7-Zip 이 없을 수 있음 — 이 프로그램(py7zr)만으로 열려야 함(BCJ2 필터 등은 못 엶)
    monkeypatch.setattr(ti, "_find_7z", lambda: None)
    for name, sha in ti.read_sums(sums).items():
        out = ti.embedded_payload(d, name, sha, tmp_path)
        assert out is not None, name
        assert hashlib.sha256(out.read_bytes()).hexdigest() == sha
