"""Windows 창의 색(qt_theme): 다크로 적고 라이트로 바꾸기, 화면 모드, 고대비."""

import re

import pytest

pytest.importorskip("PySide6")
from PySide6.QtGui import QColor, QPalette  # noqa: E402

from syncnote import qt_theme as T  # noqa: E402


@pytest.fixture
def app(qt_app):
    return qt_app


def test_light_recolors_by_name(app):
    T.set_mode("light")
    light, dark = T.TOKENS["light"], T.TOKENS["dark"]
    # 같은 다크 값(#c9a878)을 두 이름이 씀: 선은 info-line, 채움은 info-fill-2
    assert T.recolor("A { border-color:#c9a878; background:#c9a878; image:url(alfred:down.svg); }") == (
        f"A {{ border-color:{light['info-line']}; background:{light['info-fill-2']}; image:url(alfred:down-light.svg); }}")
    base = T.recolor((T.HERE / "qt_base.qss").read_text(encoding="utf-8"))
    ui = T.recolor((T.HERE / "alfred" / "admin_window.ui").read_text(encoding="utf-8"))
    assert not (set(re.findall(r"#[0-9a-f]{6}", base + ui)) - set(light.values())), "안 바뀐 색"
    T.set_mode("dark")
    text = (T.HERE / "qt_base.qss").read_text(encoding="utf-8")
    assert T.recolor(text) == text and T.color("bg") == QColor(dark["bg"])


def test_every_same_valued_pair_is_told_apart(app):
    """다크에서 값이 같은 이름이 늘면 recolor 가 잘못 고를 수 있음 — 그때 이 시험이 알림."""
    by: dict[str, set[str]] = {}
    for k, v in T.TOKENS["dark"].items():
        by.setdefault(v, set()).add(k)
    same = sorted(sorted(x) for x in by.values() if len(x) > 1)
    assert same == [["info-fill-2", "info-line"], ["inset", "shade"]]


def test_mode_is_remembered_and_repaints(app):
    seen = []
    T.changed.connect(lambda: seen.append(T.color("bg").name()))
    T.set_mode("dark")
    T.set_mode("light")
    assert T.mode() == "light" and seen[-1] == T.TOKENS["light"]["bg"] and T.TOKENS["dark"]["bg"] in seen
    assert app.palette().color(QPalette.ColorRole.Window).name() == T.TOKENS["light"]["bg"]
    T._store().setValue("theme", "이상한 값")
    assert T.mode() == "auto"


def test_auto_follows_windows(app, monkeypatch):
    monkeypatch.setattr(T, "_system_dark", lambda _a: True)
    T.set_mode("auto")
    assert T.color("bg").name() == T.TOKENS["dark"]["bg"]
    monkeypatch.setattr(T, "_system_dark", lambda _a: False)
    T.apply(app)
    assert T.color("bg").name() == T.TOKENS["light"]["bg"]


def test_high_contrast_keeps_the_users_colors(app, monkeypatch):
    T.set_mode("dark")
    monkeypatch.setattr(T, "high_contrast", lambda: True)
    T.apply(app)
    pal = app.palette()
    assert app.styleSheet() == "" and T.color("text") == pal.color(QPalette.ColorRole.WindowText)
    assert T.color("bad-bg") == pal.color(QPalette.ColorRole.Window)


