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
