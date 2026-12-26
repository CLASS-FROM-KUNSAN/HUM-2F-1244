"""배포 페이지 → 운영체제별 설치법 정규화(ts_catalog), 그리고 그것을 쓰는 복구 설치·게이트."""

from __future__ import annotations

import pytest

from syncnote.stream import ts_catalog as tc
from syncnote.stream import ts_install as ti

HTML = """<html><body>
<details id="windows" class="os-windows"><summary><a href="#windows">Windows</a></summary>
<ul><li><a href="tailscale-setup-1.2.3.exe">x</a></li><li><a href="tailscale-setup-1.2.3-amd64.msi">x</a></li>
<li><a href="tailscale-setup-1.2.3-arm64.msi">x</a></li></ul></details>
<details id="macos" class="os-macos"><summary>macOS</summary><a href="Tailscale-1.2.4-macos.pkg">p</a></details>
<details id="android" class="os-android"><summary>Android</summary><a href="tailscale-android-universal-1.2.4.apk">a</a></details>
<details id="debian-bookworm" class="os-linux linux-distro" open><summary><a href="#debian-bookworm">Debian Bookworm</a></summary><pre>
sudo mkdir -p --mode=0755 /usr/share/keyrings
curl -fsSL https://pkgs.tailscale.com/stable/debian/bookworm.noarmor.gpg | sudo tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
curl -fsSL https://pkgs.tailscale.com/stable/debian/bookworm.tailscale-keyring.list | sudo tee /etc/apt/sources.list.d/tailscale.list
sudo apt-get update &amp;&amp; sudo apt-get install tailscale
sudo tailscale up
</pre></details>
<details id="fedora" class="os-linux linux-distro" open><summary>Fedora</summary><pre>
sudo dnf config-manager --add-repo https://pkgs.tailscale.com/stable/fedora/tailscale.repo
sudo dnf install tailscale
sudo systemctl enable --now tailscaled
sudo tailscale up
</pre></details>
<details id="archlinux" class="os-linux linux-distro"><summary>Arch</summary><p>See the Arch Wiki.</p></details>
<details id="static" class="os-linux linux-distro"><summary>Static</summary>
<ul><li><a href="tailscale_1.2.3_amd64.tgz">t</a></li><li><a href="mailto:info@tailscale.com">m</a></li></ul></details>
</body></html>"""


def test_parse_sections_and_index():
    cat = tc.Catalog(tc.parse_page(HTML), "live")
    assert set(cat.sections) >= {"windows", "macos", "android", "debian-bookworm", "fedora", "static"}
    idx = cat.index()
    assert idx["MSIs"] == {"amd64": "tailscale-setup-1.2.3-amd64.msi", "arm64": "tailscale-setup-1.2.3-arm64.msi"}
    assert idx["Exes"] == ["tailscale-setup-1.2.3.exe"]
    assert idx["MacZips"]["universal-package"] == "Tailscale-1.2.4-macos.pkg"
    assert idx["Tarballs"] == {"amd64": "tailscale_1.2.3_amd64.tgz"}
    assert idx["APKs"]["universal"].endswith(".apk")
    assert "static" not in cat.distros() and "archlinux" in cat.distros()


def test_recipes_take_values_not_commands():
    cat = tc.Catalog(tc.parse_page(HTML))
    deb = cat.recipe("debian-bookworm")
    assert deb.family == "apt" and deb.key_mode == "keyring"
    assert deb.key_url.endswith("bookworm.noarmor.gpg") and deb.repo_url.endswith(".list")
    fed = cat.recipe("fedora")
    assert fed.family == "dnf" and fed.enable_service and fed.repo_url.endswith("fedora/tailscale.repo")
    assert cat.recipe("archlinux") is None and cat.recipe("windows") is None


def test_generated_commands_are_noninteractive_and_never_log_in():
    cat = tc.Catalog(tc.parse_page(HTML))
    for d in ("debian-bookworm", "fedora"):
        cmds = tc.recipe_commands(cat.recipe(d), key_file="/tmp/k", list_file="/tmp/l")
        flat = [" ".join(c) for c in cmds]
        assert any("install -y tailscale" in f for f in flat)
        assert not any("tailscale up" in f for f in flat)
        assert not any("sudo" in f or "|" in f or "curl" in f for f in flat)   # 셸 파이프·sudo 없음


def test_foreign_urls_are_ignored():
    html = HTML.replace("https://pkgs.tailscale.com/stable/fedora/tailscale.repo", "https://evil.example/x.repo")
    assert tc.Catalog(tc.parse_page(html)).recipe("fedora") is None


@pytest.mark.parametrize("osr,first", [
    ({"ID": "debian", "VERSION_CODENAME": "bookworm"}, "debian-bookworm"),
    ({"ID": "ubuntu", "VERSION_CODENAME": "noble", "UBUNTU_CODENAME": "noble"}, "ubuntu-noble"),
    ({"ID": "linuxmint", "ID_LIKE": "ubuntu debian", "VERSION_CODENAME": "wilma", "UBUNTU_CODENAME": "noble"},
     "ubuntu-noble"),
    ({"ID": "fedora", "VERSION_ID": "39"}, "fedora-39"),
    ({"ID": "rocky", "ID_LIKE": "rhel centos fedora", "VERSION_ID": "9.4"}, "rhel-9"),
    ({"ID": "ol", "VERSION_ID": "8.10"}, "oracle-8"),
    ({"ID": "amzn", "VERSION_ID": "2023"}, "amazon-linux-2023"),
    ({"ID": "opensuse-leap", "VERSION_ID": "15.6"}, "opensuse-leap-15.6"),
    ({"ID": "photon", "VERSION_ID": "5.0"}, "photon-5"),
])
def test_linux_targets(osr, first):
    assert tc.linux_targets(osr)[0] == first


