"""다중 에이전트 검토(2026-12-26)가 찾은 1607(14393) 결함의 수정.

1) VC++ 런타임 자동 설치(전사)  2) Qt 6 가 못 뜨는 빌드의 글자 편집기  3) HTTPS 인증서 폴백
4) 1809 전 빌드의 VeraCrypt 1.26.15  5) 문서 정정
"""

from __future__ import annotations

import ssl
import urllib.error
from pathlib import Path

import pytest

from syncnote import netssl, vault, vcredist
from syncnote.inventory import WinVersion
from syncnote.timetable import text_editor

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1) VC++ 런타임
# ---------------------------------------------------------------------------
def test_required_dlls_and_missing(tmp_path):
    assert "msvcp140_1.dll" in vcredist.required_dlls("x64") and "vcruntime140_1.dll" in vcredist.required_dlls("x64")
    assert "vcruntime140_1.dll" not in vcredist.required_dlls("x86")
    (tmp_path / "msvcp140.dll").write_bytes(b"x")
    assert set(vcredist.missing(tmp_path, "x64")) == {"vcruntime140.dll", "msvcp140_1.dll", "vcruntime140_1.dll"}


def _ensure(**kw):
    state = {"gone": ["msvcp140.dll"]}
    calls = []
    base = {"check": lambda: list(state["gone"]), "live": lambda: "",
            "download": lambda url, dest: calls.append(("dl", url)) or True,
            "verify": lambda p: True,
            "run": lambda cmd, t: (calls.append(("run", cmd)), state.update(gone=[]), 0)[2]}
    base.update(kw)
    return vcredist.ensure(**base), calls


def test_installs_official_signed_package_quietly():
    (code, msg), calls = _ensure()
    assert code == 0 and "설치됨" in msg
    assert calls[0][1].startswith("https://aka.ms/vs/17/release/vc_redist.")
    assert calls[1][1][1:] == ["/install", "/quiet", "/norestart"]


def test_present_is_instant():
    (code, _), calls = _ensure(check=lambda: [])
    assert code == 0 and calls == []


def test_deferred_while_recording():
    (code, msg), calls = _ensure(live=lambda: "수업 녹화")
    assert code == 3 and calls == []


def test_unsigned_package_is_never_run():
    (code, msg), calls = _ensure(verify=lambda p: False)
    assert code == 1 and not any(c[0] == "run" for c in calls)


def test_reboot_needed_code_counts_as_success():
    state = {"gone": ["msvcp140.dll"]}
    code, msg = vcredist.ensure(check=lambda: list(state["gone"]), live=lambda: "",
                                download=lambda u, d: True, verify=lambda p: True,
                                run=lambda c, t: (state.update(gone=[]), 3010)[1])
    assert code == 0 and "재부팅" in msg


def test_setup_and_doctor_install_the_runtime():
    setup = (ROOT / "scripts" / "setup.bat").read_bytes().decode("ascii")
    doctor = (ROOT / "scripts" / "doctor.bat").read_bytes().decode("ascii")
    assert setup.index('"%PY%" -m syncnote.vcredist') > setup.index("pip install -r")   # 패키지 설치 뒤
    assert '"%PY%" -m syncnote.vcredist' in doctor


# ---------------------------------------------------------------------------
# 2) Qt 6 가 못 뜨는 빌드
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("build,usable", [(14393, False), (15063, True), (19045, True)])
def test_qt_usable_by_build(monkeypatch, build, usable):
    monkeypatch.delenv("SYNCNOTE_TEXT_EDITOR", raising=False)
    monkeypatch.setattr(text_editor.os, "name", "nt")
    monkeypatch.setattr("syncnote.inventory.windows_version", lambda: WinVersion(major=10, build=build))
    assert text_editor.qt_usable()[0] is usable


GOOD = '[[recording.timetable]]\nname = "운동과건강"\nday = "mon"\nstart = "09:00"\nend = "10:15"\n'
BAD = '[[recording.timetable]]\nname = "운동과건강"\nday = "mon"\nstart = "11:00"\nend = "10:15"\n'


