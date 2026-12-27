"""테스트 공통 설정.

이 테스트들은 네트워크, 오디오 장치, 브라우저 없이 전부 돌아갑니다.
GitHub API 는 가짜 세션으로, 오디오 장치는 가짜 소스로 대체합니다.

바이트코드 주의
---------------
**PYTHONDONTWRITEBYTECODE=1 로 돌리세요.** 파일 수정 시각은 초 단위라,
편집이 같은 초에 몰리면 파이썬이 묵은 .pyc 를 그대로 씁니다. 그러면
고친 코드가 아니라 옛 코드가 돌고, 테스트가 거짓으로 통과합니다.
2026-11-12 에 실제로 당했습니다 — 경로 테스트 둘이 소스는 맞는데
실패했고, 그 직전에 돌린 변이 테스트 결과도 전부 믿을 수 없었습니다.

    PYTHONDONTWRITEBYTECODE=1 python -m pytest

CI(.github/workflows/tests.yml)와 scripts/_common.bat 에는 이미 켜 뒀습니다.
변이 테스트를 손으로 돌릴 때는 파일을 고친 뒤
    find . -name __pycache__ -type d -exec rm -rf {} +
까지 같이 하세요. conftest.py 에서 sys.dont_write_bytecode 를 켜는 것은
**늦습니다** — 그 시점에는 이미 .pyc 를 읽고 난 뒤입니다.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))


@pytest.fixture(scope="session", autouse=True)
def _quiet_logging():
    """로그가 테스트 출력을 덮지 않게 파일로만 보냅니다."""
    from syncnote.logging_setup import setup

    setup(Path(tempfile.mkdtemp()) / "logs", level="WARNING", console=False)


@pytest.fixture
def tmp(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def example_config_text() -> str:
    return (REPO / "config.example.toml").read_text(encoding="utf-8")


@pytest.fixture
def config_file(tmp: Path, example_config_text: str):
    """config.example.toml 을 바탕으로 설정 파일을 만듭니다.

    edits 는 (찾을 문자열, 바꿀 문자열) 쌍의 목록입니다. 찾을 문자열이
    예시 파일에 없으면 바로 실패합니다 — 예시 파일이 바뀌었는데 테스트가
    조용히 통과하는 상황을 막기 위해서입니다.
    """

    def _make(edits: list[tuple[str, str]] | None = None) -> Path:
        text = example_config_text
        text = text.replace('username = ""', 'username = "TESTID"', 1)
        text = text.replace('data_dir = ""', f'data_dir = "{tmp.as_posix()}/data"')
        text = text.replace('machine_label = ""', 'machine_label = "testpc"')
        for old_s, new_s in edits or []:
            assert old_s in text, f"치환 대상을 찾지 못했습니다: {old_s!r}"
            text = text.replace(old_s, new_s, 1)
        path = tmp / "config.toml"
        path.write_text(text, encoding="utf-8")
        return path

    return _make


# ---------------------------------------------------------------------------
# Qt: QApplication 은 테스트 세션 전체에 하나만, 끝까지 붙잡아 둡니다.
# ---------------------------------------------------------------------------
# 테스트 파일마다 `QApplication.instance() or QApplication([])` 를 모듈 범위
# fixture 로 두면, 앞 파일의 범위가 끝날 때 마지막 참조가 사라져 앱이 정리되고,
# 다음 파일이 남은 Qt 객체 위에서 새 앱을 만들며 접근 위반으로 죽었습니다
# (죽는 줄이 매번 달라 추적이 어려웠음). 여기서 하나를 만들어 계속 들고 있습니다.
_QT_APP = None


@pytest.fixture(scope="session")
def qt_app():
    pytest.importorskip("PySide6")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    global _QT_APP
    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


@pytest.fixture(autouse=True)
def _own_window_theme(tmp_path, monkeypatch):
    """화면 모드 선택을 진짜 사용자 설정에 쓰지 않고, 입힌 디자인이 다음 시험의 글자 폭·색을 바꾸지 않게."""
    try:
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication

        from syncnote import qt_theme
    except ImportError:
        yield
        return
    monkeypatch.setattr(qt_theme, "_store", lambda: QSettings(str(tmp_path / "window.ini"), QSettings.Format.IniFormat))
    app = QApplication.instance()
    was = (app.palette(), app.font(), app.style().objectName()) if app else None
    yield
    app = QApplication.instance()
    if app is not None and qt_theme._theme.table is not None:
        from PySide6.QtGui import QFont, QPalette
        qt_theme._theme.table = None
        app.setStyleSheet("")
        if was:
            app.setStyle(was[2])
        app.setPalette(was[0] if was else QPalette())
        app.setFont(was[1] if was else QFont())


@pytest.fixture(autouse=True)
def _no_setup_flow_in_tests(monkeypatch):
    """편집기 저장 뒤 설치·점검(setup.bat·pip install)을 테스트에서는 끔.
    그 흐름을 시험하는 테스트는 명령을 가짜로 바꾸고 직접 켭니다."""
    try:
        from syncnote.timetable import gui
    except ImportError:          # PySide6 없음(CI) — 해당 없음
        return
    monkeypatch.setattr(gui.TimetableWindow, "SETUP_AFTER_SAVE", False)


@pytest.fixture(autouse=True)
def _no_real_capture_tools(monkeypatch):
    """녹음 방법 사슬이 진짜 ffmpeg·SoX·arecord 를 부르지 않게(가짜 장치가 실제 마이크를 열었음).

    이 PC 에서는 이름 없는 가짜 장치가 실제 마이크를 ffmpeg 로 열었고, 리눅스 CI 에서는
    PulseAudio 'default' 를 열려다 실패해 엉뚱한 오류가 났습니다. 도구가 필요한 테스트는
    ffmpeg=/tool=/chain= 으로 직접 넣습니다.
    """
    from syncnote.recorder import dshow_mic

    monkeypatch.setattr(dshow_mic, "_ffmpeg", lambda: None)
    monkeypatch.setattr(dshow_mic, "_tool", lambda _name: None)


@pytest.fixture(autouse=True)
def _no_real_task_scheduler(monkeypatch):
    """모든 명령의 시작·doctor·편집기 저장이 실제 작업 스케줄러를 읽고 등록하지 않게.
    작업 확인을 시험하는 테스트(test_tasks.py)는 이 변수를 지우고 PowerShell 을 가짜로 바꿉니다."""
    monkeypatch.setenv("SYNCNOTE_NO_TASK_CHECK", "1")


@pytest.fixture(autouse=True)
def _no_real_stereo_mix(monkeypatch):
    """녹음기가 '스테레오 믹스' 트랙을 찾으려고 실제 사운드 장치를 열지 않게(이 PC 에는 그 장치가
    있을 수 있음). 그 트랙을 시험하는 테스트(test_stereo_mix_track.py)는 _sc 를 가짜로 바꾸고
    이 대역을 되돌립니다."""
    from syncnote.recorder import devices

    monkeypatch.setattr(devices, "_real_find_mix_source", devices.find_mix_source, raising=False)
    monkeypatch.setattr(devices, "find_mix_source", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _no_real_browser_or_board(monkeypatch):
    """드라이버 안내가 테스트에서 실제 Chromium 을 띄우거나 메인보드를 읽지 않게.
    시험하는 테스트는 직접 바꿉니다(test_stereo_mix_track.py)."""
    from syncnote.recorder import driver_help

    monkeypatch.setattr(driver_help, "_real_open_search", driver_help.open_search, raising=False)
    monkeypatch.setattr(driver_help, "_real_baseboard", driver_help.baseboard, raising=False)
    monkeypatch.setattr(driver_help, "open_search", lambda url: "")
    monkeypatch.setattr(driver_help, "baseboard", lambda: ("", ""))


@pytest.fixture(autouse=True)
def _no_real_incident_reports(monkeypatch):
    """테스트의 오류 로그가 실제 GitHub 이슈로 올라가지 않게(incidents.install 을 끔).
    이슈 보고를 시험하는 테스트(test_incidents.py)는 이 변수를 지우고 가짜 전송을 씁니다."""
    monkeypatch.setenv("SYNCNOTE_NO_INCIDENTS", "1")


@pytest.fixture(autouse=True)
def _not_on_github_actions(monkeypatch):
    """CI(GitHub Actions)도 GITHUB_ACTIONS=true 라, eclass.schedule.allowed() 가 늘 '저장 안 함' 이 되어
    교수명·수업 시간 시험이 CI 에서만 실패했음. 기본은 PC 처럼 두고, Actions 동작을 시험하는 테스트가 직접 켭니다."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.fixture(autouse=True)
def _no_real_vault_keyring(monkeypatch):
    """암호 컨테이너 키링 백업(vault.py)이 테스트에서 실제 Windows 자격 증명 관리자에 쓰지 않게.
    키링 동작을 시험하는 테스트는 vault._kr 를 가짜 키링으로 바꿉니다."""
    monkeypatch.setenv("SYNCNOTE_VAULT_KEYRING", "0")


@pytest.fixture(autouse=True)
def _no_real_handbook(monkeypatch):
    """테스트가 학교 홈페이지에 접속하지 않게. 수강편람 시험은 get 을 직접 넣습니다."""
    from syncnote.eclass import handbook

    def refuse(*_a, **_k):
        raise handbook.HandbookError("시험에서는 접속하지 않음")
    monkeypatch.setattr(handbook, "_get", refuse)
