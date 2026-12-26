"""창을 '작업 가능한 영역'(화면 − 작업 표시줄) 안에 두기 — 시간표 편집기·Alfred 관리 창 등 모든 최상위 창 공용.

timetable/gui.py 에 있던 것을 옮김(그쪽은 같은 이름을 다시 내보냄). PySide6 가 있을 때만 import 하세요.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QScreen
from PySide6.QtWidgets import QWidget

# 기기마다 화면 크기·배율·작업 표시줄 위치가 달라, 고정 크기(예: 높이 900)
# 로 열면 작은 노트북에서 창 아래가 작업 표시줄 뒤로 넘어갑니다. 크기를
# 고정하지 않고, 사용 가능한 영역(availableGeometry = 화면 - 작업 표시줄)에
# 맞춰 줄이고 그 안으로 되돌립니다.
FIT_MARGIN = 8          # 영역 가장자리와 띄울 여백(px)
FIT_START_RATIO = 0.92  # 처음 열 때 영역의 이 비율까지만 차지


def fit_rect(frame: QRect, avail: QRect, margin: int = FIT_MARGIN) -> QRect:
    """frame(창 테두리 포함)을 avail 안에 들어가게 한 사각형.

    너무 크면 먼저 줄이고, 그다음 밖으로 나간 만큼만 안으로 밉니다. 이미
    안에 있으면 그대로 돌려줍니다(사용자가 둔 자리를 존중).
    """
    room = avail.adjusted(margin, margin, -margin, -margin)
    if room.width() <= 0 or room.height() <= 0:
        room = QRect(avail)
    w = min(frame.width(), room.width())
    h = min(frame.height(), room.height())
    x = min(max(frame.x(), room.left()), room.right() - w + 1)
    y = min(max(frame.y(), room.top()), room.bottom() - h + 1)
    return QRect(x, y, w, h)


def start_rect(want: QSize, avail: QRect, chrome: QSize = QSize(0, 0)) -> QRect:
    """처음 열 때의 창 테두리 사각형: 원하는 크기를 영역 비율로 줄여 가운데."""
    w = min(want.width() + chrome.width(), int(avail.width() * FIT_START_RATIO))
    h = min(want.height() + chrome.height(), int(avail.height() * FIT_START_RATIO))
    return QRect(avail.x() + (avail.width() - w) // 2, avail.y() + (avail.height() - h) // 2, w, h)


class ScreenKeeper(QObject):
    """최상위 창 하나를 사용 가능한 영역 안에 붙잡아 둡니다.

    - 처음 보일 때: 원하는 크기를 영역에 맞춰 줄이고 가운데로(want 를 준 경우).
    - 옮기거나 크기를 바꾼 뒤: 마우스를 놓고 잠깐 뒤 영역 밖이면 되돌립니다.
      끄는 도중에는 건드리지 않습니다(사용자와 싸우지 않게).
    - 다른 모니터로 옮기거나 해상도·작업 표시줄이 바뀌어도 다시 맞춥니다.
    - 최대화·전체 화면·최소화 상태는 OS 가 관리하므로 손대지 않습니다.
    """

    DELAY_MS = 250

    def __init__(self, win: QWidget, want: QSize | Callable[[], QSize] | None = None) -> None:
        super().__init__(win)            # Qt 부모 = 창. 창 참조는 parent() 로만 얻음
        self.want = want
        self._placed = False
        self._screen: QScreen | None = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(self.DELAY_MS)
        self.timer.timeout.connect(self.check)
        # 창이 이 객체를 붙잡게 합니다(안 그러면 PySide 가 파이썬 쪽을 정리해
        # eventFilter 가 속성 없는 객체로 불림 — 실제로 났음). 반대로 이 객체는
        # 창을 속성으로 들지 않습니다: 서로 붙잡으면 순환 참조가 되고, GC 가 그것을
        # 아무 때나 치우면서 Qt 의 부모·자식 정리와 엇갈려 접근 위반으로 죽었습니다.
        win._screen_keeper = self
        win.installEventFilter(self)

    # 창마다 하나. 이미 있으면 그것을 돌려줍니다.
    @classmethod
    def attach(cls, win: QWidget,
               want: QSize | Callable[[], QSize] | None = None) -> ScreenKeeper:
        k = getattr(win, "_screen_keeper", None)
        return k if isinstance(k, ScreenKeeper) else cls(win, want)

    @property
    def win(self) -> QWidget | None:
        return self.parent()

    def eventFilter(self, obj, event) -> bool:
        if "want" not in self.__dict__:   # 정리 중인 객체 — 아무것도 안 함
            return False
        win = self.win
        if win is None:
            return False
        t = event.type()
        if obj is win:
            if t == QEvent.Type.Show:
                self._hook_screen()
                if not self._placed:
                    self._placed = True
                    self.place_initial()
                else:
                    self.check()
            elif t in (QEvent.Type.Move, QEvent.Type.Resize):
                self.timer.start()
        return False

    def _avail(self) -> QRect:
        fr = self.win.frameGeometry()
        screen = QGuiApplication.screenAt(fr.center()) or self.win.screen() \
            or QGuiApplication.primaryScreen()
        return screen.availableGeometry()

    def _hook_screen(self) -> None:
        handle = self.win.windowHandle()
        if handle is not None:
            try:
                handle.screenChanged.connect(self._on_screen, Qt.ConnectionType.UniqueConnection)
            except (RuntimeError, TypeError):
                pass
            self._on_screen(handle.screen())

    def _on_screen(self, screen: QScreen | None) -> None:
        if screen is self._screen:
            return
        if self._screen is not None:
            try:
                self._screen.availableGeometryChanged.disconnect(self._on_avail)
            except (RuntimeError, TypeError):
                pass
        self._screen = screen
        if screen is not None:
            screen.availableGeometryChanged.connect(self._on_avail)
        self.timer.start()

    def _on_avail(self, _rect: QRect) -> None:
        self.timer.start()

    def _chrome(self) -> tuple[int, int, int, int]:
        """창 테두리·제목줄 두께 (왼, 위, 오른, 아래)."""
        fr, g = self.win.frameGeometry(), self.win.geometry()
        return (g.left() - fr.left(), g.top() - fr.top(),
                fr.right() - g.right(), fr.bottom() - g.bottom())

    def _apply(self, frame: QRect) -> None:
        left, top, right, bottom = self._chrome()
        self.win.resize(max(1, frame.width() - left - right),
                        max(1, frame.height() - top - bottom))
        # 최소 크기 때문에 덜 줄었을 수 있습니다. 실제 크기로 자리를 다시 잡되,
        # 그래도 영역보다 크면 제목줄·왼쪽 위가 보이도록 왼쪽 위에 붙입니다
        # (제목줄이 화면 밖이면 사용자가 창을 다시 끌어올 수 없습니다).
        real = QRect(frame.topLeft(), self.win.frameGeometry().size())
        self.win.move(self._position(real))   # 최상위 창의 move 는 테두리 기준

    def _position(self, frame: QRect) -> QPoint:
        room = self._avail().adjusted(FIT_MARGIN, FIT_MARGIN, -FIT_MARGIN, -FIT_MARGIN)
        x = max(room.left(), min(frame.x(), room.right() - frame.width() + 1))
        y = max(room.top(), min(frame.y(), room.bottom() - frame.height() + 1))
        return QPoint(x, y)

    def place_initial(self) -> None:
        if self.want is None:
            self.check()
            return
        if self._skip():
            return
        # want 가 함수면 지금(레이아웃이 잡힌 뒤) 계산합니다 — 글자 실제 폭을 재려고.
        want = self.want() if callable(self.want) else self.want
        left, top, right, bottom = self._chrome()
        self._apply(start_rect(want, self._avail(), QSize(left + right, top + bottom)))

    def _skip(self) -> bool:
        w = self.win
        if w is None:
            return True
        return (not w.isVisible() or w.isMaximized() or w.isFullScreen() or w.isMinimized())

    def check(self) -> bool:
        """영역 밖이면 되돌림. 되돌렸으면 True."""
        if self._skip():
            return False
        if QGuiApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self.timer.start()          # 아직 끄는 중 — 놓을 때까지 기다림
            return False
        fr = self.win.frameGeometry()
        new = fit_rect(fr, self._avail())
        if new == fr:
            return False
        # 더 줄일 수 없는 창(최소 크기)이 이미 '가능한 최선' 자리에 있으면
        # 아무것도 안 합니다. 안 그러면 같은 이동을 끝없이 되풀이합니다.
        mins = self.win.minimumSizeHint().expandedTo(self.win.minimumSize())
        left, top, right, bottom = self._chrome()
        cant_shrink = (new.width() - left - right < mins.width()
                       or new.height() - top - bottom < mins.height())
        if cant_shrink and self._position(fr) == fr.topLeft() \
                and fr.width() - left - right <= max(mins.width(), new.width())  \
                and fr.height() - top - bottom <= max(mins.height(), new.height()):
            return False
        before = QRect(fr)
        self._apply(new)
        return self.win.frameGeometry() != before
