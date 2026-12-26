"""Alfred 관리 창(PySide6) — Alfred 클라우드 녹화 운영 루프를 버튼으로.

scripts/alfred_admin.bat 로 실행합니다(관리자 권한 원칙, best-effort). 모든 동작은 이미 있는
`python -m syncnote.alfred <명령>` 을 **하위프로세스**로 돌리고 출력은 로그창에 실시간 표시합니다
(login=Chrome/Playwright, record=ffmpeg 처럼 장시간·취소 가능해야 하므로 인프로세스가 아님).

PySide6 는 run() 안에서만 import 합니다 — 아래 순수 헬퍼(명령 조립·환경)는 Qt 없이 테스트됩니다.
시크릿 값은 창에 뜨지 않습니다(session-secret/gh 가 stdin 처리). 신원 ID 는 verify-session 이 마스킹.

화면 배치·문구·색은 admin_window.ui(Qt Designer 로 편집: pyside6-designer src/syncnote/alfred/admin_window.ui),
이 파일은 동작(버튼 연결·하위프로세스·로그·확인창)만 맡습니다 — timetable/course_dialog.ui 와 같은 방식.
UX: 운영 순서를 따르는 단계 카드 2×2 + 시각적 계층(주요/보조/위험) + 실시간 상태·타임스탬프 로그 +
위험 동작 확인창 + 툴팁. 어두운 바탕 하나로 색을 통일(예전엔 바탕 없이 옅은 글자색이라 밝은 테마에서 안 보였음).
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

# admin_window.ui 에서 찾는 위젯. 이름을 바꾸면 창이 동작하지 않습니다(테스트가 확인).
REQUIRED_WIDGETS = (
    "pillLabel", "infoLabel", "sessionLabel", "stateLabel", "bannerLabel",
    "copyProfileCheck", "profileEdit", "waitSpin", "loginButton",
    "accountEdit", "deviceEdit", "verifyButton", "secretButton",
    "minutesSpin", "dryRunCheck", "cloudButton",
    "doctorButton", "viewButton", "uploadButton", "settingsButton", "folderButton",
    "stopButton", "clearButton", "copyButton", "logView",
)
# 실행 중에는 막는 버튼(중지·지우기·복사는 늘 누를 수 있음)
ACTION_BUTTONS = ("loginButton", "verifyButton", "secretButton", "cloudButton",
                  "doctorButton", "viewButton", "uploadButton", "settingsButton", "folderButton")


def load_window(parent=None):
    """admin_window.ui → QMainWindow. Qt 장치(QFile)로 바이트를 그대로 넘깁니다(텍스트 디코딩 없음)."""
    from PySide6.QtCore import QFile, QIODevice
    from PySide6.QtUiTools import QUiLoader

    ui_file = QFile(str(UI_FILE))
    if not ui_file.open(QIODevice.OpenModeFlag.ReadOnly):
        raise FileNotFoundError(UI_FILE)
    try:
        w = QUiLoader().load(ui_file, parent)
    finally:
        ui_file.close()
    if w is None:
        raise RuntimeError(f"{UI_FILE.name} 를 불러오지 못했습니다")
    return w


def _restyle(widget, **props) -> None:
    """동적 속성(role·state·running …)을 바꾸고 스타일을 다시 입힘 — .ui 의 styleSheet 가 이 속성으로 꾸밈."""
    for k, v in props.items():
        widget.setProperty(k, v)
    st = widget.style()
    st.unpolish(widget)
    st.polish(widget)


def build_window(config_path: str | None = None):  # noqa: C901, PLR0915
    """(QApplication, 컨트롤러). 배치·문구·색은 admin_window.ui, 여기서는 동작만 연결합니다."""
    import time

    from PySide6.QtCore import QProcess, Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QLabel,
        QLineEdit,
        QMessageBox,
        QPlainTextEdit,
        QPushButton,
        QSpinBox,
    )

    ac, session_path, repo, cfg_display, data_dir = _load_config(config_path)
    env = child_env()
    app = QApplication.instance() or QApplication(sys.argv)

    class Controller:
        def __init__(self) -> None:
            self.win = load_window()
            self.win._controller = self        # 창이 살아 있는 동안 컨트롤러도(시그널 연결 유지)
            missing_w = [n for n in REQUIRED_WIDGETS if self.win.findChild(object, n) is None]
            if missing_w:
                raise RuntimeError(f"{UI_FILE.name} 에 위젯이 없습니다: {', '.join(missing_w)}")
            f = self.win.findChild
            self.pill: QLabel = f(QLabel, "pillLabel")
            self.copy_cb: QCheckBox = f(QCheckBox, "copyProfileCheck")
            self.profile_edit: QLineEdit = f(QLineEdit, "profileEdit")
            self.wait_spin: QSpinBox = f(QSpinBox, "waitSpin")
            self.acc_edit: QLineEdit = f(QLineEdit, "accountEdit")
            self.dev_edit: QLineEdit = f(QLineEdit, "deviceEdit")
            self.min_spin: QSpinBox = f(QSpinBox, "minutesSpin")
            self.dry_cb: QCheckBox = f(QCheckBox, "dryRunCheck")
            self.stop_btn: QPushButton = f(QPushButton, "stopButton")
            self.log: QPlainTextEdit = f(QPlainTextEdit, "logView")
            self.action_buttons = [f(QPushButton, n) for n in ACTION_BUTTONS]
            self.proc: QProcess | None = None
            self.started_at = 0.0

            # 실행 환경에 따라 바뀌는 글자
            f(QLabel, "infoLabel").setText(
                f"레포 {repo or '(미설정)'}   ·   설정 {cfg_display}   ·   데이터 {data_dir}")
            f(QLabel, "sessionLabel").setText(f"세션 파일  {session_path}")
            exists = session_path.exists()
            state = f(QLabel, "stateLabel")
            state.setText("● 세션 있음 — 바로 점검 · 업로드 가능" if exists
                          else "● 세션 없음 — 먼저 ① ‘로그인 · 세션 저장’")
            _restyle(state, state="ok" if exists else "missing")
            miss = required_missing(ac)
            banner = f(QLabel, "bannerLabel")
            if miss:
                banner.setText("⚠ 필수 Alfred 설정이 비어 있습니다: alfred." + ", alfred.".join(miss)
                               + "   →   아래 ‘설정 편집기’로 채우세요(엉뚱한 카메라 수집 방지).")
            banner.setVisible(bool(miss))
            self.acc_edit.setText(ac.expect_account)
            self.dev_edit.setText(ac.expect_device)

            for b in [*self.action_buttons, self.stop_btn, f(QPushButton, "clearButton"),
                      f(QPushButton, "copyButton")]:
                b.setCursor(Qt.CursorShape.PointingHandCursor)
            for name, slot in (
                ("loginButton", self.on_login), ("verifyButton", self.on_verify),
                ("secretButton", self.on_secret), ("cloudButton", self.on_cloud),
                ("doctorButton", self.on_doctor), ("viewButton", self.on_view),
                ("uploadButton", self.on_upload), ("settingsButton", self.on_settings),
                ("folderButton", self.on_folder), ("stopButton", self.on_stop),
                ("clearButton", self.log.clear), ("copyButton", self._copy_log),
            ):
                f(QPushButton, name).clicked.connect(slot)
            self._set_running(False)

        # -- 상태/로그 ----------------------------------------------------
        def append(self, text: str) -> None:
            self.log.appendPlainText(text.rstrip("\n"))

        def _copy_log(self) -> None:
            QGuiApplication.clipboard().setText(self.log.toPlainText())

        def _set_running(self, running: bool) -> None:
            for b in self.action_buttons:
                b.setEnabled(not running)
            self.stop_btn.setEnabled(running)
            self.pill.setText("● 실행 중…" if running else "● 대기 중")
            _restyle(self.pill, running="true" if running else "false")

        def _confirm(self, text: str) -> bool:
            btn = QMessageBox.question(self.win, "확인", text,
                                       QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            return btn == QMessageBox.StandardButton.Yes

        # -- 실행 ---------------------------------------------------------
        def _start(self, argv: list[str], title: str) -> None:
            if self.proc is not None:
                self.append("[관리] 이미 실행 중입니다. 중지 후 다시 시도하세요.")
                return
            self.started_at = time.monotonic()
            self.append(f"\n──[{time.strftime('%H:%M:%S')}] {title}")
            self.append("    $ " + " ".join(argv))
            proc = QProcess(self.win)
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
            self._set_running(True)
            proc.start(argv[0], argv[1:])

        def _finished(self, code: int, _status) -> None:
            dt = time.monotonic() - self.started_at
            self.append(f"  → {'완료' if code == 0 else '실패'} (코드 {code}, {dt:.1f}s)")
            self.proc = None
            self._set_running(False)

        def _errored(self, _err) -> None:
            p = self.proc
            if p is not None:
                self.append("  → 실행 실패: " + p.errorString() + " (gh/도구 설치 확인)")
            self.proc = None
            self._set_running(False)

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
                                  wait=self.wait_spin.value()), "로그인 · 세션 저장")

        def on_verify(self) -> None:
            self._start(self._av("verify-session",
                                  expect_account=self.acc_edit.text().strip(),
                                  expect_device=self.dev_edit.text().strip()), "세션 점검")

        def on_view(self) -> None:
            self._start(self._av("view", minutes=1,
                                  expect_account=self.acc_edit.text().strip(),
                                  expect_device=self.dev_edit.text().strip()), "라이브뷰 열기")

        def on_secret(self) -> None:
            if not repo:
                self.append("[관리] 레포가 설정되지 않았습니다(alfred.owner/repo 또는 github).")
                return
            if not self._confirm(f"세션을 GitHub 시크릿(ALFRED_SESSION_B64)으로 올립니다.\n"
                                 f"레포: {repo}\n계속할까요?"):
                return
            self._start(self._av("session-secret", repo=repo), "시크릿 업로드")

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
            self._start(gh_workflow_argv(repo, self.min_spin.value(), dry), "클라우드 녹화 실행")

        def on_settings(self) -> None:
            self._start(timetable_edit_argv(), "설정 편집기 열기")

        def on_folder(self) -> None:
            folder = session_path.parent
            folder.mkdir(parents=True, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(str(folder))  # noqa: S606 — Windows 탐색기로 폴더 열기
            else:
                self.append(f"[관리] 폴더: {folder}")

    return app, Controller()


def run(config_path: str | None = None, *, _exec: bool = True) -> int:
    # _exec=False 는 테스트 스모크 — 창만 만들고 반환
    app, ctl = build_window(config_path)
    ctl.win.show()
    if not _exec:
        return 0
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run())