def test_text_editor_saves_a_valid_timetable(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(GOOD, encoding="utf-8")
    out = []
    rc = text_editor.run(cfg, edit=lambda p: p.write_text(GOOD.replace("mon", "tue"), encoding="utf-8"),
                         ask=lambda q: "n", out=out.append)
    assert rc == 0 and any("화" in line for line in out)
    assert list(tmp_path.glob("config.toml.bak-*"))                     # 열기 전에 백업


def test_text_editor_restores_backup_on_request(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(GOOD, encoding="utf-8")
    rc = text_editor.run(cfg, edit=lambda p: p.write_text(BAD, encoding="utf-8"), ask=lambda q: "r",
                         out=lambda *a: None)
    assert rc == 1 and cfg.read_text(encoding="utf-8") == GOOD


def test_text_editor_reopens_until_fixed(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(GOOD, encoding="utf-8")
    edits = iter([BAD, "not = [toml", GOOD])
    opened = []

    def edit(p):
        opened.append(1)
        p.write_text(next(edits), encoding="utf-8")

    assert text_editor.run(cfg, edit=edit, ask=lambda q: "y", out=lambda *a: None) == 0 and len(opened) == 3


def test_cli_timetable_edit_falls_back_without_qt(monkeypatch, tmp_path):
    from syncnote import cli

    cfg = tmp_path / "config.toml"
    cfg.write_text(GOOD, encoding="utf-8")
    monkeypatch.setattr(text_editor, "qt_usable", lambda: (False, "구빌드"))
    ran = []
    monkeypatch.setattr(text_editor, "run", lambda p: ran.append(p) or 0)
    args = type("A", (), {"config": str(cfg)})()
    assert cli.cmd_timetable_edit(args) == 0 and ran == [cfg.resolve()]


def test_alfred_gui_refuses_politely_without_qt(monkeypatch, capsys):
    from syncnote.alfred import __main__ as alfred_main

    monkeypatch.setattr(text_editor, "qt_usable", lambda: (False, "시간표 화면(Qt 6)은 안 됨. 글자 편집기로 엽니다."))
    assert alfred_main.cmd_gui(type("A", (), {"config": None})()) == 2
    assert "Alfred 관리 창" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# 3) HTTPS 인증서 폴백
# ---------------------------------------------------------------------------
class _FakeOpener:
    def __init__(self, ctx, outcomes):
        self.ctx, self.outcomes = ctx, outcomes

    def open(self, req, timeout=None):
        result = self.outcomes[self.ctx]
        if isinstance(result, BaseException):
            raise result
        return result


def _patch(monkeypatch, outcomes):
    monkeypatch.setattr(netssl, "contexts", lambda: [(k, k) for k in outcomes])
    monkeypatch.setattr(netssl.urllib.request, "HTTPSHandler", lambda context: context)
    monkeypatch.setattr(netssl.urllib.request, "build_opener", lambda ctx, *h: _FakeOpener(ctx, outcomes))


def test_falls_back_to_certifi_only_on_certificate_errors(monkeypatch):
    bad = urllib.error.URLError(ssl.SSLCertVerificationError("CERTIFICATE_VERIFY_FAILED"))
    _patch(monkeypatch, {"windows": bad, "certifi": "OK"})
    assert netssl.urlopen("https://x", timeout=1) == "OK"


def test_network_errors_are_not_retried(monkeypatch):
    down = urllib.error.URLError(ConnectionRefusedError("refused"))
    _patch(monkeypatch, {"windows": down, "certifi": "OK"})
    with pytest.raises(urllib.error.URLError):
        netssl.urlopen("https://x", timeout=1)


def test_windows_trust_store_comes_first():
    names = [n for n, _ in netssl.contexts()]
    assert names[-1] == "default" and (names[0] == "windows" or "truststore" not in __import__("sys").modules)
    assert "truststore" in (ROOT / "requirements.txt").read_text(encoding="utf-8")


def test_no_download_code_bypasses_netssl():
    hits = []
    for p in (ROOT / "src" / "syncnote").rglob("*.py"):
        if p.name == "netssl.py":
            continue
        t = p.read_text(encoding="utf-8")
        if "urllib.request.urlopen(" in t or "urllib.request.build_opener(" in t:
            hits.append(p.name)
    assert hits == []


# ---------------------------------------------------------------------------
# 4) VeraCrypt — 1809 전 빌드는 1.26.15
# ---------------------------------------------------------------------------
def test_legacy_build_downloads_last_supported_veracrypt(monkeypatch):
    monkeypatch.setattr(vault, "find_tools", lambda: None)
    monkeypatch.setattr(vault, "_is_windows", lambda: True)
    monkeypatch.setattr(vault, "local_msi", lambda: None)
    monkeypatch.setattr(vault, "reassemble_parts", lambda d: pytest.fail("최신판 조각을 쓰면 안 됨"))
    monkeypatch.delenv("SYNCNOTE_VERACRYPT_MSI_URL", raising=False)
    vault.reset_install_attempt()
    seen = {}
    vault.install_veracrypt(legacy=True, download=lambda u, d, t: seen.setdefault("url", u) or True,
                            verify=lambda p, s: pytest.fail("최신판 해시로 검사하면 안 됨"),
                            verify_legacy=lambda p, s: seen.setdefault("legacy", True),
                            run=lambda p, t: seen.setdefault("run", True))
    assert seen["url"] == vault.LEGACY_MSI_URL and "1.26.15" in seen["url"] and seen.get("run")


@pytest.mark.parametrize("major,build,legacy", [(10, 14393, True), (10, 17763, False), (10, 26100, False)])
def test_legacy_windows_threshold(monkeypatch, major, build, legacy):
    monkeypatch.setattr("syncnote.inventory.windows_version", lambda: WinVersion(major=major, build=build))
    assert vault.legacy_windows() is legacy


# ---------------------------------------------------------------------------
# 5) 문서 정정
# ---------------------------------------------------------------------------
def test_docs_no_longer_claim_qt_works_on_1607():
    doc = (ROOT / "docs" / "SCRIPTS.md").read_text(encoding="utf-8")
    assert "쓰는 Windows 기능은 1607 부터 있다는 보고가 있음" not in doc   # 틀린 옛 서술
    assert "정정(2026-12-26)" in doc
    assert "SetProcessDpiAwarenessContext" in doc and "1.26.15" in doc
