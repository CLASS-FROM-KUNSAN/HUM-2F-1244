"""Alfred 독립 채널 CLI.  python -m syncnote.alfred <명령>

강의 녹화(cli record *)와 전혀 다른 진입점·전용 락(alfred.lock)이라 동시에 돕니다.

  record  [--minutes N] [--print-cmd]   뷰어+VB-CABLE -> 조각 mkv (중계 없이 녹화만)
  relay   [--print-cmd]                 VB-CABLE -> icecast /alfred (녹화 없이 중계만)
  run     [--minutes N]                 녹화 + 중계 + 주기적 업로드 (둘 다)
  upload  [--dry-run]                   쌓인 조각을 alfred 릴리스로 올림
  doctor                                설정·전제조건 점검
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

from .. import config as _config
from ..logging_setup import get as get_logger
from ..paths import Layout
from ..recorder.ffmpeg_util import find_ffmpeg
from . import relay as _relay
from . import upload as _upload
from .config import AlfredConfig, alfred_dir
from .pipeline import build_record_cmd

log = get_logger("alfred")
OUT_PATTERN = "alfred_%Y%m%d_%H%M%S.mkv"


def _load(args):
    cfg = _config.load(args.config, lenient=True)
    return cfg, Layout(cfg.data_dir), AlfredConfig.from_cfg(cfg)


def _lock(layout):
    from ..recorder import lock as rec_lock
    return rec_lock.hold(layout.state / "alfred.lock", "alfred", "alfred")


def _start_record(ac, folder: Path) -> subprocess.Popen:
    import os
    cmd = build_record_cmd(find_ffmpeg(), ac.spec, str(folder / OUT_PATTERN),
                           segment_sec=int(ac.segment_minutes * 60))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    log.info("Alfred 녹화 시작 -> %s", folder)
    return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=flags)


def _icecast_secret() -> str:
    from .. import secrets
    return secrets.get("icecast", required=False) or ""


def cmd_record(args) -> int:
    cfg, layout, ac = _load(args)
    if args.print_cmd:
        print(subprocess.list2cmdline(
            build_record_cmd(find_ffmpeg(), ac.spec, str(alfred_dir(layout) / OUT_PATTERN),
                             segment_sec=int(ac.segment_minutes * 60))))
        return 0
    with _lock(layout):
        proc = _start_record(ac, alfred_dir(layout))
        _wait(proc, args.minutes)
        _stop(proc)
    return 0


def cmd_relay(args) -> int:
    cfg, layout, ac = _load(args)
    if args.print_cmd:
        print(subprocess.list2cmdline(_relay.build_relay_cmd(ac, cfg, secret=_icecast_secret())))
        return 0
    with _lock(layout):
        enc = _relay.start_relay(ac, cfg, secret=_icecast_secret())
        try:
            _wait(enc.proc, args.minutes, alive=lambda: enc.alive)
        finally:
            enc.stop()
    return 0


def cmd_run(args) -> int:
    cfg, layout, ac = _load(args)
    folder = alfred_dir(layout)
    with _lock(layout):
        proc = _start_record(ac, folder)
        enc = _relay.start_relay(ac, cfg, secret=_icecast_secret()) if ac.relay_enabled else None
        deadline = time.time() + args.minutes * 60 if args.minutes else None
        try:
            while proc.poll() is None:
                time.sleep(5)
                # 다 써진 조각만(가장 최근 1개 제외) 틈틈이 올립니다.
                _upload_old(ac, layout, folder, cfg, dry_run=args.dry_run)
                if deadline and time.time() >= deadline:
                    break
                if enc is not None and not enc.alive:
                    log.warning("중계가 멈췄습니다: %s", enc.error)
                    enc = None
        finally:
            _stop(proc)
            if enc is not None:
                enc.stop()
        # 마지막으로 남은 조각 전부 업로드
        ok, failed = _upload.upload_pending(ac, layout, folder,
                                            machine_label=cfg.machine_label, dry_run=args.dry_run)
        log.info("Alfred 업로드: %d개 올림, %d개 실패", ok, failed)
    return 0


def cmd_upload(args) -> int:
    cfg, layout, ac = _load(args)
    # 수동 실행은 '지금 시도' 의도 — 백오프를 무시한다.
    ok, failed = _upload.upload_pending(ac, layout, alfred_dir(layout),
                                        machine_label=cfg.machine_label, dry_run=args.dry_run,
                                        force=True)
    print(f"Alfred 업로드: {ok}개 올림, {failed}개 실패")
    return 1 if failed else 0


def cmd_doctor(args) -> int:
    cfg, layout, ac = _load(args)
    print("Alfred 독립 채널 점검")
    print(f"  enabled        : {ac.enabled}")
    print(f"  오디오 장치     : {ac.spec.audio_device or '(비어 있음 — VB-CABLE Output 필요)'}")
    src = (f"창 '{ac.spec.window_title}'" if ac.spec.window_title
           else f"영역 {ac.spec.region}" if ac.spec.region else "전체 바탕화면")
    print(f"  영상 소스       : {src}")
    print(f"  조각 폴더       : {alfred_dir(layout)}")
    print(f"  업로드 태그     : {ac.tag_prefix}-YYYY-MM-DD -> {ac.owner}/{ac.repo}")
    print(f"  중계           : {'켜짐' if ac.relay_enabled else '꺼짐'} mount={ac.relay_mount} "
          f"({'icecast 비번 있음' if _icecast_secret() else 'icecast 비번 없음(secrets set icecast)'})")
    gacc, gdev = _resolve_expect(args, ac)
    gate = ("계정" if gacc else "") + ("+기기" if gacc and gdev else ("기기" if gdev else ""))
    print(f"  신원 게이트     : {('정확일치 — ' + gate) if (gacc or gdev) else '꺼짐(expect_account/device 미설정)'}")
    problems = []
    if not ac.spec.audio_device:
        problems.append("alfred.audio_device 가 비어 있음")
    if not ac.owner or not ac.repo:
        problems.append("업로드 레포(alfred.owner/repo 또는 github.owner/repo) 미설정")
    if ac.relay_enabled and not _icecast_secret():
        problems.append("중계가 켜졌는데 icecast 비번 없음")
    if ac.enabled:
        miss = [n for n, v in (("expect_account", ac.expect_account),
                               ("expect_device", ac.expect_device)) if not v]
        if miss:
            problems.append("필수: 신원 기대값 미설정(alfred." + ", alfred.".join(miss)
                            + ") — 엉뚱한 카메라 수집 방지 게이트, 설정 편집기에서 채우세요")
    print("  결과           : " + ("모두 정상" if not problems else "확인 필요 -> " + "; ".join(problems)))
    return 0 if not problems else 1


def _session_path(args, layout) -> Path:
    return Path(args.state) if args.state else (Path(layout.state) / "alfred_session.json")


def _viewer_url(args, cfg) -> str:
    from . import viewer
    return args.url or str(cfg.get("alfred.viewer_url", "") or viewer.DEFAULT_URL)


def cmd_login(args) -> int:
    """창 있는 브라우저로 alfred.camera 를 열고 세션을 저장. --real-chrome 면 평소 Chrome 프로필 재사용."""
    from . import viewer
    cfg, layout, _ac = _load(args)
    viewer.save_session(url=_viewer_url(args, cfg), state_path=_session_path(args, layout),
                        wait=(args.wait or None), use_real_chrome=args.real_chrome,
                        chrome_profile=args.chrome_profile, copy_profile=args.copy_profile)
    return 0


def _resolve_expect(args, ac) -> tuple[str, str]:
    """기대 신원값 — 인자 > 환경변수(시크릿) > config 순."""
    import os

    from .identity import ENV_ACCOUNT, ENV_DEVICE
    acc = (getattr(args, "expect_account", "") or os.environ.get(ENV_ACCOUNT, "")
           or ac.expect_account).strip()
    dev = (getattr(args, "expect_device", "") or os.environ.get(ENV_DEVICE, "")
           or ac.expect_device).strip()
    return acc, dev


def _gate(args, layout, ac, *, require: bool) -> list[str] | None:
    """신원 게이트. 통과면 None, 막아야 하면 문제 목록(비어도 게이트-오프 거부 시 반환)."""
    from . import identity as idn
    acc, dev = _resolve_expect(args, ac)
    ident = idn.session_identity(_session_path(args, layout))
    print(f"[alfred] 세션 신원: {ident.masked()}")
    if not (acc or dev):
        print("[alfred] [!] 기대값(expect_account/expect_device 또는 "
              "ALFRED_EXPECT_ACCOUNT/DEVICE)이 없어 신원 게이트가 꺼져 있습니다.")
        return [] if require else None
    problems = idn.verify(ident, expect_account=acc, expect_device=dev)
    if problems:
        for p in problems:
            print(f"[alfred] [X] {p}")
        return problems
    print("[alfred] [OK] 신원 일치 - 지정한 Alfred 계정/기기입니다.")
    return None


def cmd_verify_session(args) -> int:
    """저장된 세션이 지정한 Alfred 계정/기기인지 정확 일치로 검증(엉뚱한 카메라 수집 방지)."""
    cfg, layout, ac = _load(args)
    problems = _gate(args, layout, ac, require=args.require)
    if problems is None:
        return 0
    if not problems:   # 게이트-오프 + --require
        print("[alfred] 신원 기대값이 설정되지 않아(게이트 꺼짐) --require 로 거부합니다.")
        return 2
    print("[alfred] 엉뚱한 세션/카메라일 수 있어 수집을 중단합니다.")
    return 1


def cmd_view(args) -> int:
    """(CI) 저장된 세션으로 라이브뷰를 열고 N 분 유지 — 그동안 alfred record 가 x11grab."""
    from . import viewer
    cfg, layout, ac = _load(args)
    # 신원 게이트: 기대값이 설정돼 있으면 불일치 시 라이브뷰를 열지 않음(엉뚱한 카메라 방지).
    problems = _gate(args, layout, ac, require=False)
    if problems:
        print("[alfred] 신원 불일치 — 라이브뷰를 열지 않습니다.")
        return 1
    viewer.open_live_view(url=_viewer_url(args, cfg), state_path=_session_path(args, layout),
                          keep_sec=(args.minutes or 1.0) * 60, headless=not args.headful)
    return 0


def cmd_session_secret(args) -> int:
    """저장된 세션을 base64 로 GitHub 시크릿에 올림(값은 stdin — argv/로그에 안 남음)."""
    from . import viewer
    cfg, layout, ac = _load(args)
    repo = args.repo or (f"{ac.owner}/{ac.repo}" if ac.owner and ac.repo else "")
    viewer.session_to_secret(state_path=_session_path(args, layout), name=args.name,
                             repo=repo, do_set=args.set)
    return 0


def cmd_gui(args) -> int:
    """Alfred 관리 창(PySide6): 로그인/세션점검/시크릿/업로드/클라우드 실행을 버튼으로."""
    from ..timetable.text_editor import qt_usable
    usable, why = qt_usable()
    if not usable:
        # Qt 6 화면이 못 뜨는 오래된 Windows 10 — 창을 띄우다 프로세스가 끝나지 않게 같은 일을 명령으로 안내
        print(why.replace("시간표 화면", "Alfred 관리 창").replace(" 글자 편집기로 엽니다.", ""))
        print("  같은 일은 명령으로 할 수 있습니다:  python -m syncnote.alfred --help")
        return 2
    try:
        from . import admin_gui
    except ImportError as exc:
        from ..cli import missing_pyside_message
        print(missing_pyside_message(exc))
        return 1
    return admin_gui.run(config_path=args.config)


# -- 공통 실행 보조 ----------------------------------------------------------
def _wait(proc, minutes, *, alive=None) -> None:
    deadline = time.time() + minutes * 60 if minutes else None
    while (proc is None or proc.poll() is None) and (alive is None or alive()):
        time.sleep(1)
        if deadline and time.time() >= deadline:
            return


def _stop(proc) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


def _upload_old(ac, layout, folder: Path, cfg, *, dry_run: bool) -> None:
    """가장 최근(아직 써지는 중일 수 있는) 1개를 빼고 업로드."""
    files = sorted(Path(folder).glob("*.mkv"))
    if len(files) <= 1:
        return
    _upload.upload_pending(ac, layout, folder, machine_label=cfg.machine_label,
                           dry_run=dry_run, exclude={files[-1]})


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m syncnote.alfred", description="Alfred 독립 채널")
    p.add_argument("--config", default=None)
    sub = p.add_subparsers(dest="command", required=True)
    for name, fn, extra in (
        ("record", cmd_record, "record"),
        ("relay", cmd_relay, "relay"),
        ("run", cmd_run, "run"),
        ("upload", cmd_upload, "upload"),
        ("doctor", cmd_doctor, "doctor"),
    ):
        sp = sub.add_parser(name)
        sp.set_defaults(func=fn)
        if extra in ("record", "run"):
            sp.add_argument("--minutes", type=float, default=0.0)
        if extra in ("record", "relay"):
            sp.add_argument("--print-cmd", action="store_true")
        if extra in ("run", "upload"):
            sp.add_argument("--dry-run", action="store_true")

    # 웹뷰어(Google 로그인 세션) 명령 — Alfred 클라우드 녹화용(docs/ALFRED_CLOUD.md)
    sp = sub.add_parser("login", help="창 브라우저로 alfred.camera 로그인 후 세션 저장")
    sp.set_defaults(func=cmd_login)
    sp.add_argument("--url", default="")
    sp.add_argument("--state", default="")
    sp.add_argument("--wait", type=float, default=0.0, help="무인: N초 뒤 저장(없으면 Enter 대기)")
    sp.add_argument("--real-chrome", action="store_true",
                    help="평소 쓰는 Chrome 프로필 재사용(이미 로그인됨 — Google OAuth 건너뜀). "
                         "기본은 프로필을 직접 열므로 Chrome 을 완전히 닫고 실행하세요.")
    sp.add_argument("--copy-profile", action="store_true",
                    help="(--real-chrome 와 함께) Chrome 을 안 닫아도 되게 프로필을 임시 복사해 사용"
                         "(실행 중 잠금이면 세션이 빠질 수 있음).")
    sp.add_argument("--chrome-profile", default="Default", help="Chrome 서브프로필(기본 Default)")

    sp = sub.add_parser("view", help="(CI) 저장된 세션으로 라이브뷰 유지")
    sp.set_defaults(func=cmd_view)
    sp.add_argument("--url", default="")
    sp.add_argument("--state", default="")
    sp.add_argument("--minutes", type=float, default=1.0)
    sp.add_argument("--headful", action="store_true", help="Xvfb 에 창을 그려 x11grab 로 잡히게")
    sp.add_argument("--expect-account", default="", help="기대 Alfred 계정(email 또는 appUserId) — 정확 일치")
    sp.add_argument("--expect-device", default="", help="기대 기기 리소스 ID(device.resource) — 정확 일치")

    sp = sub.add_parser("gui", help="Alfred 관리 창(PySide6) — scripts/alfred_admin.bat 로 실행")
    sp.set_defaults(func=cmd_gui)

    sp = sub.add_parser("verify-session", help="저장된 세션이 지정한 계정/기기인지 정확 일치 검증")
    sp.set_defaults(func=cmd_verify_session)
    sp.add_argument("--state", default="")
    sp.add_argument("--expect-account", default="", help="기대 Alfred 계정(email 또는 appUserId)")
    sp.add_argument("--expect-device", default="", help="기대 기기 리소스 ID(device.resource)")
    sp.add_argument("--require", action="store_true",
                    help="기대값이 하나도 없으면(게이트 꺼짐) 통과시키지 말고 거부(CI 용)")

    sp = sub.add_parser("session-secret", help="저장된 세션을 GitHub 시크릿으로 올림")
    sp.set_defaults(func=cmd_session_secret)
    sp.add_argument("--state", default="")
    sp.add_argument("--name", default="ALFRED_SESSION_B64")
    sp.add_argument("--repo", default="", help="owner/repo (비우면 alfred/github 설정에서)")
    sp.add_argument("--set", action="store_true", help="실제로 gh 로 시크릿 설정(아니면 명령만 안내)")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not getattr(args, "minutes", None):
        args.minutes = 0.0
    if not hasattr(args, "dry_run"):
        args.dry_run = False
    if not hasattr(args, "print_cmd"):
        args.print_cmd = False
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
