"""Alfred 관리 창(PySide6) — Alfred 클라우드 녹화 운영 루프를 버튼으로.

scripts/alfred_admin.bat 로 실행합니다(관리자 권한 원칙, best-effort). 모든 동작은 이미 있는
`python -m syncnote.alfred <명령>` 을 **하위프로세스**로 돌리고 출력은 로그창에 실시간 표시합니다
(login=Chrome/Playwright, record=ffmpeg 처럼 장시간·취소 가능해야 하므로 인프로세스가 아님).

PySide6 는 run() 안에서만 import 합니다 — 아래 순수 헬퍼(명령 조립·환경)는 Qt 없이 테스트됩니다.
시크릿 값은 창에 뜨지 않습니다(session-secret/gh 가 stdin 처리). 신원 ID 는 verify-session 이 마스킹.

화면 배치·문구·색은 admin_window.ui(Qt Designer 로 편집: pyside6-designer src/syncnote/alfred/admin_window.ui),
이 파일은 동작(버튼 연결·하위프로세스·로그·확인창)만 맡습니다 — timetable/course_dialog.ui 와 같은 방식.
UX: 1→4 단계를 세로 순서로, 다음에 할 단계의 버튼만 채움색으로. 단계 상태(대기·다음·실행 중·완료·실패)를 카드 테두리와
번호 배지로, 작업이 끝날 때마다 세션 파일을 다시 읽어 화면 전체를 맞춤(예전엔 창을 열 때 한 번만 읽어 '세션 없음'과
로그의 '세션 파일 있음'이 같이 보였음). 세션이 없으면 세션을 읽는 버튼을 잠그고, 시크릿 업로드는 2단계 점검을
통과해야 열림(신원 게이트). dry-run 을 끄면 버튼 글자·색이 '실제'로 바뀜.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

WORKFLOW_FILE = "alfred-cloud-capture.yml"


def repo_root() -> Path:
    """레포 루트 = src/syncnote/alfred/admin_gui.py 에서 3단계 위."""
    return Path(__file__).resolve().parents[3]


def child_env(repo: Path | None = None) -> dict[str, str]:
    """하위프로세스 환경 — PYTHONPATH=src(설치 안 함), UTF-8 강제(cp949 캡처 깨짐 방지)."""
    repo = Path(repo) if repo else repo_root()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo / "src")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def alfred_base(config: str | None = None) -> list[str]:
    argv = [sys.executable, "-m", "syncnote.alfred"]
    if config:
        argv += ["--config", str(config)]
    return argv


def alfred_argv(action: str, *, config: str | None = None, state: str | None = None,
                copy_profile: bool = False, chrome_profile: str = "Default",
                wait: float | int | None = None, expect_account: str = "",
                expect_device: str = "", minutes: float | int | None = None,
                repo: str = "", dry_run: bool = False) -> list[str]:
    """`python -m syncnote.alfred <action>` 인자 목록을 액션별로 조립."""
    argv = alfred_base(config)
    if action == "doctor":
        argv += ["doctor"]
    elif action == "login":
        argv += ["login", "--real-chrome"]
        if copy_profile:
            argv += ["--copy-profile"]
        if chrome_profile and chrome_profile != "Default":
            argv += ["--chrome-profile", chrome_profile]
        if wait:
            argv += ["--wait", str(wait)]
    elif action == "verify-session":
        argv += ["verify-session"]
        if state:
            argv += ["--state", str(state)]
        if expect_account:
            argv += ["--expect-account", expect_account]
        if expect_device:
            argv += ["--expect-device", expect_device]
    elif action == "view":
        argv += ["view", "--headful"]
        if state:
            argv += ["--state", str(state)]
        if minutes:
            argv += ["--minutes", str(minutes)]
        if expect_account:
            argv += ["--expect-account", expect_account]
        if expect_device:
            argv += ["--expect-device", expect_device]
    elif action == "session-secret":
        argv += ["session-secret", "--set"]
        if repo:
            argv += ["--repo", repo]
    elif action == "upload":
        argv += ["upload"]
        if dry_run:
            argv += ["--dry-run"]
    else:
        raise ValueError(f"알 수 없는 액션: {action}")
    return argv


def timetable_edit_argv() -> list[str]:
    """설정 편집기(시간표 편집기) — [alfred] 필수 설정도 여기서 채웁니다."""
    return [sys.executable, "-m", "syncnote", "timetable", "edit"]


def gh_workflow_argv(repo: str, minutes: float | int, dry_run: bool) -> list[str]:
    """클라우드 녹화 워크플로 수동 실행(gh)."""
    return ["gh", "workflow", "run", WORKFLOW_FILE, "--repo", repo,
            "-f", f"minutes={minutes}", "-f", f"dry_run={'true' if dry_run else 'false'}"]


def required_missing(ac) -> list[str]:
    """enabled=true 인데 비어 있는 신원 필수값 이름(경고용). 둘 다 있으면 빈 목록."""
    if not getattr(ac, "enabled", False):
        return []
    return [n for n, v in (("expect_account", getattr(ac, "expect_account", "")),
                           ("expect_device", getattr(ac, "expect_device", ""))) if not v]


def _load_config(config_path: str | None):
    """(ac, session_path, repo, config_display, data_dir) 를 돌려줌 — 관대 로드."""
    from .. import config as _config
    from ..paths import Layout
    from .config import AlfredConfig
    cfg = _config.load(config_path, lenient=True)
    layout = Layout(cfg.data_dir)
    ac = AlfredConfig.from_cfg(cfg)
    session_path = Path(layout.state) / "alfred_session.json"
    repo = f"{ac.owner}/{ac.repo}" if ac.owner and ac.repo else ""
    cfg_display = str(config_path) if config_path else "(기본 config.toml)"
    return ac, session_path, repo, cfg_display, str(cfg.data_dir)


UI_FILE = Path(__file__).with_name("admin_window.ui")
ICON_DIR = Path(__file__).with_name("icons")
STEPS = (1, 2, 3, 4)
PREFERRED_SIZE_WH = (920, 820)      # 원하는 크기 — 실제로는 작업 영역에 맞춰 줄어듦

# admin_window.ui 에서 찾는 위젯. 이름을 바꾸면 창이 동작하지 않습니다(테스트가 확인).
ACTION_BUTTONS = ("login_btn", "verify_btn", "secret_btn", "cloud_btn",
                  "doctor_btn", "view_btn", "upload_btn", "settings_btn", "folder_btn")
REQUIRED_WIDGETS = (
    "pill", "sessionBar", "sess_state", "sess_lbl", "info_lbl", "miss_banner",
    "copy_cb", "profile_edit", "wait_spin", "acc_edit", "dev_edit", "min_spin", "dry_cb",
    "log", "stop_btn", "clear_btn", "copy_btn", "theme_box",
    *ACTION_BUTTONS,
    *(f"step{n}" for n in STEPS), *(f"step{n}_badge" for n in STEPS),
)
# 저장된 세션 파일을 읽는 동작 — 세션이 있어야 켬. 4단계(클라우드)는 이미 올린 시크릿으로도 돌아 무관.
NEEDS_SESSION = frozenset({"verify_btn", "secret_btn", "view_btn"})
# 신원 게이트: 2단계 점검을 통과해야 켬(엉뚱한 계정·카메라 세션을 시크릿으로 올리지 않게).
NEEDS_VERIFIED = frozenset({"secret_btn"})


def next_step(done: set[int]) -> int | None:
    """아직 끝나지 않은 첫 단계(강조할 단계). 모두 끝났으면 None."""
    return next((n for n in STEPS if n not in done), None)


def button_enabled(name: str, *, running: bool, session: bool, verified: bool) -> bool:
    """버튼을 켤지(순수 함수 — Qt 없이 테스트)."""
    if running:
        return False
    if name in NEEDS_SESSION and not session:
        return False
    return not (name in NEEDS_VERIFIED and not verified)


def session_bar_state(*, session: bool, verify_failed: bool) -> str:
    """세션 막대 상태: missing | failed(세션은 있으나 점검 실패) | ok."""
    if not session:
        return "missing"
    return "failed" if verify_failed else "ok"


def build_window(config_path: str | None = None):  # noqa: C901, PLR0915
    """(QApplication, 창). 배치·문구·색은 admin_window.ui, 여기서는 동작과 상태만."""
    import time

    from PySide6.QtCore import QEvent, QFile, QIODevice, QObject, QProcess, QSize, Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtUiTools import QUiLoader
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QFrame,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSpinBox,
        QWidget,
    )

    from .. import qt_theme
    from ..qt_screen import ScreenKeeper

    PREFERRED_SIZE = QSize(*PREFERRED_SIZE_WH)
    ac, session_path, repo, cfg_display, data_dir = _load_config(config_path)
    env = child_env()
    app = QApplication.instance() or QApplication(sys.argv)
    qt_theme.apply(app)

    class Elider(QObject):
        """긴 글자(경로 등)를 라벨 폭에 맞춰 …로 줄임 — 창 최소 폭을 그 길이로 강요하지 않게. 전체는 툴팁."""

        def __init__(self, label: QLabel, text: str, mode=Qt.TextElideMode.ElideMiddle) -> None:
            super().__init__(label)
            self.label, self.text, self.mode = label, text, mode
            label._elider = self                     # 라벨이 붙잡게(파이썬 쪽이 먼저 정리되지 않게)
            tip = label.toolTip()
            label.setToolTip(f"{text}\n{tip}" if tip else text)
            label.installEventFilter(self)
            self.apply()

        def apply(self) -> None:
            w = max(40, self.label.width())
            self.label.setText(self.label.fontMetrics().elidedText(self.text, self.mode, w))

        def eventFilter(self, obj, event) -> bool:
            if event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.FontChange):
                self.apply()
            return False

    def load_ui() -> QWidget:
        ui_file = QFile(str(UI_FILE))
        if not ui_file.open(QIODevice.OpenModeFlag.ReadOnly):
            raise FileNotFoundError(UI_FILE)
        try:
            w = QUiLoader().load(ui_file)
        finally:
            ui_file.close()
        if w is None:
            raise RuntimeError(f"{UI_FILE.name} 를 불러오지 못했습니다")
        gone = [n for n in REQUIRED_WIDGETS if w.findChild(QWidget, n) is None]
        if gone:
            raise RuntimeError(f"{UI_FILE.name} 에 위젯이 없습니다: {', '.join(gone)}")
        return w

    def set_prop(widget: QWidget, name: str, value: str) -> None:
        """동적 속성을 바꾸고 QSS 를 다시 적용(자식 선택자까지 — 카드 상태가 안의 배지·버튼 색을 정함)."""
        if widget.property(name) == value:
            return
        widget.setProperty(name, value)
        for x in (widget, *widget.findChildren(QWidget)):
            x.style().unpolish(x)
            x.style().polish(x)

    class Window(QMainWindow):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle("Alfred 관리 도구")
            self.proc: QProcess | None = None
            self.started_at = 0.0
            self.step: int | None = None      # 지금 실행 중인 단계
            self.failed: int | None = None    # 마지막으로 실패한 단계
            self.done: set[int] = set()       # 이 창에서 끝난 단계(1은 세션 파일로 판단)

            ui = self.ui = load_ui()
            self.dark_qss = ui.styleSheet()   # .ui 에는 다크 값. 라이트면 바꿔 넣음
            self._paint()
            qt_theme.changed.connect(self._paint)
            # 화면이 낮거나 배율이 크면(노트북 125~150%) 칸을 찌그러뜨리지 않고 세로로 넘겨 보게
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setWidget(ui)
            self.setCentralWidget(area)
            self.setMinimumSize(520, 360)
            # 크기·위치는 고정하지 않음: 작업 가능 영역(화면 − 작업 표시줄)에 맞춰 줄이고 그 안에 둠(ScreenKeeper)
            f = ui.findChild
            self.pill: QLabel = f(QLabel, "pill")
            self.session_bar: QFrame = f(QFrame, "sessionBar")
            self.sess_state: QLabel = f(QLabel, "sess_state")
            self.copy_cb: QCheckBox = f(QCheckBox, "copy_cb")
            self.profile_edit: QLineEdit = f(QLineEdit, "profile_edit")
            self.wait_spin: QSpinBox = f(QSpinBox, "wait_spin")
            self.acc_edit: QLineEdit = f(QLineEdit, "acc_edit")
            self.dev_edit: QLineEdit = f(QLineEdit, "dev_edit")
            self.min_spin: QSpinBox = f(QSpinBox, "min_spin")
            self.dry_cb: QCheckBox = f(QCheckBox, "dry_cb")
            self.log: QPlainTextEdit = f(QPlainTextEdit, "log")
            self.stop_btn: QPushButton = f(QPushButton, "stop_btn")
            self.cards = {n: f(QFrame, f"step{n}") for n in STEPS}
            self.badges = {n: f(QLabel, f"step{n}_badge") for n in STEPS}

            self.actions_: dict[str, QPushButton] = {}
            for name, slot in (
                ("login_btn", self.on_login), ("verify_btn", self.on_verify),
                ("secret_btn", self.on_secret), ("cloud_btn", self.on_cloud),
                ("doctor_btn", self.on_doctor), ("view_btn", self.on_view),
                ("upload_btn", self.on_upload), ("settings_btn", self.on_settings),
                ("folder_btn", self.on_folder),
            ):
                b: QPushButton = f(QPushButton, name)
                b.clicked.connect(slot)
                self.actions_[name] = b
            theme: QComboBox = f(QComboBox, "theme_box")
            for x in (self.wait_spin, self.min_spin, theme):
                qt_theme.no_wheel(x)
            theme.setCurrentIndex(list(qt_theme.MODES).index(qt_theme.mode()))
            theme.activated.connect(lambda i: qt_theme.set_mode(list(qt_theme.MODES)[i]))
            self.stop_btn.clicked.connect(self.on_stop)
            f(QPushButton, "clear_btn").clicked.connect(self.log.clear)
            f(QPushButton, "copy_btn").clicked.connect(self._copy_log)
            self.dry_cb.toggled.connect(self._sync_dry)

            Elider(f(QLabel, "info_lbl"), f"레포 {repo or '(미설정)'}  ·  설정 {cfg_display}",
                   Qt.TextElideMode.ElideRight)
            path_lbl: QLabel = f(QLabel, "sess_lbl")
            path_lbl.setToolTip(f"데이터 폴더  {data_dir}")
            Elider(path_lbl, str(session_path))      # 가운데를 줄여 파일 이름이 보이게
            self.acc_edit.setText(ac.expect_account)
            self.dev_edit.setText(ac.expect_device)

            miss = required_missing(ac)
            banner: QLabel = f(QLabel, "miss_banner")
            banner.setVisible(bool(miss))
            if miss:
                banner.setText("⚠ 필수 Alfred 설정이 비어 있습니다: alfred."
                               + ", alfred.".join(miss)
                               + "   →   ‘설정 편집기’로 채우세요(엉뚱한 카메라 수집 방지).")

            self._sync_dry(self.dry_cb.isChecked())
            self._refresh()

        def _paint(self) -> None:
            self.ui.setStyleSheet(qt_theme.recolor(self.dark_qss))
            self.ui.findChild(QComboBox, "theme_box").setCurrentIndex(list(qt_theme.MODES).index(qt_theme.mode()))

        # -- 상태/로그 ----------------------------------------------------
        def append(self, text: str) -> None:
            self.log.appendPlainText(text.rstrip("\n"))

        def _copy_log(self) -> None:
            QGuiApplication.clipboard().setText(self.log.toPlainText())

        def _sync_dry(self, dry: bool) -> None:
            """dry-run 여부를 버튼 글자·색에 드러냅니다(누르기 전에 결과를 알 수 있게)."""
            live = "false" if dry else "true"
            cloud, upload = self.actions_["cloud_btn"], self.actions_["upload_btn"]
            cloud.setText("시험 녹화 실행" if dry else "녹화하고 업로드")
            upload.setText("조각 업로드 (시험)" if dry else "조각 업로드 (실제)")
            set_prop(cloud, "live", live)
            set_prop(upload, "live", live)

        def _refresh(self) -> None:
            """세션 파일·실행 상태를 다시 읽어 화면 전체에 반영(작업이 끝날 때마다)."""
            running = self.proc is not None
            exists = session_path.exists()
            if exists:
                self.done.add(1)
            else:
                self.done -= {1, 2, 3}

            verified = 2 in self.done
            verify_failed = self.failed == 2
            set_prop(self.session_bar, "state", session_bar_state(session=exists, verify_failed=verify_failed))
            if not exists:
                text = "● 세션 없음 — 1단계부터 시작하세요"
            elif verify_failed:
                text = "● 세션 있음 · 점검 실패 — 계정·기기가 기대값과 다릅니다(1단계 다시 또는 기대값 확인)"
            elif verified:
                text = "● 세션 있음 · 점검 통과"
            else:
                text = "● 세션 있음 — 2단계에서 점검하세요"
            self.sess_state.setText(text)
            set_prop(self.pill, "state", "running" if running else "idle")
            self.pill.setText("● 실행 중…" if running else "● 대기 중")

            nxt = next_step(self.done)
            for n in STEPS:
                if running and n == self.step:
                    state, mark = "running", "…"
                elif n == self.failed:
                    state, mark = "failed", "!"
                elif n in self.done:
                    state, mark = "done", "✓"
                else:
                    state, mark = ("next" if n == nxt else "todo"), str(n)
                set_prop(self.cards[n], "state", state)
                self.badges[n].setText(mark)

            for name, b in self.actions_.items():
                b.setEnabled(button_enabled(name, running=running, session=exists, verified=verified))
            secret = self.actions_["secret_btn"]
            secret.setToolTip("gh 로 세션 시크릿을 설정합니다(외부 전송 — 확인 후 실행)." if verified
                              else "2단계 세션 점검을 통과해야 올릴 수 있습니다(신원 게이트).")
            self.stop_btn.setEnabled(running)

        def _confirm(self, text: str) -> bool:
            btn = QMessageBox.question(self, "확인", text,
                                       QMessageBox.StandardButton.Yes
                                       | QMessageBox.StandardButton.No)
            return btn == QMessageBox.StandardButton.Yes

        # -- 실행 ---------------------------------------------------------
        def _start(self, argv: list[str], title: str, step: int | None = None) -> None:
            if self.proc is not None:
                self.append("[관리] 이미 실행 중입니다. 중지 후 다시 시도하세요.")
                return
            self.started_at = time.monotonic()
            self.append(f"\n──[{time.strftime('%H:%M:%S')}] {title}")
            self.append("    $ " + " ".join(argv))
            proc = QProcess(self)
            proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            penv = proc.processEnvironment()
            for k, v in env.items():
                penv.insert(k, v)
            proc.setProcessEnvironment(penv)
            proc.readyReadStandardOutput.connect(
                lambda: self.append(bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")))
            proc.finished.connect(self._finished)
            proc.errorOccurred.connect(self._errored)
            self.proc = proc
            self.step = step
            if step is not None:
                self.failed = None
                self.done -= {n for n in STEPS if n >= step}   # 다시 하면 뒤 단계도 다시
            self._refresh()
            proc.start(argv[0], argv[1:])

        def _finished(self, code: int, _status) -> None:
            dt = time.monotonic() - self.started_at
            self.append(f"  → {'완료' if code == 0 else '실패'} (코드 {code}, {dt:.1f}s)")
            self.proc = None
            self._settle(code == 0 and _status == QProcess.ExitStatus.NormalExit)

        def _settle(self, ok: bool) -> None:
            """끝난 작업의 결과를 단계 표시에 반영."""
            if self.step is not None:
                if ok:
                    self.done.add(self.step)
                    if self.failed == self.step:     # 같은 단계가 다시 성공하면 실패 표시도 지움
                        self.failed = None
                else:
                    self.failed = self.step
                self.step = None
            self._refresh()

        def _errored(self, _err) -> None:
            p = self.proc
            if p is not None:
                self.append("  → 실행 실패: " + p.errorString() + " (gh/도구 설치 확인)")
            self.proc = None
            self._settle(False)

        def on_stop(self) -> None:
            if self.proc is not None:
                self.append("  → 중지 요청…")
                self.proc.kill()

        # -- 버튼 핸들러 -------------------------------------------------
        def _av(self, action: str, **kw) -> list[str]:
            return alfred_argv(action, config=config_path, state=str(session_path), **kw)

        def on_doctor(self) -> None:
            self._start(self._av("doctor"), "점검(doctor)")

        def on_login(self) -> None:
            self._start(self._av("login", copy_profile=self.copy_cb.isChecked(),
                                  chrome_profile=self.profile_edit.text().strip() or "Default",
                                  wait=self.wait_spin.value()), "로그인 · 세션 저장", step=1)

        def on_verify(self) -> None:
            self._start(self._av("verify-session",
                                  expect_account=self.acc_edit.text().strip(),
                                  expect_device=self.dev_edit.text().strip()), "세션 점검", step=2)

        def on_view(self) -> None:
            self._start(self._av("view", minutes=1,
                                  expect_account=self.acc_edit.text().strip(),
                                  expect_device=self.dev_edit.text().strip()), "라이브뷰 열기")

        def on_secret(self) -> None:
            if 2 not in self.done:                    # 버튼이 잠겨 있지만 한 번 더(신원 게이트)
                self.append("[관리] 2단계 세션 점검을 먼저 통과하세요(엉뚱한 계정·카메라 세션 방지).")
                return
            if not repo:
                self.append("[관리] 레포가 설정되지 않았습니다(alfred.owner/repo 또는 github).")
                return
            if not self._confirm(f"세션을 GitHub 시크릿(ALFRED_SESSION_B64)으로 올립니다.\n"
                                 f"레포: {repo}\n계속할까요?"):
                return
            self._start(self._av("session-secret", repo=repo), "시크릿 업로드", step=3)

        def on_upload(self) -> None:
            self._start(self._av("upload", dry_run=self.dry_cb.isChecked()), "조각 업로드")

        def on_cloud(self) -> None:
            if not repo:
                self.append("[관리] 레포가 설정되지 않아 워크플로를 실행할 수 없습니다.")
                return
            dry = self.dry_cb.isChecked()
            if not dry and not self._confirm(
                    f"실제 업로드로 클라우드 녹화를 실행합니다(릴리스 쓰기).\n레포: {repo}\n계속할까요?"):
                return
            self._start(gh_workflow_argv(repo, self.min_spin.value(), dry), "클라우드 녹화 실행",
                        step=4)

        def on_settings(self) -> None:
            self._start(timetable_edit_argv(), "설정 편집기 열기")

        def on_folder(self) -> None:
            folder = session_path.parent
            folder.mkdir(parents=True, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(str(folder))  # noqa: S606 — Windows 탐색기로 폴더 열기
            else:
                self.append(f"[관리] 폴더: {folder}")

    win = Window()
    # 시간표 편집기와 같은 창 맞춤: 처음엔 원하는 크기를 작업 영역의 92% 까지 줄여 가운데, 옮기거나 모니터·
    # 해상도·작업 표시줄이 바뀌면 다시 영역 안으로(끄는 중엔 건드리지 않음, 최대화는 OS 에 맡김).
    ScreenKeeper.attach(win, PREFERRED_SIZE)
    return app, win


def run(config_path: str | None = None, *, _exec: bool = True) -> int:
    # _exec=False 는 테스트 스모크 — 창만 만들고 반환
    app, win = build_window(config_path)
    win.show()
    if not _exec:
        return 0
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run())
