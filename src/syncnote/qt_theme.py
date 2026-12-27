"""Windows 창의 색을 관리 서버 화면과 같게 — 시간표 편집기 · 수업 창 · Alfred 관리 창 · 보안 질문 창 공용. PySide6 가 있을 때만 import.

- 색 값은 admin_server/static/tokens.css 한 곳. .ui 와 qt_base.qss 에는 '다크' 값을 그대로 적습니다
  (Qt Designer 에서 바로 보이고 고칠 수 있게). 라이트일 때는 recolor() 가 같은 이름의 라이트 색으로 바꿉니다.
- 화면 모드는 자동(Windows 설정) · 라이트 · 다크. 두 창이 같은 선택을 씁니다.
- Windows 고대비 모드에서는 우리 색을 쓰지 않고 사용자가 고른 색을 그대로 씁니다.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from PySide6.QtCore import QDir, QEvent, QObject, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QWidget

HERE = Path(__file__).parent
MODES = {"auto": "자동", "light": "라이트", "dark": "다크"}
_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")


def _read() -> dict[str, dict[str, str]]:
    text = (HERE / "admin_server" / "static" / "tokens.css").read_text(encoding="utf-8")
    dark, light = (dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6});", x)) for x in text.split(":root[data-theme=light]"))
    return {"dark": dark, "light": {**dark, **light}}


TOKENS = _read()
# 다크 값 → 이름. 두 이름이 같은 값을 쓰면 바탕인지(background) 선·글자인지로 가름. shade 는 Qt 에서 안 씀.
_LINE = {v: k for k, v in reversed(TOKENS["dark"].items()) if k != "shade"}
_FILL = {**_LINE, TOKENS["dark"]["info-fill-2"]: "info-fill-2"}


class _Theme(QObject):
    changed = Signal()                  # 색이 바뀐 뒤. HTML 안에 색을 적은 화면은 이때 다시 그림

    def __init__(self) -> None:
        super().__init__()
        self.table: dict[str, str] | None = None
        self.busy = False


_theme = _Theme()
changed = _theme.changed


def _store() -> QSettings:
    return QSettings("sync-note", "window")


def mode() -> str:
    m = str(_store().value("theme", "auto"))
    return m if m in MODES else "auto"


def set_mode(m: str) -> None:
    _store().setValue("theme", m if m in MODES else "auto")
    apply(QApplication.instance())


def high_contrast() -> bool:
    """Windows '고대비'(대비 테마)가 켜져 있는지."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwFlags", wintypes.DWORD), ("scheme", wintypes.LPWSTR)]

    info = Info(cbSize=ctypes.sizeof(Info))
    ok = ctypes.windll.user32.SystemParametersInfoW(0x0042, info.cbSize, ctypes.byref(info), 0)   # SPI_GETHIGHCONTRAST
    return bool(ok and info.dwFlags & 1)


def _from_palette(pal: QPalette) -> dict[str, str]:
    """고대비: 사용자가 고른 색만으로."""
    r = QPalette.ColorRole
    pick = {"fill": r.Highlight, "on": r.HighlightedText, "text": r.WindowText, "bg": r.Window}

    def kind(name: str) -> str:
        if name.startswith("on-"):
            return "on"
        if name.startswith(("info-fill", "warn-fill")):
            return "fill"
        return "text" if "text" in name or "line" in name else "bg"
    out = {k: pal.color(pick[kind(k)]).name() for k in TOKENS["dark"]}
    out["text-off"] = pal.color(QPalette.ColorGroup.Disabled, r.WindowText).name()
    return out


def table() -> dict[str, str]:
    """지금 쓰는 색. apply() 전이면 창의 팔레트가 어두운지로 고름."""
    if _theme.table is not None:
        return _theme.table
    app = QApplication.instance()
    dark = app is not None and app.palette().color(QPalette.ColorRole.Base).lightness() < 128
    return TOKENS["dark" if dark else "light"]


def color(name: str) -> QColor:
    return QColor(table()[name])


def icon(name: str) -> QIcon:
    """alfred/icons 의 그림. 밝은 바탕에서는 진한 것."""
    light = color("bg").lightness() >= 128
    return QIcon(str(HERE / "alfred" / "icons" / f"{name}{'-light' if light else ''}.svg"))


def fill(html: str) -> str:
    """글 안의 var(--이름) 을 지금 색으로(Qt 의 HTML 은 CSS 변수를 모름)."""
    t = table()
    return re.sub(r"var\(--([\w-]+)\)", lambda m: t[m.group(1)], html)


