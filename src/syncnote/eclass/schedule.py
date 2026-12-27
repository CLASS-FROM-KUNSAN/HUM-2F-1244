"""eClass 화면에서 요일·수업 시간·강의실 읽기.

읽는 곳
  1. 내 강의실 > 학습 시간표 (한 화면에 전 과목)
  2. 과목마다 수업 계획서·과목 정보 (1에서 못 찾은 과목만)

화면 모양을 하나로 정해 두지 않고 셋을 다 봅니다.
  - 주간 표: 가로가 요일, 세로가 교시나 시각
  - 목록 표: 과목 · 요일 · 시간 · 강의실 칸
  - 항목 표: '강의시간 | 화6·7' 처럼 이름표와 값이 나란히

확실하지 않으면 안 읽습니다. 이 값이 시간표에 들어가면 그 시각에 녹화하기 때문입니다.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass

from . import coursematch

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_KR = "월화수목금토일"
MAX_PERIOD = 15

# 군산대 교시: 0교시 08:10~09:00, 1교시 09:10~10:00, 그다음부터 1시간 간격(eClass 학습 시간표에 적힌 값).
FIRST_PERIOD, PERIOD_LEN = 9 * 60 + 10, 50


@dataclass(frozen=True)
class Meeting:
    day: str            # "mon".."sun"
    start: str          # "HH:MM"
    end: str
    room: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def from_dict(raw) -> Meeting | None:
    """저장 파일의 한 줄. 손으로 고쳐 틀린 값이면 None."""
    if not isinstance(raw, dict):
        return None
    day, start, end = (str(raw.get(k, "")) for k in ("day", "start", "end"))
    if day not in DAYS or not all(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t) for t in (start, end)) or start >= end:
        return None
    return Meeting(day, start, end, str(raw.get("room", "") or "")[:60])


def allowed() -> bool:
    """교수명·수업 시간·강의실을 남겨도 되는 곳인가. GitHub Actions 는 state 폴더를 캐시와 진단 자료로
    저장소에 올리므로, 거기서는 읽지도 남기지도 않습니다."""
    return os.environ.get("GITHUB_ACTIONS") != "true"


# ---------------------------------------------------------------------------
# 글자 -> 요일·시각
# ---------------------------------------------------------------------------
def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def period(n: int) -> tuple[str, str]:
    at = FIRST_PERIOD + (n - 1) * 60
    return _hhmm(at), _hhmm(at + PERIOD_LEN)


_CLOCK = r"(?:[01]?\d|2[0-3])\s*:\s*[0-5]\d"
_RANGE = re.compile(rf"({_CLOCK})\s*[~\-–]\s*({_CLOCK})")
# 요일 글자는 낱말 가운데나 날짜(9월 1일)에 붙은 것이 아니어야 함
_DAY = rf"(?<![0-9가-힣])[{DAY_KR}](?:요일)?"
_WHEN = re.compile(
    rf"(?P<days>{_DAY}(?:\s*[,·/&]?\s*[{DAY_KR}](?:요일)?)*)(?![가-힣])\s*[:(\[]?\s*"
    rf"(?:(?P<clock>{_CLOCK}\s*[~\-–]\s*{_CLOCK})"
    r"|(?P<periods>\d{1,2}(?!\d|\s*:)(?:\s*교시)?(?:\s*[,·./~\-–]\s*\d{1,2}(?!\d|\s*:)(?:\s*교시)?)*)"
    r"(?!\s*(?:시간|학점|월|일|년|주|명|점|%)))")


def _fix(clock: str) -> str:
    h, m = re.sub(r"\s", "", clock).split(":")
    return f"{int(h):02d}:{m}"


def _runs(text: str) -> list[tuple[int, int]]:
    """'6·7' · '1~3교시' · '3,4,7' → 이어진 교시 묶음."""
    nums: set[int] = set()
    for a, b in re.findall(r"(\d{1,2})(?:\s*교시)?(?:\s*[~\-–]\s*(\d{1,2}))?", text):
        lo, hi = int(a), int(b or a)
        if not 0 <= lo <= hi <= MAX_PERIOD:
            return []
        nums.update(range(lo, hi + 1))
    out: list[tuple[int, int]] = []
    for n in sorted(nums):
        if out and out[-1][1] == n - 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out


def parse_when(text: str, room: str = "") -> list[Meeting]:
    """'화6·7, 목4' · '월,수 10:10~11:00' · '수 3-4교시(공학관 301)' → 수업들."""
    text = unicodedata.normalize("NFKC", text or "")
    found = list(_WHEN.finditer(text))
    out: list[Meeting] = []
    for i, m in enumerate(found):
        tail = text[m.end():found[i + 1].start() if i + 1 < len(found) else len(text)]
        where = _room(tail) or room
        if m["clock"]:
            a, b = _RANGE.search(m["clock"]).groups()
            spans = [(_fix(a), _fix(b))]
        else:
            spans = [(period(a)[0], period(b)[1]) for a, b in _runs(m["periods"])]
        for ch in re.sub(r"요일", "", m["days"]):
            if ch in DAY_KR:
                out += [Meeting(DAYS[DAY_KR.index(ch)], a, b, where) for a, b in spans if a < b]
    return tidy(out)


_ROOM = re.compile(r"[가-힣A-Za-z]*\s?(?:관|동|호관|센터|실|강당|체육관|LAB|Lab)\b.*|.*\d{2,4}\s*호?")


def _room(text: str) -> str:
    """시간 뒤에 붙은 강의실. '(공학관 301)' · ' / 공학관 301호'."""
    t = re.sub(r"\s+", " ", text).strip(" \t()[]/,·:|-")
    t = re.sub(r"^교시\s*", "", t).strip(" ()[]/,·:|-")
    return t if t and len(t) <= 40 and _ROOM.fullmatch(t) and not _RANGE.search(t) else ""


def tidy(meetings: Iterable[Meeting]) -> list[Meeting]:
    """요일·시각 순서로 놓고, 쉬는 시간(15분)만 사이에 둔 같은 강의실 수업은 하나로."""
    out: list[Meeting] = []
    for m in sorted(set(meetings), key=lambda m: (DAYS.index(m.day), m.start, m.end)):
        last = out[-1] if out else None
        if last and last.day == m.day and (last.room == m.room or not last.room or not m.room) \
                and _minutes(m.start) - _minutes(last.end) <= 15:
            out[-1] = Meeting(last.day, last.start, max(last.end, m.end), last.room or m.room)
        else:
            out.append(m)
    return out


def _minutes(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def groups(meetings: Iterable[Meeting]) -> list[tuple[tuple[str, ...], str, str, str]]:
    """시각과 강의실이 같은 요일끼리. 시간표 편집기의 '수업' 하나가 묶음 하나."""
    out: dict[tuple[str, str, str], list[str]] = {}
    for m in meetings:
        out.setdefault((m.start, m.end, m.room), []).append(m.day)
    return [(tuple(days), *key) for key, days in out.items()]


def text(meetings: Iterable[Meeting]) -> str:
    """사람이 볼 한 줄. '화·목 14:10~16:00 공학관 301'."""
    return ", ".join(" ".join(filter(None, ["·".join(DAY_KR[DAYS.index(d)] for d in days), f"{a}~{b}", room]))
                     for days, a, b, room in groups(meetings))


# ---------------------------------------------------------------------------
# 화면의 표
# ---------------------------------------------------------------------------
# 표를 칸 단위로. 안에 표가 또 든 껍데기 표는 버림. ids = 칸의 링크에 든 과목코드.
TABLES_JS = r"""() => {
  const root = document.querySelector('#bodyContent') || document.querySelector('#container') || document.body;
  const say = (e) => (e.innerText || '').replace(/[ \t\u00a0]+/g, ' ').replace(/\s*\n\s*/g, '\n').trim();
  return JSON.stringify(Array.from(root.querySelectorAll('table')).filter(t => !t.querySelector('table')).map(t =>
    Array.from(t.rows).map(r => Array.from(r.cells).map(c => ({
      t: say(c), h: c.tagName === 'TH', r: c.rowSpan || 1, c: c.colSpan || 1,
      ids: Array.from(new Set(c.outerHTML.match(/\b20\d{11}\b/g) || []))})))));
}"""


@dataclass(frozen=True)
class Cell:
    text: str = ""
    head: bool = False
    ids: tuple[str, ...] = ()


Grid = list[list[Cell]]


def grid(rows: Sequence) -> Grid:
    """rowspan·colspan 을 펴서 네모난 표로."""
    out: Grid = []
    hold: dict[int, tuple[int, Cell]] = {}
    for row in rows or []:
        line: list[Cell] = []
        cells = list(row or [])
        while cells or len(line) in hold:
            if len(line) in hold:
                left, c = hold.pop(len(line))
                if left > 1:
                    hold[len(line)] = (left - 1, c)
                line.append(c)
                continue
            raw = cells.pop(0)
            c = Cell(str(raw.get("t") or ""), bool(raw.get("h")), tuple(raw.get("ids") or ()))
            for _ in range(min(int(raw.get("c") or 1), 40)):
                if int(raw.get("r") or 1) > 1:
                    hold[len(line)] = (int(raw["r"]) - 1, c)
                line.append(c)
        out.append(line)
    return out


_SQUASH = re.compile(r"\W+")
_LABELS = {
    "name": ("과목명", "교과목명", "교과목", "과목", "강좌명", "강의명", "수업명"),
    "code": ("과목코드", "강좌번호", "학수번호", "과목번호"),
    "day": ("요일", "강의요일", "수업요일"),
    "when": ("강의시간", "수업시간", "강의시간표", "수업시간표", "시간", "교시", "강의일시", "요일시간", "요일교시",
             "강의시간강의실", "강의시간및강의실", "수업시간강의실", "수업시간및강의실", "시간강의실", "시간장소"),
    "room": ("강의실", "강의장소", "수업장소", "장소"),
    "professor": ("담당교수", "교수명", "교수", "담당교원", "담당교수명", "대표교수", "성명"),
}


def _label(text: str) -> str:
    t = _SQUASH.sub("", re.sub(r"\([^)]*\)", "", text or ""))
    return next((k for k, names in _LABELS.items() if t in names), "")


def _courses_in(text: str, ids: Sequence[str], courses: Sequence) -> list[tuple[object, str]]:
    """칸에 적힌 과목들과, 과목마다 이름부터 다음 과목 앞까지의 글. 한 칸에 둘 이상 들어 있기도 함.
    어느 분반인지 모르는 이름은 뺌. eClass 의 칸은 '과목명 / 교수명' 꼴이고 강의실은 없음(2026-12 확인)."""
    spots: dict[tuple[int, int], list] = {}
    for c in courses:
        name = re.fullmatch(r"(.*?)(?:[_\s(\-]+(\d{2})\)?)?", c.name.strip())
        base = coursematch.squash(name[1])
        if not base:
            continue
        # 이름 앞뒤에 다른 글자가 이어지면 다른 과목(자료구조 ↔ 자료구조론)
        pat = r"\W*".join(map(re.escape, base)) + r"(?:[_\s(\-]*(\d{2}))?(?![0-9가-힣A-Za-z])"
        for m in re.finditer(pat, text, re.I):
            before = text[:m.start()]
            # 줄바꿈 없이 앞 과목의 교수명에 바로 붙은 것은 받음
            if before[-1:].isalnum() and not any(x.professor and before.endswith(x.professor) for x in courses):
                continue
            if not (m[1] and name[2] and m[1] != name[2]):
                spots.setdefault(m.span(), []).append(c)
    picked: list[tuple[int, int]] = []
    for a, b in sorted(spots, key=lambda x: (x[0] - x[1], x[0])):          # 긴 이름부터, 겹치는 짧은 이름은 버림
        if all(b <= x or a >= y for x, y in picked):
            picked.append((a, b))
    picked.sort()
    out = []
    for n, (a, b) in enumerate(picked):
        part = text[a:picked[n + 1][0] if n + 1 < len(picked) else len(text)]
        who = spots[a, b]
        if len(who) > 1:
            who = [c for c in who if c.course_id in ids] or who
        if len(who) > 1:                                    # 분반이 여럿이면 교수명으로
            who = [c for c in who if c.professor and c.professor in part]
        if len(who) == 1:
            out.append((who[0], part))
    out = _check_professors(text, picked, out)
    if not out:                                             # 이름은 달라도 링크의 과목코드가 하나면 그것
        code = [c for c in courses if c.course_id in ids or c.course_id in re.findall(r"\d{13}", text)]
        out = [(code[0], text)] if len(code) == 1 else []
    return out


def _check_professors(text: str, picked: list[tuple[int, int]], out: list[tuple[object, str]]) -> list[tuple[object, str]]:
    """'과목A 과목B / 교수A 교수B' 처럼 이름을 먼저 다 적고 교수명을 뒤에 같은 차례로 적은 칸이면, 차례대로 맞춰 보고
    교수명이 다른 과목은 뺌. 실기(2026-12): 토요일 칸에 교수가 다른 과목의 이름이 섞여 있어, 그대로 읽으면 그 과목을
    매주 토요일에 녹화할 뻔했음(공식 수강편람에는 그 시간에 없음)."""
    if len(picked) < 2 or len(out) != len(picked):
        return out
    names = re.findall(r"[가-힣]{2,4}", text[picked[-1][1]:])
    if len(names) != len(picked):                           # '과목 / 교수' 를 과목마다 적은 보통 칸은 여기서 끝
        return out
    return [(c, part) for (c, part), who in zip(out, names, strict=True) if not c.professor or who in c.professor]


def _day_columns(row: Sequence[Cell]) -> dict[int, str]:
    out = {}
    for i, c in enumerate(row):
        m = re.fullmatch(rf"([{DAY_KR}])(?:요일)?(?:\s*\(?[\d./월일 -]*\)?)?", c.text.replace("\n", " ").strip())
        if m:
            out[i] = DAYS[DAY_KR.index(m[1])]
    return out


def _row_time(cells: Sequence[Cell]) -> tuple[str, str] | None:
    """주간 표 왼쪽 칸: '10:10~11:00' 이 있으면 그것, 없으면 '2교시' 나 '2'."""
    joined = " ".join(c.text for c in dict.fromkeys(cells))
    if m := _RANGE.search(joined):
        return _fix(m[1]), _fix(m[2])
    m = re.search(r"(\d{1,2})\s*교시", joined) or re.fullmatch(r"\s*(\d{1,2})\s*", joined)
    return period(int(m[1])) if m and 0 <= int(m[1]) <= MAX_PERIOD else None


def _cell_room(text: str, course) -> str:
    for part in re.split(r"\n|/|\(|\)", text):
        t = part.strip()
        if t and coursematch.squash(t) not in (coursematch.squash(course.name), coursematch.squash(course.professor)) \
                and not re.search(r"교시|\d:\d\d", t) and coursematch.squash(course.name) not in coursematch.squash(t) \
                and not re.fullmatch(r"\d{1,2}|\d{13}", t) and (room := _room(t)):
            return room
    return ""


def _from_week(g: Grid, courses) -> dict[str, list[Meeting]]:
    out: dict[str, list[Meeting]] = {}
    for top, row in enumerate(g):
        days = _day_columns(row)
        if len(set(days.values())) < 5:
            continue
        first = min(days)
        for line in g[top + 1:]:
            at = _row_time(line[:first])
            if at is None:
                continue
            for i, day in days.items():
                for c, part in _courses_in(line[i].text, line[i].ids, courses) if i < len(line) else ():
                    out.setdefault(c.course_id, []).append(Meeting(day, *at, _cell_room(part, c)))
        break
    return out


def _from_list(g: Grid, courses) -> dict[str, list[Meeting]]:
    out: dict[str, list[Meeting]] = {}
    for top, row in enumerate(g):
        col = {}
        for i, c in enumerate(row):
            if (k := _label(c.text)) and k not in col:
                col[k] = i
        if not (("name" in col or "code" in col) and ("when" in col or "day" in col)):
            continue
        for line in g[top + 1:]:
            get = lambda k: line[col[k]].text.replace("\n", " ") if k in col and col[k] < len(line) else ""  # noqa: B023, E731
            ids = tuple(i for c in line for i in c.ids)
            who = _courses_in("\n".join(filter(None, (get("name"), get("code"), get("professor")))), ids, courses)
            if len(who) == 1:
                out.setdefault(who[0][0].course_id, []).extend(
                    parse_when(f"{get('day')} {get('when')}".strip(), re.sub(r"\s+", " ", get("room")).strip()[:40]))
        break
    return out


def read_week(tables: Iterable, courses: Sequence) -> dict[str, list[Meeting]]:
    """학습 시간표 화면 → {과목코드: 수업들}."""
    out: dict[str, list[Meeting]] = {}
    for rows in tables or []:
        g = grid(rows)
        for cid, ms in (_from_week(g, courses) or _from_list(g, courses)).items():
            out.setdefault(cid, []).extend(ms)
    return {cid: t for cid, ms in out.items() if (t := tidy(ms))}


def unread(tables: Iterable, courses: Sequence, found: dict) -> list:
    """시간표 화면에 이름이 있는데 시간을 못 읽은 과목. 화면에 아예 없는 과목(정해진 시간이 없는 수업)은 뺌."""
    page = coursematch.squash(" ".join(str(c.get("t") or "") for rows in tables or [] for row in rows for c in row))
    return [c for c in courses if c.course_id not in found
            and coursematch.squash(re.sub(r"[_\s(\-]+\d{2}\)?$", "", c.name.strip())) in page]


def read_plan(tables: Iterable) -> list[Meeting]:
    """과목 하나의 수업 계획서·과목 정보 화면 → 수업들. 이름표 옆 칸, 없으면 바로 아래 칸."""
    for rows in tables or []:
        g = grid(rows)
        got: dict[str, str] = {}
        for y, line in enumerate(g):
            for x, c in enumerate(line):
                k = _label(c.text)
                if k not in ("day", "when", "room") or got.get(k):
                    continue
                side = next((n for n in line[x + 1:] if n is not c), None)
                below = g[y + 1][x] if y + 1 < len(g) and x < len(g[y + 1]) else None
                for near in (side, below):
                    if near is not None and near.text and not near.head and not _label(near.text):
                        got[k] = near.text.replace("\n", " ")
                        break
        if ms := parse_when(f"{got.get('day', '')} {got.get('when', '')}".strip(),
                            re.sub(r"\s+", " ", got.get("room", "")).strip()[:40]):
            return ms
    return []


def with_rooms(had: list[Meeting], got: list[Meeting]) -> list[Meeting]:
    """학습 시간표에서 읽은 것이 먼저. 강의실만 비었으면 요일이 같은 계획서의 강의실로 채움."""
    if not had:
        return list(got)
    rooms = {m.day: m.room for m in got if m.room}
    return [Meeting(m.day, m.start, m.end, m.room or rooms.get(m.day, "")) for m in had]
