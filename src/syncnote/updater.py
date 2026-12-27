"""레포 자동 업데이트(`git pull origin main` 을 주기적으로).

강의실 PC 들은 사람이 SSH·원격으로 들어가 `git pull` 을 해야 고친 코드가 들어갔습니다. 그래서
작업 스케줄러의 AutoUpdate 작업(scripts\\update.bat → `syncnote update`)이 로그온 10분 뒤부터
**1분마다** 이것을 합니다.

  1. 녹화 중에도 `git pull` 까지는 합니다(`[update] while_recording`, 기본 켬). 고친 코드가
     수업이 끝날 때까지 못 들어오면 하루 종일 고장 난 채로 도는 PC 가 생깁니다. 대신 녹화를
     깨뜨리는 두 가지 — **패키지 설치(3)와 프로그램 재시작(4)** — 만 녹화가 끝난 뒤로 미룹니다
     (1분마다 도니 녹화가 끝나면 곧바로 이어서 합니다).
     ※ 받은 코드와 돌고 있는 프로세스가 잠시 섞일 수 있습니다. 이미 메모리에 올라간 모듈은
       그대로지만, 나중에 처음 import 되는 모듈은 새 코드입니다. 그게 싫으면 false 로 두세요.
  2. `git pull --no-rebase --no-edit <remote> <branch>` — 사람이 하던 그대로(병합 커밋 허용).
     비밀번호·편집기를 묻지 않게(GIT_TERMINAL_PROMPT=0, GCM_INTERACTIVE=never, 시간 제한).
     충돌이 나면 `git merge --abort` 로 되돌리고 기록만 함(파일은 그대로).
  3. requirements.txt 가 바뀌었고 **녹화 중이 아니면** 이 파이썬(.venv)으로 pip install -r.
     녹화가 쓰고 있는 numpy·soundcard 를 교체하면 Windows 가 파일을 잠가 실패하거나
     (WinError 5/32) 녹화가 그 자리에서 죽습니다.
  4. 코드(src·scripts)가 바뀌었고 녹화 중이 아니면 녹화 프로그램 작업(RecordSchedule·RecordWatch·
     RecordGuard·StreamSchedule)을 다시 시작 — 돌고 있는 파이썬은 옛 코드를 그대로 쥐고 있고,
     cmd 는 실행 중인 .bat 이 바뀌면 엉뚱한 줄을 실행하므로 프로세스 묶음(wscript→cmd→python)을
     통째로 끝내고 작업을 다시 띄웁니다.
결과는 state\\update.json 과 로그에 남깁니다. 무슨 일이 있어도 예외를 밖으로 던지지 않습니다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .logging_setup import get as get_logger

log = get_logger("updater")

RESTART_TASKS = ("RecordSchedule", "RecordWatch", "RecordGuard", "StreamSchedule")
TASK_BATS = {"RecordSchedule": "record_schedule.bat", "RecordWatch": "record_watch.bat",
             "RecordGuard": "record_guard.bat", "StreamSchedule": "stream_schedule.bat"}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class Result:
    status: str                      # updated · up_to_date · skipped · failed
    message: str = ""
    old: str = ""
    new: str = ""
    changed: list[str] = field(default_factory=list)
    pip: str = ""                    # "" · ok · failed
    restarted: list[str] = field(default_factory=list)
    at: float = field(default_factory=time.time)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _git_env() -> dict:
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "",
                "GIT_EDITOR": "true", "GIT_MERGE_AUTOEDIT": "no", "LC_ALL": "C"})
    return env


# 자동 업데이트에 쓰는 git 실행 파일. 기본은 PATH 의 "git". git 이 지워졌으면
# resolve_git() 이 조용히 복구한 MinGit 경로로 바꿉니다(git_fetch).
_GIT_EXE = "git"


def resolve_git(repo: Path, *, data_dir: Path | None = None) -> str:
    """쓸 수 있는 git 을 찾고(없으면 조용히 MinGit 으로 복구) _GIT_EXE 에 심습니다.

    교실 PC 는 git pull 로 스스로 업데이트하므로 git 이 사라지면 업데이트가 멈춥니다. 그때
    관리자 권한·창 없이 공식 MinGit(설치 불필요)을 쓸 수 있는 폴더(data_dir/tools)에 받아
    그걸로 돕니다. 복구 실패해도 "git" 을 그대로 두어 호출부를 세우지 않습니다.
    """
    global _GIT_EXE
    try:
        from . import git_fetch

        exe = git_fetch.ensure_git(data_dir=data_dir, root=repo,
                                   say=lambda m: log.info("git 복구: %s", m))
    except Exception as exc:                 # noqa: BLE001 — 복구 실패로 업데이트를 세우지 않음
        log.warning("git 복구 중 오류: %s", exc)
        exe = None
    _GIT_EXE = exe or "git"
    return _GIT_EXE


def git(repo: Path, *args: str, timeout: float = 180) -> subprocess.CompletedProcess:
    return subprocess.run([_GIT_EXE, "-C", str(repo), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, env=_git_env(),
                          stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)


# git 사용자 이름·메일이 없으면 병합 커밋을 만들 때 git 이 'Please tell me who you are' 로 거부해
# 자동 업데이트가 매번 실패합니다(CI 에서 실제로). 없을 때만 이 레포의 설정(.git/config, 전역 아님)에
# 익명 값을 적습니다. 사람이 적어 둔 값(전역·레포)은 건드리지 않습니다.
ANON_NAME = "Sync Note (anonymous)"
ANON_EMAIL = "anonymous@syncnote.invalid"


def ensure_identity(repo: Path) -> bool:
    """이름·메일이 없으면 레포 설정에 익명 값을 적습니다. 적었으면 True."""
    wrote = False
    for key, value in (("user.name", ANON_NAME), ("user.email", ANON_EMAIL)):
        if not git(repo, "config", key).stdout.strip():
            git(repo, "config", "--local", key, value)
            log.warning("git %s 가 없어 이 레포에 익명 값을 적었습니다: %s", key, value)
            wrote = True
    return wrote


def recording_now(state_dir: Path) -> str:
    """녹화 중이면 그 녹화의 라벨, 아니면 ""."""
    from .recorder import lock as rec_lock

    info = rec_lock.read(Path(state_dir) / "recording.lock")
    if info is None or rec_lock._stale(info):
        return ""
    return info.label or "녹화"


def _head(repo: Path) -> str:
    cp = git(repo, "rev-parse", "HEAD")
    return cp.stdout.strip() if cp.returncode == 0 else ""


def update(repo: Path | None = None, *, state_dir: Path | None = None, remote: str = "origin",
           branch: str = "main", install_requirements: bool = True, restart_tasks: bool = True,
           dry_run: bool = False, pip_runner=None, restarter=None,
           while_recording: bool = True) -> Result:
    """한 번 확인하고 필요하면 받습니다. 예외를 던지지 않음.

    while_recording: 녹화 중에도 `git pull` 까지는 할지(기본 켬). 켜도 **패키지 설치와
    프로그램 재시작은 녹화가 끝난 뒤로 미룹니다** — 둘 다 돌고 있는 녹화를 깨뜨립니다.
    """
    repo = Path(repo or repo_root())
    try:
        res = _update(repo, state_dir, remote, branch, install_requirements, restart_tasks,
                      dry_run, pip_runner or _pip_install, restarter or restart_recording_tasks,
                      while_recording)
    except Exception as exc:  # noqa: BLE001 — 업데이트 실패로 아무것도 멈추지 않음
        log.exception("자동 업데이트 중 오류")
        res = Result("failed", f"{type(exc).__name__}: {exc}")
    _write_state(state_dir, res)
    return res


def _update(repo, state_dir, remote, branch, install_requirements, restart_tasks, dry_run,
            pip_runner, restarter, while_recording: bool = True) -> Result:
    if not (repo / ".git").exists():
        return Result("skipped", "git 레포가 아닙니다(설치본) — 업데이트하지 않음")
    # 녹화 중에도 git pull 까지는 합니다(while_recording, 기본 켬). 고친 코드가 수업이
    # 끝날 때까지 못 들어오면, 하루 종일 고장 난 채로 도는 PC 가 생깁니다.
    #
    # 다만 **패키지 설치와 프로그램 재시작은 아래에서 따로 막습니다**. 둘은 성격이 다릅니다.
    #   - git pull  : 디스크의 파일만 바꿉니다. 이미 메모리에 올라간 모듈은 그대로입니다.
    #   - pip 설치  : 녹화가 **쓰고 있는** numpy·soundcard 를 교체합니다. Windows 가 파일을
    #                 잠가 실패하거나(WinError 5/32), 운 나쁘면 녹화가 그 자리에서 죽습니다.
    #   - 재시작    : 돌고 있는 녹화를 그냥 끝냅니다.
    if state_dir is not None and not while_recording:
        busy = recording_now(state_dir)
        if busy:
            return Result("skipped", f"녹화 중이라 다음에 합니다('{busy}')")
    # git 이 지워졌으면 조용히 복구(MinGit)해서 그걸로 돕니다 — 자동 업데이트가 멈추지 않게.
    resolve_git(repo, data_dir=(Path(state_dir).parent if state_dir is not None else None))
    old = _head(repo)
    # 가져오기 전의 원격 추적 위치. 원격 기록이 다시 쓰였는지(강제 푸시) 알아보는 데 씀.
    seen = git(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}").stdout.strip()
    fetch = git(repo, "fetch", "--quiet", remote, branch)
    if fetch.returncode != 0:
        return Result("failed", "가져오기 실패: " + (fetch.stderr or fetch.stdout).strip()[-300:], old=old)
    behind = git(repo, "merge-base", "--is-ancestor", "FETCH_HEAD", "HEAD")
    if behind.returncode == 0:
        return Result("up_to_date", "이미 최신입니다", old=old, new=old)
    rewritten = bool(seen) and git(repo, "merge-base", "--is-ancestor", seen, "FETCH_HEAD").returncode != 0
    if dry_run:
        incoming = git(repo, "log", "--oneline", "HEAD..FETCH_HEAD").stdout.strip().splitlines()
        return Result("skipped", f"받을 커밋 {len(incoming)}개(--dry-run 이라 받지 않음)"
                      + (" · 원격 기록이 다시 쓰임" if rewritten else ""), old=old)
    ensure_identity(repo)
    if rewritten:
        note = _follow_rewrite(repo, seen)
        if note.startswith("실패"):
            return Result("failed", note, old=old, new=_head(repo))
    else:
        note = ""
        pull = git(repo, "pull", "--no-rebase", "--no-edit", remote, branch, timeout=300)
        if pull.returncode != 0:
            # 충돌·로컬 변경과 겹침: 하던 병합을 되돌려 폴더를 원래대로
            if (repo / ".git" / "MERGE_HEAD").exists():
                git(repo, "merge", "--abort")
            return Result("failed", "받기 실패(되돌림): " + (pull.stderr or pull.stdout).strip()[-400:],
                          old=old, new=_head(repo))
    new = _head(repo)
    changed = [ln for ln in git(repo, "diff", "--name-only", old, new).stdout.splitlines() if ln]
    res = Result("updated", f"{old[:7]} → {new[:7]} ({len(changed)}개 파일)" + (f" — {note}" if note else ""),
                 old=old, new=new, changed=changed)
    # 받는 동안 녹화가 새로 시작됐을 수 있으므로 여기서 다시 봅니다.
    busy = recording_now(state_dir) if state_dir is not None else ""
    if install_requirements and "requirements.txt" in changed:
        if busy:
            # 녹화가 쓰고 있는 패키지를 교체하면 파일 잠금으로 실패하거나 녹화가 죽습니다.
            res.message += f" — 녹화 중('{busy}')이라 패키지 설치는 다음 업데이트 때"
        else:
            res.pip = "ok" if pip_runner(repo) else "failed"
    code = [f for f in changed if f.startswith(("src/", "scripts/")) or f == "requirements.txt"]
    if restart_tasks and code:
        if busy:
            res.message += f" — 녹화 중('{busy}')이라 프로그램은 다음 업데이트 때 다시 시작"
        else:
            res.restarted = restarter(repo)
    return res


def _follow_rewrite(repo: Path, seen: str) -> str:
    """원격 main 의 기록이 다시 쓰였을 때(개인정보를 지우려고 강제 푸시함) 새 기록으로 옮김.

    git pull 은 옛 기록과 새 기록을 병합하려다 같은 줄이 서로 달라 충돌하고, 그러면 되돌리기만 반복해
    이 PC 는 영영 업데이트를 못 받습니다. 그래서:
      1. 지금 HEAD 를 로컬 가지 syncnote-before-rewrite-<시각> 으로 남김(올리지 않음)
      2. 받아 둔 새 기록(FETCH_HEAD)으로 옮김. 커밋하지 않은 파일은 그대로(reset --keep)
      3. 이 PC 에서만 만든 커밋(옛 원격에 없던 것, 병합 커밋 제외)을 차례로 다시 얹음. 충돌하면 그만두고
         새 기록에 그대로 둠 — 그 커밋은 2 의 가지에 남아 있음
    돌려주는 값은 기록에 남길 말. '실패' 로 시작하면 아무것도 바꾸지 않았음."""
    mine = [c for c in git(repo, "rev-list", "--reverse", "--no-merges", f"{seen}..HEAD").stdout.split() if c]
    keep = f"syncnote-before-rewrite-{time.strftime('%Y%m%d-%H%M%S')}"
    if git(repo, "branch", keep, "HEAD").returncode != 0:
        return "실패: 원격 기록이 다시 쓰였는데 지금 상태를 남겨 둘 가지를 만들지 못해 그대로 둠"
    moved = git(repo, "reset", "--keep", "FETCH_HEAD")
    if moved.returncode != 0:
        git(repo, "branch", "-D", keep)
        return "실패: 원격 기록이 다시 쓰였는데 커밋하지 않은 변경과 겹쳐 옮기지 못함(그대로 둠): " + \
            (moved.stderr or moved.stdout).strip()[-300:]
    for n, c in enumerate(mine):
        if git(repo, "cherry-pick", "--allow-empty", "--keep-redundant-commits", c).returncode != 0:
            git(repo, "cherry-pick", "--abort")
            left = len(mine) - n
            log.warning("원격 기록이 다시 쓰여 새 기록으로 옮겼고, 이 PC 의 커밋 %d개는 다시 얹지 못해 가지 %s 에 남겼습니다.",
                        left, keep)
            return f"원격 기록이 다시 쓰여 새 기록으로 옮김 · 이 PC 의 커밋 {left}개는 가지 {keep} 에 남김"
    log.warning("원격 기록이 다시 쓰여 새 기록으로 옮겼습니다(이전 상태는 가지 %s).", keep)
    return f"원격 기록이 다시 쓰여 새 기록으로 옮김(이 PC 의 커밋 {len(mine)}개 다시 얹음, 이전 상태는 가지 {keep})"


def _pip_install(repo: Path) -> bool:
    try:
        cp = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
                             "-q", "-r", str(repo / "requirements.txt")], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=1800,
                            stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        log.error("패키지 설치 실패: %s", exc)
        return False
    if cp.returncode != 0:
        log.error("패키지 설치 실패: %s", (cp.stderr or cp.stdout).strip()[-400:])
    return cp.returncode == 0


def restart_recording_tasks(repo: Path) -> list[str]:
    """녹화 프로그램 작업을 새 코드로 다시 시작(Windows). 다시 띄운 작업 이름들."""
    if sys.platform != "win32":
        return []
    from .exec_policy import _powershell, ps_env

    scripts = str(repo / "scripts").replace("'", "''")
    names = ",".join(f"'{n}'" for n in RESTART_TASKS)
    bats = "|".join(TASK_BATS.values()).replace(".", r"\.")
    # 이 작업들이 띄운 프로세스 묶음(wscript → cmd → python)을 통째로 끝냄: 바뀐 .bat 을 cmd 가
    # 이어 읽지 않게. 그다음 등록돼 있는 작업만 다시 띄움.
    ps = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "$s = '" + scripts + "'; "
        "Get-CimInstance Win32_Process -Filter \"Name='wscript.exe' or Name='cmd.exe'\" | "
        "Where-Object { $_.CommandLine -and $_.CommandLine.Contains($s) -and $_.CommandLine -match '"
        + bats + "' } | ForEach-Object { taskkill /T /F /PID $_.ProcessId | Out-Null }; "
        "Start-Sleep -Seconds 2; "
        "foreach ($n in @(" + names + ")) { "
        "$t = Get-ScheduledTask -TaskPath '\\Sync Note\\' -TaskName $n -ErrorAction SilentlyContinue; "
        "if ($t -and \"$($t.State)\" -ne 'Disabled') { Start-ScheduledTask -InputObject $t; $n } }"
    )
    try:
        cp = subprocess.run([_powershell(), "-NoProfile", "-NonInteractive", "-Command", ps],
                            capture_output=True, timeout=120, env=ps_env(),
                            stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        log.error("녹화 프로그램을 다시 시작하지 못했습니다: %s", exc)
        return []
    return [ln.strip() for ln in cp.stdout.decode("utf-8", "replace").splitlines() if ln.strip()]


def _write_state(state_dir: Path | None, res: Result) -> None:
    if state_dir is None:
        return
    try:
        Path(state_dir).mkdir(parents=True, exist_ok=True)
        (Path(state_dir) / "update.json").write_text(
            json.dumps(asdict(res), ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as exc:
        log.debug("업데이트 기록 실패: %s", exc)