def recolor(qss: str) -> str:
    """다크 값으로 적은 QSS 를 지금 색으로. 그림도 밝은 바탕용으로."""
    t = table()

    def decl(m: re.Match) -> str:
        names = _FILL if "background" in m.group(1) else _LINE
        return m.group(1) + ":" + _HEX.sub(lambda h: t.get(names.get(h.group(0).lower(), ""), h.group(0)), m.group(2))
    out = re.sub(r"([\w-]+)\s*:([^;{}]*#[^;{}]*)", decl, qss)
    if QColor(t["bg"]).lightness() >= 128:
        out = re.sub(r"url\(alfred:(\w+)\.svg\)", r"url(alfred:\1-light.svg)", out)
    return out


def _palette(t: dict[str, str]) -> QPalette:
    r, g = QPalette.ColorRole, QPalette.ColorGroup
    pal = QPalette(QColor(t["raised"]), QColor(t["bg"]))
    for role, name in ((r.Window, "bg"), (r.Base, "surface"), (r.AlternateBase, "raised"), (r.Button, "raised"), (r.ToolTipBase, "surface"),
                       (r.WindowText, "text"), (r.Text, "text"), (r.ButtonText, "text"), (r.ToolTipText, "text"),
                       (r.PlaceholderText, "text-2"), (r.Highlight, "info-fill"), (r.HighlightedText, "on-primary"),
                       (r.Link, "info-text"), (r.LinkVisited, "info-text")):
        pal.setColor(role, QColor(t[name]))
    for role in (r.WindowText, r.Text, r.ButtonText, r.PlaceholderText):
        pal.setColor(g.Disabled, role, QColor(t["text-off"]))
    return pal


def _system_dark(app: QApplication) -> bool:
    return app.styleHints().colorScheme() == Qt.ColorScheme.Dark


def apply(app: QApplication) -> None:
    """앱 전체에 디자인을 입힘. 창을 만들기 전에 한 번. 화면 모드나 Windows 설정이 바뀌면 다시 불림."""
    if _theme.busy:
        return
    _theme.busy = True
    try:
        QDir.setSearchPaths("alfred", [str(HERE / "alfred" / "icons")])     # QSS 의 url(alfred:check.svg)
        hints = app.styleHints()
        if not getattr(app, "_syncnote_theme", False):
            app._syncnote_theme = True
            hints.colorSchemeChanged.connect(lambda _s: apply(app))
        if high_contrast():
            app.setStyleSheet("")
            app.setPalette(QPalette())
            _theme.table = _from_palette(app.palette())
        else:
            m = mode()
            if hasattr(hints, "setColorScheme"):                            # Qt 6.8+: 제목 표시줄도 같이 바뀜
                hints.setColorScheme({"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}.get(m, Qt.ColorScheme.Unknown))
            dark = m == "dark" or (m == "auto" and _system_dark(app))
            _theme.table = TOKENS["dark" if dark else "light"]
            if app.style().objectName().lower() != "fusion":
                app.setStyle("Fusion")                                      # Windows 11 기본 스타일은 색을 일부만 받아들임
            font = QFont(app.font())
            font.setFamilies(["Malgun Gothic", "Apple SD Gothic Neo", "Noto Sans CJK KR", *font.families()])
            font.setPixelSize(13)
            app.setFont(font)
            app.setPalette(_palette(_theme.table))
            app.setStyleSheet(recolor((HERE / "qt_base.qss").read_text(encoding="utf-8")))
    finally:
        _theme.busy = False
    changed.emit()


class _NoWheel(QObject):
    def eventFilter(self, obj, e) -> bool:
        if e.type() == QEvent.Type.Wheel and not obj.hasFocus():
            e.ignore()                      # 받지 않으면 Qt 가 바깥 스크롤로 넘김
            return True
        return False


def no_wheel(widget: QWidget) -> QWidget:
    """창을 굴리다가 지나가는 숫자·목록 칸의 값이 바뀌지 않게. 눌러서 고른 칸에서는 그대로 됨."""
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    widget.installEventFilter(_NoWheel(widget))
    return widget


class _Follower(QObject):
    """widget 이 사라지면 같이 사라져 연결도 끊김(람다를 바로 이으면 지워진 창을 건드림)."""

    def __init__(self, widget: QWidget, fn) -> None:
        super().__init__(widget)
        self.fn = fn
        changed.connect(self.go)

    def go(self) -> None:
        self.fn()


def follow(widget: QWidget, fn) -> None:
    """지금 한 번, 그리고 화면 모드나 기기 설정이 바뀔 때마다 fn(). 색을 직접 넣은 곳에."""
    fn()
    widget._syncnote_follow = _Follower(widget, fn)


def mark(widget: QWidget, name: str, value: str) -> QWidget:
    """role · tone · note 같은 속성을 주고 모양을 다시 입힘."""
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
    return widget
