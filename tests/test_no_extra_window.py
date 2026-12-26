"""뒤에서 띄우는 프로세스가 검은 창을 열지 않는지(실기 2026-12-27: doctor.bat 앞을 새 터미널 창이 가림).

Windows 는 CREATE_NO_WINDOW 를 DETACHED_PROCESS·CREATE_NEW_CONSOLE 과 같이 받으면 무시합니다."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

from syncnote import inventory, tasks

SRC = Path(__file__).resolve().parents[1] / "src" / "syncnote"
FLAGS = {"DETACHED_PROCESS": 0x8, "CREATE_NEW_CONSOLE": 0x10, "CREATE_NEW_PROCESS_GROUP": 0x200, "CREATE_NO_WINDOW": 0x08000000}


@pytest.fixture
def flags(monkeypatch):
    """Windows 의 플래그 값으로, 실제로 띄우지는 않고 받은 플래그만."""
    got = []
    for k, v in FLAGS.items():
        monkeypatch.setattr(subprocess, k, v, raising=False)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: got.append(kw["creationflags"]))
    return got


def quiet(f: int) -> bool:
    return bool(f & FLAGS["CREATE_NO_WINDOW"]) and not f & (FLAGS["DETACHED_PROCESS"] | FLAGS["CREATE_NEW_CONSOLE"])


def test_the_inventory_collector_opens_no_window(tmp_path, monkeypatch, flags):
    monkeypatch.setattr(inventory, "_NO_WINDOW", FLAGS["CREATE_NO_WINDOW"])
    monkeypatch.setattr(inventory, "_live_capture", lambda: "")

    class NT:
        name = "nt"

        def __getattr__(self, k):
            return getattr(__import__("os"), k)
    monkeypatch.setattr(inventory, "os", NT())
    assert inventory.spawn_collector(tmp_path) and len(flags) == 1 and quiet(flags[0])


def test_the_background_task_check_opens_no_window(tmp_path, monkeypatch, flags):
    monkeypatch.setattr(tasks, "_NO_WINDOW", FLAGS["CREATE_NO_WINDOW"])
    monkeypatch.setattr(tasks, "supported", lambda repo: True)
    monkeypatch.setattr(tasks, "due", lambda repo: True)
    monkeypatch.setattr(tasks, "_write_stamp", lambda *a, **k: None)
    assert tasks.spawn_background(tmp_path) and len(flags) == 1 and quiet(flags[0])


def test_nothing_mixes_the_flags_that_cancel_each_other():
    bad = []
    for p in SRC.rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        if "DETACHED_PROCESS" not in text and "CREATE_NEW_CONSOLE" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
                part = ast.get_source_segment(text, node) or ""
                if "NO_WINDOW" in part and ("DETACHED_PROCESS" in part or "NEW_CONSOLE" in part):
                    bad.append(f"{p.name}:{node.lineno}")
    assert not bad, bad
