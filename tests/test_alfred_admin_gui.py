"""Alfred 관리 창의 순수 헬퍼(명령 조립·환경·필수검사) 테스트.

PySide6 없이 돌도록 모듈 최상위는 Qt 를 import 하지 않는다(헬퍼만 가져옴). Qt 스모크는
PySide6 있을 때만(offscreen) 창을 만들어 크래시 없는지 확인.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

from syncnote.alfred import admin_gui as a


def test_alfred_argv_login_flags():
    argv = a.alfred_argv("login", config="c.toml", copy_profile=True,
                         chrome_profile="Profile 2", wait=45)
    assert argv[:3] == [sys.executable, "-m", "syncnote.alfred"]
    assert "--config" in argv and "c.toml" in argv
    assert argv[argv.index("login") + 1] == "--real-chrome"
    assert "--copy-profile" in argv
    assert argv[argv.index("--chrome-profile"):
                                                      argv.index("--chrome-profile") + 2] == ["--chrome-profile", "Profile 2"]
    assert argv[argv.index("--wait"):argv.index("--wait") + 2] == ["--wait", "45"]


def test_alfred_argv_login_default_profile_omitted():
    argv = a.alfred_argv("login", chrome_profile="Default", copy_profile=False)
    assert "--chrome-profile" not in argv   # 기본 프로필은 플래그 생략
    assert "--copy-profile" not in argv


def test_alfred_argv_verify_and_view():
    v = a.alfred_argv("verify-session", state="s.json", expect_account="a@b.com",
                      expect_device="dev1")
    assert v[3] == "verify-session"
    assert v[4:6] == ["--state", "s.json"]
    assert "--expect-account" in v and "a@b.com" in v
    assert "--expect-device" in v and "dev1" in v
    w = a.alfred_argv("view", state="s.json", minutes=2)
    assert "view" in w and "--headful" in w and w[w.index("--minutes"):w.index("--minutes") + 2] == \
        ["--minutes", "2"]


def test_alfred_argv_secret_and_upload():
    s = a.alfred_argv("session-secret", repo="o/r")
    assert s[3:] == ["session-secret", "--set", "--repo", "o/r"]
    assert a.alfred_argv("upload", dry_run=True)[-1] == "--dry-run"
    assert "--dry-run" not in a.alfred_argv("upload", dry_run=False)


def test_alfred_argv_unknown_raises():
    try:
        a.alfred_argv("nope")
    except ValueError:
        pass
    else:
        raise AssertionError("알 수 없는 액션은 ValueError 여야 함")


def test_gh_workflow_argv():
    assert a.gh_workflow_argv("o/r", 5, False) == [
        "gh", "workflow", "run", "alfred-cloud-capture.yml", "--repo", "o/r",
        "-f", "minutes=5", "-f", "dry_run=false"]
    assert a.gh_workflow_argv("o/r", 2, True)[-1] == "dry_run=true"


def test_timetable_edit_argv():
    assert a.timetable_edit_argv() == [sys.executable, "-m", "syncnote", "timetable", "edit"]


def test_child_env_sets_src_and_utf8(tmp_path):
    env = a.child_env(tmp_path)
    assert env["PYTHONPATH"] == str(tmp_path / "src")
    assert env["PYTHONUTF8"] == "1"
    assert env["PYTHONIOENCODING"] == "utf-8"


def test_required_missing():
    off = SimpleNamespace(enabled=False, expect_account="", expect_device="")
    assert a.required_missing(off) == []            # 꺼져 있으면 경고 없음
    both = SimpleNamespace(enabled=True, expect_account="a", expect_device="d")
    assert a.required_missing(both) == []
    one = SimpleNamespace(enabled=True, expect_account="", expect_device="d")
    assert a.required_missing(one) == ["expect_account"]
    none = SimpleNamespace(enabled=True, expect_account="", expect_device="")
    assert a.required_missing(none) == ["expect_account", "expect_device"]


def test_repo_root_points_at_repo():
    root = a.repo_root()
    assert (root / "src" / "syncnote" / "alfred" / "admin_gui.py").exists()


def test_qt_window_builds_offscreen(tmp_path, monkeypatch):
    """PySide6 있으면 offscreen 으로 창을 만들어 크래시 없는지(렌더 X)."""
    import pytest
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    # 임시 config 로 관대 로드(없어도 기본값).
    rc = a.run(config_path=None, _exec=False)
    assert rc == 0


# --- admin_window.ui (Qt Designer 로 편집하는 화면 파일) ---------------------------
import re  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402


def _ui_text() -> str:
    return a.UI_FILE.read_text(encoding="utf-8")


def test_ui_file_has_every_widget_the_code_finds():
    import xml.etree.ElementTree as ET

    names = {w.get("name") for w in ET.parse(a.UI_FILE).getroot().iter("widget")}
    assert set(a.REQUIRED_WIDGETS) <= names, set(a.REQUIRED_WIDGETS) - names


def test_icons_are_clean_and_packaged():
    for n in ("check.svg", "up.svg", "down.svg"):
        svg = (a.ICON_DIR / n).read_text(encoding="utf-8")
        assert f"url(alfred:{n})" in _ui_text()
        light = (a.ICON_DIR / n.replace(".", "-light.")).read_text(encoding="utf-8")
        assert re.sub("#[0-9a-f]{6}", "", light) == re.sub("#[0-9a-f]{6}", "", svg) and light != svg    # 색만 다름
        assert "<script" not in svg and "metadata" not in svg and len(svg) < 400   # 출처 메타데이터 없이 선만
    toml = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert '"syncnote.alfred" = ["*.ui", "icons/*.svg"]' in toml


def test_style_fixes_from_review_are_in_the_ui():
    q = _ui_text()
    assert 'QPushButton#upload_btn[live="true"]:disabled' in q     # 잠겨도 켜진 색으로 보이던 것
    assert 'QFrame#sessionBar[state="failed"]' in q                # 점검 실패인데 막대가 초록이던 것
    src = (a.UI_FILE.parent / "admin_gui.py").read_text(encoding="utf-8")
    assert "PRIMARY_QSS" not in src and "QGroupBox(" not in src


@pytest.mark.parametrize("name,running,session,verified,want", [
    ("login_btn", False, False, False, True),
    ("verify_btn", False, False, False, False),      # 세션이 있어야
    ("view_btn", False, True, False, True),
    ("secret_btn", False, True, False, False),       # 신원 게이트: 점검 통과 전엔 잠김
    ("secret_btn", False, True, True, True),
    ("cloud_btn", False, False, False, True),        # 이미 올린 시크릿으로 돌 수 있음
    ("upload_btn", True, True, True, False),         # 실행 중엔 모두 잠김
])
def test_button_enabled_rules(name, running, session, verified, want):
    assert a.button_enabled(name, running=running, session=session, verified=verified) is want


def test_session_bar_state_and_next_step():
    assert a.session_bar_state(session=False, verify_failed=True) == "missing"
    assert a.session_bar_state(session=True, verify_failed=True) == "failed"
    assert a.session_bar_state(session=True, verify_failed=False) == "ok"
    assert a.next_step(set()) == 1 and a.next_step({1, 2}) == 3 and a.next_step({1, 2, 3, 4}) is None


@pytest.fixture
def window(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from types import SimpleNamespace

    sess = tmp_path / "alfred_session.json"
    ac = SimpleNamespace(expect_account="", expect_device="", owner="o", repo="r")
    monkeypatch.setattr(a, "_load_config", lambda cp: (ac, sess, "o/r", "(기본 config.toml)", str(tmp_path)))
    monkeypatch.setattr(a, "required_missing", lambda ac: [])
    _app, w = a.build_window(None)
    yield w, sess
    w.close()


def test_session_state_is_reread_on_every_refresh(window):
    w, sess = window
    assert w.session_bar.property("state") == "missing" and not w.actions_["verify_btn"].isEnabled()
    sess.write_text("{}", encoding="utf-8")                 # 1단계가 세션을 저장함
    w._refresh()
    assert w.session_bar.property("state") == "ok" and w.actions_["verify_btn"].isEnabled()
    assert w.cards[1].property("state") == "done" and w.cards[2].property("state") == "next"


def test_verify_failure_turns_bar_amber_and_keeps_secret_locked(window):
    w, sess = window
    sess.write_text("{}", encoding="utf-8")
    w.step = 2
    w._settle(False)
    assert w.session_bar.property("state") == "failed" and "점검 실패" in w.sess_state.text()
    assert w.cards[2].property("state") == "failed" and not w.actions_["secret_btn"].isEnabled()
    w.step = 2
    w._settle(True)
    assert w.session_bar.property("state") == "ok" and w.actions_["secret_btn"].isEnabled()


def test_dry_run_switch_shows_real_actions(window):
    w, _ = window
    w.dry_cb.setChecked(False)
    assert w.actions_["cloud_btn"].text() == "녹화하고 업로드" and w.actions_["upload_btn"].property("live") == "true"
    w.dry_cb.setChecked(True)
    assert w.actions_["upload_btn"].text() == "조각 업로드 (시험)"


def test_running_locks_actions_and_secret_handler_double_checks(window):
    w, sess = window
    sess.write_text("{}", encoding="utf-8")
    w.proc = object()
    w._refresh()
    assert not any(b.isEnabled() for b in w.actions_.values()) and w.stop_btn.isEnabled()
    assert w.pill.property("state") == "running"
    w.proc = None
    w.on_secret()                                            # 잠김을 우회해 불러도 점검 전이면 거절
    assert "2단계 세션 점검을 먼저" in w.log.toPlainText()


def test_stop_button_kills_a_real_running_job(window):
    import sys
    import time

    from PySide6.QtCore import QCoreApplication

    w, _ = window
    w._start([sys.executable, "-c", "import time; time.sleep(30)"], "오래 걸리는 작업", step=4)
    assert w.cards[4].property("state") == "running" and w.stop_btn.isEnabled()
    t0 = time.time()
    while w.proc is not None and w.proc.state().name != "Running" and time.time() - t0 < 10:
        QCoreApplication.processEvents()
    w.on_stop()
    while w.proc is not None and time.time() - t0 < 15:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    assert w.proc is None, "중지 뒤에도 작업이 끝나지 않음"
    assert w.cards[4].property("state") == "failed" and w.pill.property("state") == "idle"
    assert "중지 요청" in w.log.toPlainText() and not w.stop_btn.isEnabled()


# --- 작업 가능 영역(화면 − 작업 표시줄)에 창 맞추기 — 시간표 편집기와 같은 ScreenKeeper --------
def test_window_is_kept_in_the_work_area_like_the_timetable_editor(window):
    from syncnote.qt_screen import ScreenKeeper

    w, _ = window
    keeper = getattr(w, "_screen_keeper", None)
    assert isinstance(keeper, ScreenKeeper)
    want = keeper.want
    assert (want.width(), want.height()) == a.PREFERRED_SIZE_WH
    src = (a.UI_FILE.parent / "admin_gui.py").read_text(encoding="utf-8")
    assert "self.resize(920, 820)" not in src                 # 고정 크기로 열지 않음


def test_content_fits_small_laptop_screens(window):
    w, _ = window
    lay = w.centralWidget().layout().minimumSize()
    # 1024×768·1366×768 노트북: 작업 표시줄·제목줄을 빼도 들어가야 함(예전엔 세션 경로 때문에 폭 1043)
    assert lay.width() <= 1000 and lay.height() <= 690, lay.toTuple()
    assert w.minimumSize().height() <= 690


def test_long_session_path_is_elided_not_forcing_width(window):
    w, sess = window
    lbl = w.centralWidget().findChild(object, "sess_lbl")
    lbl.resize(120, lbl.height())
    lbl._elider.apply()
    assert "…" in lbl.text() and str(sess) in lbl.toolTip()


def test_timetable_editor_still_exports_the_same_names():
    pytest.importorskip("PySide6")
    from syncnote import qt_screen
    from syncnote.timetable import gui

    assert gui.ScreenKeeper is qt_screen.ScreenKeeper and gui.fit_rect is qt_screen.fit_rect
