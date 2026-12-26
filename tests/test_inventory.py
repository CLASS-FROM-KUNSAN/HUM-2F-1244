"""실기기 인벤토리(이슈에 필수 첨부) · Windows 지원 판정."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from syncnote import incidents
from syncnote import inventory as inv

USER_CMD = ('Get-ChildItem | ForEach-Object { $size = if ($_.PSIsContainer) { (Get-ChildItem $_.FullName -Recurse '
            '-File -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum } else { $_.Length }; '
            '[PSCustomObject]@{ Name = $_.Name; Type = if ($_.PSIsContainer) { "Folder" } else { "File" }; '
            '"Size(MB)" = [math]::Round($size / 1MB, 2) } } | Sort-Object "Size(MB)" -Descending')


def test_folder_size_command_is_the_users_verbatim():
    assert inv.FOLDER_SIZE_PS == USER_CMD


def _fake_collect(tmp_path, **kw):
    calls = []

    def ps(script, timeout, cwd=None):
        calls.append((script, cwd))
        if "Win32_PnPSignedDriver" in script:
            raise RuntimeError("WMI 고장")
        return f"OUT {script[:20]} token=ghp_abcdefghijklmnopqrstuvwxyz0123 홍길동"

    roots = [("사용자 홈", tmp_path), ("녹화 데이터 폴더", tmp_path / "없음"), ("C:\\ 드라이브 루트", tmp_path)]
    return inv.collect(ps=ps, sysinfo=lambda t: "Host Name: PC1", roots=roots, **kw), calls


def test_collect_has_every_required_section(tmp_path):
    data, calls = _fake_collect(tmp_path)
    titles = [s[0] for s in data["sections"]]
    for want in ("시스템 정보", "드라이버 정보", "전체 장치 목록", "전체 프로그램 목록", "전체 저장공간"):
        assert want in titles
    folder = [t for t in titles if t.startswith("폴더 크기")]
    assert len(folder) == 3
    body = {s[0]: s[1] for s in data["sections"]}
    assert body["드라이버 정보"].startswith("(수집 실패")            # 한 칸 실패해도 나머지는 올라감
    assert body["폴더 크기 — 녹화 데이터 폴더 (" + str(tmp_path / "없음") + ")"] == "(폴더 없음)"
    sizes = [(s, c) for s, c in calls if s.startswith(USER_CMD)]
    assert sizes and all(c == tmp_path for _, c in sizes)          # 그 폴더에서 사용자 명령 그대로
    joined = "\n".join(s[1] for s in data["sections"])
    assert "ghp_" not in joined and "[비밀값 가림]" in joined      # 비밀값만 가림
    assert "홍길동" in joined                                       # 개인정보는 사용자 결정으로 그대로


def test_light_collect_skips_the_slow_drive_root(tmp_path):
    data, _ = _fake_collect(tmp_path, heavy=False)
    assert any("C:" in s for s in data["skipped"])
    assert not any("C:\\ 드라이브" in s[0] for s in data["sections"])


def test_chunks_fit_github_and_keep_code_fences_balanced():
    text = "\n".join(["<details>", "```"] + [f"line {i} " + "x" * 200 for i in range(2000)] + ["```", "</details>"])
    parts = inv.chunks(text, limit=60000)
    assert len(parts) > 1
    for p in parts:
        assert len(p) <= 60000
        assert p.count("```") % 2 == 0
    lines = [ln for p in parts for ln in p.splitlines() if ln.startswith("line ")]
    assert len(lines) == 2000


def test_comments_are_numbered():
    data = {"collected_at": time.time(), "sections": [["시스템 정보", "a\n" * 40000, 1.0]], "skipped": []}
    cs = inv.comments(data, "PC1")
    assert len(cs) > 1 and cs[0].endswith(f"(인벤토리 1/{len(cs)})_")


@pytest.mark.parametrize("major,build,name,ok", [(10, 19045, "Windows 10", True), (10, 26100, "Windows 11", True),
                                                 (6, 7601, "Windows 7", False)])
def test_windows_support(major, build, name, ok):
    v = inv.WinVersion(major=major, build=build, product="Windows 7 Professional" if major == 6 else "Windows 10 Pro")
    assert v.supported is ok
    assert v.name.startswith(name)


# ---------------------------------------------------------------------------
# 이슈에 필수 첨부
# ---------------------------------------------------------------------------
class FakeTransport:
    def __init__(self):
        self.issues: dict[int, dict] = {}

    def create(self, title, body, labels):
        n = len(self.issues) + 1
        self.issues[n] = {"title": title, "body": body, "comments": []}
        return n

    def comment(self, number, body):
        self.issues[number]["comments"].append(body)

    def is_open(self, number):
        return number in self.issues

    def find_open(self, title, labels):
        return None


def _item(code="AUDIO.X"):
    return {"at": time.time(), "machine": "PC1", "code": code, "title": "문제", "severity": "error",
            "logger": "syncnote.x", "level": "ERROR", "message": "고장", "command": "record"}


def _reporter(tmp_path, transport):
    state = tmp_path / "state"
    r = incidents.Reporter(state, lambda: transport)
    r.dir.mkdir(parents=True, exist_ok=True)
    return r, state


def _queue(r, *items):
    r.queue.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items), encoding="utf-8")


def test_new_issue_gets_os_row_and_inventory_comments(tmp_path, monkeypatch):
    monkeypatch.setattr(inv, "spawn_collector", lambda d=None: False)
    t = FakeTransport()
    r, state = _reporter(tmp_path, t)
    inv.save({"collected_at": time.time(), "sections": [["시스템 정보", "Host Name: PC1", 1.0]], "skipped": []},
             state / "inventory")
    _queue(r, _item())
    r.flush()
    issue = t.issues[1]
    assert "| OS |" in issue["body"]
    assert any("실기기 인벤토리" in c and "Host Name: PC1" in c for c in issue["comments"])


def test_issue_without_inventory_yet_is_attached_later(tmp_path, monkeypatch):
    spawned = []
    monkeypatch.setattr(inv, "spawn_collector", lambda d=None: spawned.append(d) or True)
    t = FakeTransport()
    r, state = _reporter(tmp_path, t)
    _queue(r, _item())
    r.flush()
    assert spawned and t.issues[1]["comments"] == []
    assert json.loads(r.index.read_text(encoding="utf-8"))["PC1|AUDIO.X"]["inventory"] == "pending"
    # 뒤에서 모으기가 끝남 → 새 로그가 없어도 다음 전송 때 붙음
    inv.save({"collected_at": time.time(), "sections": [["전체 저장공간", "C: 100GB", 1.0]], "skipped": []},
             state / "inventory")
    r.flush()
    assert any("C: 100GB" in c for c in t.issues[1]["comments"])
    assert json.loads(r.index.read_text(encoding="utf-8"))["PC1|AUDIO.X"]["inventory"] == "done"


# ---------------------------------------------------------------------------
# 오래된 Windows 도 막지 않음(사용자 결정 2026-12-26 v2) — 안내만, 14393 반드시 설치
# ---------------------------------------------------------------------------
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


@pytest.mark.parametrize("name", ["setup", "doctor"])
def test_setup_and_doctor_show_the_notice_first_but_never_stop(name):
    lines = (SCRIPTS / f"{name}.bat").read_bytes().decode("ascii").splitlines()
    code = [ln for ln in lines if ln.strip() and not ln.lstrip().upper().startswith("REM")]
    assert code[0].lower() == "@echo off"
    assert code[1] == 'if /i not "%~1"=="--json" call "%~dp0_os_check.bat"'
    assert "errorlevel" not in code[2].lower(), "안내 뒤에 멈추는 분기가 없어야 함"


def test_os_check_never_exits_nonzero():
    t = (SCRIPTS / "_os_check.bat").read_bytes().decode("ascii")
    exits = [ln.strip().lower() for ln in t.splitlines() if ln.strip().lower().startswith(("exit", "if")) and "exit /b" in ln.lower()]
    assert exits and all(e.endswith("exit /b 0") for e in exits)
    assert "CurrentMajorVersionNumber" in t and "GEQ 17763" in t
    assert "| find" not in t, "PATH 에 유닉스 find 가 먼저 있으면 깨짐"
    for m in ("os_unsupported", "os_old_win10"):
        assert (SCRIPTS / "msg" / f"{m}.txt").exists()


def test_old_win10_flag():
    assert inv.WinVersion(major=10, build=14393).old_win10 and inv.WinVersion(major=10, build=14393).supported
    assert not inv.WinVersion(major=10, build=19045).old_win10
