"""레포 자동 업데이트(updater.py, scripts/update.bat, AutoUpdate 작업).

사용자 요청: `git pull origin main` 을 주기적으로 하는 로직. 실제 git 으로 원격(bare)·복제본을 만들어
시험합니다(네트워크 없음).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from syncnote import updater as U
from syncnote.recorder import lock as L

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git 이 없습니다")

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def sh(cwd, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t")
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env).stdout


@pytest.fixture
def repos(tmp_path):
    """origin(bare) · 강의실 PC 의 복제본(pc) · 개발자 쪽 복제본(dev)."""
    origin = tmp_path / "origin.git"
    sh(tmp_path, "init", "--bare", "-b", "main", str(origin))
    dev = tmp_path / "dev"
    sh(tmp_path, "clone", str(origin), str(dev))
    (dev / "src").mkdir()
    (dev / "src" / "a.py").write_text("v = 1\n", encoding="utf-8")
    (dev / "requirements.txt").write_text("requests\n", encoding="utf-8")
    sh(dev, "add", "-A")
    sh(dev, "commit", "-m", "first")
    sh(dev, "push", "origin", "HEAD:main")
    pc = tmp_path / "pc"
    sh(tmp_path, "clone", str(origin), str(pc))
    state = tmp_path / "state"
    state.mkdir()
    return origin, dev, pc, state


def push(dev, path, text, msg="change"):
    p = dev / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    sh(dev, "add", "-A")
    sh(dev, "commit", "-m", msg)
    sh(dev, "push", "origin", "HEAD:main")


def run(pc, state, **kw):
    kw.setdefault("pip_runner", lambda repo: pytest.fail("pip 를 부르면 안 됨"))
    kw.setdefault("restarter", lambda repo: ["RecordWatch"])
    return U.update(pc, state_dir=state, **kw)


def test_up_to_date(repos):
    _o, _d, pc, state = repos
    res = run(pc, state)
    assert res.status == "up_to_date"
    assert json.loads((state / "update.json").read_text(encoding="utf-8"))["status"] == "up_to_date"


def test_pulls_new_code_and_restarts_the_recording_programs(repos):
    _o, dev, pc, state = repos
    push(dev, "src/a.py", "v = 2\n")
    res = run(pc, state)
    assert res.status == "updated" and res.changed == ["src/a.py"]
    assert (pc / "src" / "a.py").read_text(encoding="utf-8") == "v = 2\n"
    assert res.restarted == ["RecordWatch"] and res.pip == ""


def test_docs_only_change_does_not_restart(repos):
    _o, dev, pc, state = repos
    push(dev, "docs/x.md", "x\n")
    res = run(pc, state, restarter=lambda repo: pytest.fail("문서만 바뀌었는데 다시 시작"))
    assert res.status == "updated" and res.restarted == []


def test_requirements_change_installs_packages(repos):
    _o, dev, pc, state = repos
    push(dev, "requirements.txt", "requests\nnumpy\n")
    seen = []
    res = run(pc, state, pip_runner=lambda repo: seen.append(repo) or True)
    assert res.pip == "ok" and seen == [pc]


def test_pulls_even_while_recording_by_default(repos):
    """기본은 녹화 중에도 받는다.

    60분 주기로 '녹화가 끝난 뒤' 를 기다리면, 고친 코드가 들어가기까지 교실 PC 가 하루
    종일 고장 난 채로 돌 수 있다. git pull 은 디스크의 파일만 바꾸므로 돌고 있는 녹화를
    직접 건드리지 않는다.
    """
    _o, dev, pc, state = repos
    push(dev, "src/a.py", "v = 3\n")
    with L.hold(state / "recording.lock", "자료구조", "schedule"):
        res = run(pc, state, restarter=lambda repo: pytest.fail("녹화 중에 재시작하면 안 됨"))
    assert res.status == "updated"
    assert (pc / "src" / "a.py").read_text(encoding="utf-8") == "v = 3\n"   # 받았다


def test_restart_is_deferred_while_recording(repos):
    """재시작은 돌고 있는 녹화를 그냥 끝낸다 — 녹화가 끝난 뒤로 미뤄야."""
    _o, dev, pc, state = repos
    push(dev, "src/a.py", "v = 4\n")
    with L.hold(state / "recording.lock", "자료구조", "schedule"):
        res = run(pc, state, restarter=lambda repo: pytest.fail("녹화 중에 재시작하면 안 됨"))
    assert res.restarted == []
    assert "녹화 중" in res.message and "다시 시작" in res.message


def test_pip_install_is_deferred_while_recording(repos):
    """녹화가 쓰고 있는 numpy·soundcard 를 교체하면 파일 잠금으로 실패하거나(WinError 5/32)
    녹화가 그 자리에서 죽는다. 그래서 pip 만은 녹화가 끝난 뒤로 미룬다."""
    _o, dev, pc, state = repos
    push(dev, "requirements.txt", "requests\nnumpy\n")
    with L.hold(state / "recording.lock", "자료구조", "schedule"):
        res = run(pc, state,                      # pip_runner 기본값이 불리면 실패시킨다
                  restarter=lambda repo: pytest.fail("녹화 중에 재시작하면 안 됨"))
    assert res.status == "updated" and res.pip == ""
    assert "패키지 설치는 다음 업데이트 때" in res.message


def test_pip_and_restart_run_once_the_recording_ended(repos):
    """미뤘던 것은 다음 주기(1분 뒤)에 그대로 수행된다."""
    _o, dev, pc, state = repos
    push(dev, "requirements.txt", "requests\nnumpy\n")
    with L.hold(state / "recording.lock", "자료구조", "schedule"):
        run(pc, state, restarter=lambda repo: [])
    push(dev, "src/a.py", "v = 5\n")              # 녹화 끝난 뒤 다음 주기
    seen = []
    res = run(pc, state, pip_runner=lambda repo: seen.append(repo) or True,
              restarter=lambda repo: ["RecordWatch"])
    assert res.status == "updated" and res.restarted == ["RecordWatch"]


def test_while_recording_false_restores_the_old_skip(repos):
    """예전 동작도 설정으로 남겨 둔다 — 수업 중 코드 섞임이 싫은 PC 를 위해."""
    _o, dev, pc, state = repos
    push(dev, "src/a.py", "v = 6\n")
    with L.hold(state / "recording.lock", "자료구조", "schedule"):
        res = run(pc, state, while_recording=False)
    assert res.status == "skipped" and "녹화 중" in res.message
    assert (pc / "src" / "a.py").read_text(encoding="utf-8") == "v = 1\n"   # 그대로


def test_conflict_is_rolled_back_and_files_stay(repos):
    _o, dev, pc, state = repos
    push(dev, "src/a.py", "v = 'server'\n")
    (pc / "src" / "a.py").write_text("v = 'local'\n", encoding="utf-8")
    sh(pc, "commit", "-am", "local edit")
    res = run(pc, state)
    assert res.status == "failed" and "되돌림" in res.message
    assert not (pc / ".git" / "MERGE_HEAD").exists()
    assert (pc / "src" / "a.py").read_text(encoding="utf-8") == "v = 'local'\n"
    assert sh(pc, "status", "--porcelain") == ""


def test_local_merge_commits_like_the_classroom_pcs_still_update(repos):
    """강의실 PC 는 병합 커밋이 있는 히스토리(Merge branch 'main' of …) — 빨리 감기가 아니어도 받음."""
    _o, dev, pc, state = repos
    push(dev, "src/b.py", "b = 1\n")
    (pc / "notes.txt").write_text("local\n", encoding="utf-8")
    sh(pc, "add", "notes.txt")
    sh(pc, "commit", "-m", "local only")
    res = run(pc, state)
    assert res.status == "updated" and (pc / "src" / "b.py").exists() and (pc / "notes.txt").exists()


def test_dry_run_changes_nothing(repos):
    _o, dev, pc, state = repos
    push(dev, "src/a.py", "v = 4\n")
    res = run(pc, state, dry_run=True)
    assert res.status == "skipped" and "1개" in res.message
    assert (pc / "src" / "a.py").read_text(encoding="utf-8") == "v = 1\n"


def test_unreachable_remote_fails_without_raising(repos, tmp_path):
    _o, _d, pc, state = repos
    sh(pc, "remote", "set-url", "origin", str(tmp_path / "nowhere.git"))
    res = run(pc, state)
    assert res.status == "failed" and "가져오기 실패" in res.message


def test_not_a_git_checkout(tmp_path):
    assert U.update(tmp_path, state_dir=None).status == "skipped"


# --- 연결 ---------------------------------------------------------------------

def test_update_bat_exits_on_the_same_line():
    """pull 이 update.bat 자신을 바꿔도 cmd 가 엉뚱한 줄을 읽지 않게(한 줄로 끝냄)."""
    bat = (SCRIPTS / "update.bat").read_bytes()
    assert bat.isascii()
    assert b'"%PY%" -m syncnote update %* & exit /b' in bat


def test_registered_as_a_task():
    ps = (SCRIPTS / "register_tasks.ps1").read_text(encoding="utf-8-sig")
    assert 'Register-One "AutoUpdate" (New-HiddenAction "update.bat"' in ps
    assert '"AutoUpdate"' in ps[ps.index("function Remove-All"):ps.index("function New-HiddenAction")]
    from syncnote import tasks
    assert "AutoUpdate" in tasks.EXPECTED


def test_cli(monkeypatch):
    from syncnote import cli

    seen = {}
    monkeypatch.setattr(cli, "_load", lambda a: (_ for _ in ()).throw(RuntimeError("설정 깨짐")))
    monkeypatch.setattr(U, "update", lambda **kw: seen.update(kw) or U.Result("up_to_date", "최신"))
    assert cli.main(["update", "--no-restart"]) == 0
    assert seen["remote"] == "origin" and seen["branch"] == "main" and seen["restart_tasks"] is False


def test_merge_works_without_a_git_identity(repos, tmp_path, monkeypatch):
    """git 사용자 이름·메일이 없는 PC(CI 에서 실제로 걸림): 병합 커밋을 만들 수 있어야 함."""
    _o, dev, pc, state = repos
    push(dev, "src/c.py", "c = 1\n")
    (pc / "local.txt").write_text("x\n", encoding="utf-8")
    sh(pc, "add", "local.txt")
    sh(pc, "commit", "-m", "local only")
    empty = tmp_path / "empty.gitconfig"
    empty.write_text("", encoding="utf-8")
    for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("EMAIL", "")
    res = run(pc, state)
    assert res.status == "updated", res.message
    assert (pc / "src" / "c.py").exists()
    # 사양(사용자 요청): 없으면 익명 값을 자동으로 설정 — 이 레포 설정(.git/config)에만
    cfg = (pc / ".git" / "config").read_text(encoding="utf-8")
    assert U.ANON_EMAIL in cfg and U.ANON_NAME in cfg
    assert empty.read_text(encoding="utf-8") == ""                                  # 전역은 그대로


def test_existing_identity_is_never_overwritten(repos):
    _o, _d, pc, _state = repos
    sh(pc, "config", "--local", "user.name", "사람")
    sh(pc, "config", "--local", "user.email", "person@example.com")
    assert U.ensure_identity(pc) is False
    assert sh(pc, "config", "user.email").strip() == "person@example.com"


# --- 원격 기록을 다시 쓴 뒤(개인정보를 지우려고 강제 푸시) -------------------------------------------
def rewrite(dev, text="v = 'fake'\n"):
    """첫 커밋부터 내용을 바꿔 기록을 다시 쓰고 강제 푸시. 옛 기록과 같은 줄이 서로 달라짐."""
    sh(dev, "checkout", "--orphan", "new")
    (dev / "src" / "a.py").write_text(text, encoding="utf-8")
    sh(dev, "add", "-A")
    sh(dev, "commit", "-m", "rewritten")
    sh(dev, "push", "--force", "origin", "new:main")


def test_follows_a_rewritten_history_instead_of_getting_stuck(repos):
    _o, dev, pc, state = repos
    push(dev, "src/a.py", "v = 'real'\n")
    assert run(pc, state).status == "updated"
    rewrite(dev)
    res = run(pc, state)
    assert res.status == "updated" and "다시 쓰여" in res.message, res.message
    assert (pc / "src" / "a.py").read_text(encoding="utf-8") == "v = 'fake'\n"
    assert sh(pc, "rev-parse", "HEAD") == sh(pc, "rev-parse", "origin/main")
    assert any(b.strip().startswith("syncnote-before-rewrite-") for b in sh(pc, "branch").splitlines())
    assert run(pc, state).status == "up_to_date"                          # 다음부터는 평소대로


def test_local_commits_are_put_back_on_the_new_history(repos):
    _o, dev, pc, state = repos
    assert run(pc, state).status == "up_to_date"
    sh(pc, "fetch", "origin")
    (pc / "notes.txt").write_text("local\n", encoding="utf-8")
    sh(pc, "add", "notes.txt")
    sh(pc, "commit", "-m", "local only")
    (pc / "untracked.txt").write_text("keep\n", encoding="utf-8")
    rewrite(dev)
    res = run(pc, state)
    assert res.status == "updated" and "1개 다시 얹음" in res.message, res.message
    assert (pc / "notes.txt").exists() and (pc / "untracked.txt").read_text(encoding="utf-8") == "keep\n"
    assert (pc / "src" / "a.py").read_text(encoding="utf-8") == "v = 'fake'\n"


def test_a_local_commit_that_clashes_is_left_on_the_backup_branch(repos):
    _o, dev, pc, state = repos
    sh(pc, "fetch", "origin")
    (pc / "src" / "a.py").write_text("v = 'mine'\n", encoding="utf-8")
    sh(pc, "commit", "-am", "local edit")
    rewrite(dev)
    res = run(pc, state)
    assert res.status == "updated" and "가지 syncnote-before-rewrite-" in res.message, res.message
    assert (pc / "src" / "a.py").read_text(encoding="utf-8") == "v = 'fake'\n"
    assert not (pc / ".git" / "CHERRY_PICK_HEAD").exists() and sh(pc, "status", "--porcelain") == ""
    keep = next(b.strip() for b in sh(pc, "branch").splitlines() if "syncnote-before-rewrite-" in b)
    assert "mine" in sh(pc, "show", f"{keep}:src/a.py")


def test_a_normal_update_never_takes_the_rewrite_path(repos):
    _o, dev, pc, state = repos
    run(pc, state)
    push(dev, "src/a.py", "v = 9\n")
    res = run(pc, state)
    assert res.status == "updated" and "다시 쓰여" not in res.message
    assert not any("syncnote-before-rewrite-" in b for b in sh(pc, "branch").splitlines())
