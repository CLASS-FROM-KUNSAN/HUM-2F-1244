"""화면(Qt) 없이 시간표 고치기 — Qt 6 가 뜨지 않는 오래된 Windows 10(1703 전, 빌드 < 15063)용.

PySide6(Qt 6)의 Windows 플랫폼 플러그인 qwindows.dll 은 SetProcessDpiAwarenessContext(Windows 10 1703,
빌드 15063 부터)를 **정적으로** 가져다 씁니다(2026-12-26 다중 에이전트 검토, pefile 로 확인). 그래서
1607 LTSB(14393)에서는 QApplication 을 만드는 순간 플러그인을 못 올리고 프로세스가 끝납니다(qFatal).
Qt 5(PySide2)는 Python 3.12 용 휠이 없어 대신 쓸 수 없습니다.

그 PC 에서는 이 편집기가 대신합니다:
  1) 지금 시간표를 표로 보여 줌(수업·요일·시간·문제·겹침)
  2) config.toml 을 백업(config.toml.bak-<시각>) 한 뒤 메모장으로 엶 — 닫을 때까지 기다림
  3) 다시 읽어 TOML 문법과 시간표(GUI 와 같은 model.problems·overlaps)를 검사
     틀렸으면 이유를 보여 주고 다시 열기 / 백업으로 되돌리기 / 그대로 두기 중 고르게 함
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import model

QT_MIN_BUILD = 15063      # Windows 10 1703 — qwindows.dll 이 요구하는 최소 빌드


def qt_usable() -> tuple[bool, str]:
    """이 PC 에서 Qt 6 화면을 띄울 수 있나. (가능, 이유). SYNCNOTE_TEXT_EDITOR=1 이면 늘 글자 편집기."""
    if os.environ.get("SYNCNOTE_TEXT_EDITOR") == "1":
        return False, "SYNCNOTE_TEXT_EDITOR=1"
    if os.name != "nt":
        return True, ""
    try:
        from ..inventory import windows_version
        v = windows_version()
    except Exception:  # noqa: BLE001 — 판정 실패는 화면을 시도(예전 동작)
        return True, ""
    if v is not None and v.major == 10 and 0 < v.build < QT_MIN_BUILD:
        return False, (f"이 PC 는 Windows 10 빌드 {v.build} — 시간표 화면(Qt 6)은 빌드 {QT_MIN_BUILD}"
                       "(1703) 이상에서만 뜹니다. 글자 편집기로 엽니다.")
    return True, ""


def summary(tt: model.Timetable) -> str:
    lines = [f"수업 {len(tt.courses)}개 · 공휴일 {len(tt.holidays)}개"]
    for i, c in enumerate(tt.courses, 1):
        where = f" · {c.room}" if c.room else ""
        lines.append(f"  {i:2d}. {c.name}  [{c.days_text}]  {c.time_text}{where}")
    probs = tt.problems()
    overlaps = tt.overlaps()
    for p in probs:
        lines.append(f"  ! {p}")
    for day, a, b in overlaps:
        lines.append(f"  ! {day} 에 '{a.name}' 와 '{b.name}' 시간이 겹칩니다")
    if not probs and not overlaps:
        lines.append("  문제 없음")
    return "\n".join(lines)


def check(path: Path) -> tuple[model.Timetable | None, list[str]]:
    """(시간표, 문제). TOML 이 깨졌으면 (None, [이유])."""
    try:
        tt = model.load(path)
    except model.TimetableError as exc:
        return None, [str(exc)]
    except Exception as exc:  # noqa: BLE001 — 칸 값이 잘못된 꼴(문자 대신 숫자 등)
        return None, [f"시간표를 읽지 못했습니다: {exc}"]
    return tt, tt.problems()


def _open_in_editor(path: Path) -> None:
    editor = os.environ.get("SYNCNOTE_EDITOR") or ("notepad.exe" if os.name == "nt" else os.environ.get("EDITOR", "vi"))
    subprocess.run([editor, str(path)], check=False)     # 닫을 때까지 기다림


def run(path: Path, *, edit=_open_in_editor, ask=input, out=print) -> int:
    path = Path(path)
    out("시간표 글자 편집기 (Qt 화면 대신)")
    out("=" * 62)
    tt, probs = check(path)
    out(summary(tt) if tt is not None else "지금 시간표를 읽지 못함: " + "; ".join(probs))
    out("")
    out(f"config.toml 을 메모장으로 엽니다: {path}")
    out("  [[recording.timetable]] 칸을 고치고 저장한 뒤 메모장을 닫으세요.")
    out("  요일마다 한 칸입니다(월·수 수업이면 두 칸). 요일: mon tue wed thu fri sat sun")
    out('  예) [[recording.timetable]]  name = "운동과건강"  day = "mon"  start = "09:00"  end = "10:15"')
    backup = None
    if path.exists():
        backup = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d_%H%M%S')}")
        shutil.copy2(path, backup)
        out(f"  (백업: {backup.name})")
    while True:
        edit(path)
        tt, probs = check(path)
        if tt is not None and not probs:
            out("")
            out("저장된 시간표:")
            out(summary(tt))
            return 0
        out("")
        out("문제가 있습니다:")
        for p in probs:
            out(f"  ! {p}")
        choice = (ask("다시 열까요? [Y=다시 열기 / r=백업으로 되돌리기 / n=그대로 두기] ") or "y").strip().lower()
        if choice.startswith("r") and backup is not None:
            shutil.copy2(backup, path)
            out(f"백업으로 되돌렸습니다: {backup.name}")
            return 1
        if choice.startswith("n"):
            out("그대로 두었습니다 — 녹화는 문제 칸을 건너뛰고 나머지 시간표로 합니다.")
            return 1


def main(argv: list[str] | None = None) -> int:
    from .. import config as config_module

    args = sys.argv[1:] if argv is None else argv
    path = Path(args[0]) if args else config_module.default_config_path()
    return run(path)


if __name__ == "__main__":
    raise SystemExit(main())