def test_open_windows_follow_the_switch(app, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from syncnote.alfred import admin_gui as a
    from syncnote.timetable import gui
    from syncnote.timetable import model as M
    from syncnote.timetable.setup_flow import SetupFlow

    ac = SimpleNamespace(expect_account="", expect_device="", owner="o", repo="r")
    monkeypatch.setattr(a, "_load_config", lambda cp: (ac, tmp_path / "s.json", "o/r", "c", str(tmp_path)))
    monkeypatch.setattr(a, "required_missing", lambda ac: [])
    T.set_mode("dark")
    _app, w = a.build_window(None)
    cfg = tmp_path / "config.toml"
    M.save(cfg, M.Timetable([M.Course("자료구조", ["mon"], "09:00", "10:00")]))
    t = gui.TimetableWindow(cfg)
    f = SetupFlow(t, cfg)
    f._mark("install", "ok", "이미 설치됨")
    before = f.step_list.item(0).foreground().color()
    look = next(x.menu() for x in t.menuBar().actions()[2].menu().actions() if x.menu())
    next(x for x in look.actions() if x.text() == "라이트").trigger()
    bg = T.TOKENS["light"]["bg"]
    assert bg in w.ui.styleSheet() and T.TOKENS["dark"]["bg"] not in w.ui.styleSheet()
    assert t.scene.backgroundBrush().color().name() == T.TOKENS["light"]["surface"]
    assert f.step_list.item(0).foreground().color() != before and "이미 설치됨" in f.step_list.item(0).text()
    w.ui.findChild(object, "theme_box").activated.emit(2)
    assert T.mode() == "dark" and T.TOKENS["dark"]["bg"] in w.ui.styleSheet()
    for x in (f, t, w):
        x.close()


# --- 2026-12-27 전수 점검에서 찾은 것 -------------------------------------------------------
def _modal(app, fn, look):
    from PySide6.QtCore import QTimer
    got = []

    def go():
        d = app.activeModalWidget()
        try:
            got.append(look(d))
        finally:
            d.reject()
    QTimer.singleShot(30, go)
    fn()
    return got[0]


def _filled(b) -> bool:
    return b.grab().toImage().pixelColor(8, b.height() // 2) == T.color("info-fill")


def test_primary_button_is_filled_even_when_the_box_made_it(app):
    """QDialogButtonBox 가 만든 버튼은 이미 모양이 입혀져 있어 속성만 바꾸면 색이 안 들어갔음."""
    from PySide6.QtWidgets import QDialogButtonBox, QPlainTextEdit, QWidget

    from syncnote.timetable import gui
    T.set_mode("light")
    w = QWidget()

    def ok(d):
        for t in d.findChildren(QPlainTextEdit):
            t.setPlainText("5/5 어린이날")
        app.processEvents()
        return _filled(d.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok))
    assert _modal(app, lambda: gui.ask_holiday_paste(w), ok) and _modal(app, lambda: gui.ask_holiday(w), ok)


def test_calendar_weekends_are_not_pure_red(app):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDateEdit, QWidget

    from syncnote.timetable import gui
    T.set_mode("dark")
    w = QWidget()
    c = _modal(app, lambda: gui.ask_holiday(w), lambda d: d.findChild(QDateEdit).calendarWidget()
               .weekdayTextFormat(Qt.DayOfWeek.Sunday).foreground().color().name())
    assert c == T.TOKENS["dark"]["text-2"]


def test_wheel_does_not_change_a_value_while_scrolling(app):
    """칸은 안 바뀌고, 바깥 화면은 그대로 굴러가야 함. 눌러서 고른 칸에서는 바뀜."""
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit, QScrollArea, QSpinBox, QVBoxLayout, QWidget
    if not hasattr(QTest, "wheelEvent"):
        pytest.skip("이 PySide6 에는 QTest.wheelEvent 가 없음")
    area, body = QScrollArea(), QWidget()
    lay = QVBoxLayout(body)
    first, spin = QLineEdit(), T.no_wheel(QSpinBox())
    spin.setValue(5)
    lay.addWidget(first)
    lay.addWidget(spin)
    lay.addStretch(1)
    body.setMinimumHeight(900)
    area.setWidget(body)
    area.resize(200, 200)
    area.show()
    first.setFocus()
    app.processEvents()

    def wheel():
        QTest.wheelEvent(area.windowHandle(), QPointF(spin.mapTo(area, QPoint(5, 5))), QPoint(0, -120))
        app.processEvents()
    wheel()
    assert spin.value() == 5 and area.verticalScrollBar().value() > 0
    area.verticalScrollBar().setValue(0)
    spin.setFocus()
    wheel()
    assert spin.value() == 4
    area.close()


def test_alfred_window_scrolls_instead_of_squashing(app, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QLineEdit

    from syncnote.alfred import admin_gui as a
    ac = SimpleNamespace(expect_account="", expect_device="", owner="o", repo="r")
    monkeypatch.setattr(a, "_load_config", lambda cp: (ac, tmp_path / "s.json", "o/r", "c", str(tmp_path)))
    monkeypatch.setattr(a, "required_missing", lambda ac: ["expect_account"])
    _app, w = a.build_window(None)
    w.show()
    w.resize(900, 480)
    app.processEvents()
    for n in ("profile_edit", "acc_edit", "dev_edit"):
        e = w.ui.findChild(QLineEdit, n)
        assert e.height() >= e.minimumHeight() and e.parentWidget().rect().contains(e.geometry()), n
    assert w.centralWidget().verticalScrollBar().maximum() > 0
    w.close()


def test_settings_titles_are_words():
    from pathlib import Path

    from syncnote import settings_schema as S
    from syncnote.timetable.config_wizard import _plain
    secs = {s.path: s for s in S.parse((Path(__file__).parents[1] / "config.example.toml").read_text(encoding="utf-8"))}
    assert all(any(ch.isalnum() for ch in s.title) and "───" not in s.title + s.doc for s in secs.values())
    assert secs["stream"].title.startswith("실시간 오디오 송출") and "이슈" in secs["incidents"].title
    assert secs["admin_server"].title.startswith("상시 관리 서버") and secs["alfred"].title.startswith("Alfred 카메라")
    assert _plain("뒤부터 **1분마다** 합니다") == "뒤부터 1분마다 합니다"
    assert _plain("**/a, **/b") == "**/a, **/b"


def test_windows_already_open_follow_the_device(app, monkeypatch, tmp_path):
    """켜 둔 채로 Windows 가 라이트 → 다크로 바뀌면: 색을 직접 넣은 곳(보안 질문 창·달력·선택 상자)까지."""
    from types import SimpleNamespace

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QCalendarWidget

    from syncnote.admin_server import recovery_window
    from syncnote.alfred import admin_gui as a
    from syncnote.timetable import gui
    device = {"dark": False}
    monkeypatch.setattr(T, "_system_dark", lambda _a: device["dark"])
    monkeypatch.setattr(a, "_load_config", lambda cp: (SimpleNamespace(expect_account="", expect_device="", owner="o", repo="r"),
                                                       tmp_path / "s.json", "o/r", "c", str(tmp_path)))
    monkeypatch.setattr(a, "required_missing", lambda ac: [])
    T.set_mode("auto")
    ask, cal = recovery_window.make_answer(["하나?"]), QCalendarWidget()
    gui._style_calendar(cal)
    _app, w = a.build_window(None)
    sunday = lambda: cal.weekdayTextFormat(Qt.DayOfWeek.Sunday).foreground().color().name()  # noqa: E731
    light, dark = T.TOKENS["light"], T.TOKENS["dark"]
    assert light["bg"] in ask.styleSheet() and sunday() == light["text-2"]
    device["dark"] = True
    app.styleHints().colorSchemeChanged.emit(Qt.ColorScheme.Dark)       # Windows 가 바뀌면 Qt 가 내는 신호
    assert dark["bg"] in ask.styleSheet() and light["bg"] not in ask.styleSheet()
    assert sunday() == dark["text-2"] and dark["bg"] in w.ui.styleSheet()
    T.set_mode("light")
    assert w.ui.findChild(object, "theme_box").currentText() == "라이트"
    device["dark"] = False
    device["dark"] = True
    app.styleHints().colorSchemeChanged.emit(Qt.ColorScheme.Dark)
    assert T.color("bg").name() == light["bg"], "직접 고른 모드는 기기 설정보다 우선"


def test_followers_die_with_their_window(app):
    import shiboken6
    from PySide6.QtWidgets import QWidget
    seen, w = [], QWidget()
    T.follow(w, lambda: seen.append(1))
    shiboken6.delete(w)
    T.set_mode("dark")
    assert seen == [1]