def test_snapshot_in_repo_normalizes_most_distros():
    cat = tc.load(fetch=lambda t: (_ for _ in ()).throw(OSError("offline")))
    assert cat is not None and cat.source == "snapshot"
    ds = cat.distros()
    ok = [d for d in ds if cat.recipe(d)]
    assert len(ds) >= 60 and len(ok) >= len(ds) - 5
    assert set(cat.index()["MSIs"]) == {"amd64", "arm64", "x86"}
    for d in ok:
        r = cat.recipe(d)
        assert all(u.startswith(tc.PKGS) for u in (r.repo_url, r.key_url) if u)


# ---------------------------------------------------------------------------
# 복구 설치에서 쓰기
# ---------------------------------------------------------------------------
class Box:
    def __init__(self, tmp_path, *, fail=(), list_text="deb [signed-by=/x] https://pkgs.tailscale.com/stable/debian bookworm main\n"):
        self.installed = False
        self.ran: list[str] = []
        self.fail = fail
        self.list_text = list_text

    def find(self):
        return "/usr/bin/tailscale" if self.installed else None

    def run(self, cmd, timeout):
        line = " ".join(cmd)
        self.ran.append(line)
        if any(f in line for f in self.fail):
            return 1
        if "install -y tailscale" in line or line.endswith(" in tailscale"):
            self.installed = True
        return 0

    def download(self, url, dest, timeout):
        dest.write_text(self.list_text if url.endswith(".list") else "KEY", encoding="utf-8")
        return True

    def kw(self):
        return {"find": self.find, "run": self.run, "download": self.download,
                "fetch_json": lambda u, t: (_ for _ in ()).throw(OSError("blocked")),
                "fetch_text": lambda u, t: "0" * 64, "verify": lambda p, s: True,
                "catalog": lambda: tc.Catalog(tc.parse_page(HTML), "snapshot")}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(ti, "local_dir", lambda: tmp_path / "none")
    monkeypatch.setattr(ti, "vendor_dir", lambda: tmp_path / "none2")
    ti.reset_install_attempt()


def test_linux_uses_distro_repo_first(tmp_path):
    b = Box(tmp_path)
    r = ti.install_tailscale(system="Linux", arch="amd64", as_root=True,
                             os_release={"ID": "debian", "VERSION_CODENAME": "bookworm"}, **b.kw())
    assert r.ok and r.method == "distro-repo"
    assert any(x.startswith("install -m 0644") and "sources.list.d" in x for x in b.ran)
    assert not any("install.sh" in x for x in b.ran)


def test_apt_list_pointing_elsewhere_is_refused(tmp_path):
    b = Box(tmp_path, list_text="deb https://evil.example/debian bookworm main\n")
    r = ti.install_tailscale(system="Linux", arch="amd64", as_root=True,
                             os_release={"ID": "debian", "VERSION_CODENAME": "bookworm"}, **b.kw())
    assert not any("apt-get" in x for x in b.ran)
    assert any(a.method == "distro-repo" and "다른 서버" in a.detail for a in r.attempts)


def test_dnf5_syntax_retry(tmp_path):
    b = Box(tmp_path, fail=("--add-repo",))
    r = ti.install_tailscale(system="Linux", arch="amd64", as_root=True,
                             os_release={"ID": "fedora", "VERSION_ID": "41"}, **b.kw())
    assert r.ok and any("addrepo --from-repofile=" in x for x in b.ran)


def test_windows_index_falls_back_to_page_links(tmp_path):
    b = Box(tmp_path)
    seen = []

    def download(url, dest, timeout):
        seen.append(url)
        return False

    kw = b.kw() | {"download": download}
    ti.install_tailscale(system="Windows", arch="arm64", **kw)
    assert seen and seen[0].endswith("tailscale-setup-1.2.3-arm64.msi")


def test_main_defers_while_recording(monkeypatch, capsys):
    monkeypatch.setattr(ti, "_find", lambda: None)
    monkeypatch.setattr(ti, "_live_capture", lambda: "수업 녹화")
    called = []
    monkeypatch.setattr(ti, "install_tailscale", lambda **k: called.append(1))
    assert ti.main([]) == 3 and not called


def test_main_unattended_without_admin_does_not_prompt(monkeypatch):
    monkeypatch.setattr(ti, "_find", lambda: None)
    monkeypatch.setattr(ti, "_live_capture", lambda: "")
    monkeypatch.setattr(ti, "_can_install_unattended", lambda system: False)
    called = []
    monkeypatch.setattr(ti, "install_tailscale", lambda **k: called.append(1))
    assert ti.main(["--unattended"]) == 4 and not called


def test_main_already_installed_is_instant(monkeypatch):
    monkeypatch.setattr(ti, "_find", lambda: "C:/x/tailscale.exe")
    monkeypatch.setattr(ti, "_live_capture", lambda: (_ for _ in ()).throw(AssertionError("게이트도 안 봄")))
    assert ti.main([]) == 0
