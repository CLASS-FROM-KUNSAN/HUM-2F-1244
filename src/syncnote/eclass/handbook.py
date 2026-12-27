"""학교 홈페이지에 공개된 수강편람에서 요일·시각·강의실 읽기(로그인 없음).

eClass 에는 강의실이 없습니다. 학사/장학 게시판의 '[학사공지] 2026학년도 2학기 수강편람(수강안내서) 안내'
글에 붙은 수업시간표 엑셀에는 있습니다. `시간표` 칸 하나에 다 들어 있습니다.

    월3 4,수1 [인문관-1105]                              강의실은 앞의 시간 모두에 해당
    화6 7 [공학3-13225],화⑧ ⑨ [공학3-13226(PC실)]        동그라미 숫자는 실습 교시(시각은 같음)

과목은 이름이 아니라 코드로 찾습니다. eClass 과목코드 2026210217623 = 2026년 · 2학기 · 학수번호 102176 · 23분반.

집중강의(몰아서 함)와 원격강의(교실 없음)는 교시가 적혀 있어도 매주 그 시각에 하는 수업이 아니므로
시간을 쓰지 않습니다. 시간표에 넣으면 그 시각마다 녹화하기 때문입니다.

받은 엑셀은 남기지 않습니다(저작물이고 교수명이 들어 있음). 과목코드·요일·시각·강의실만
`<data_dir>/state/handbook.json` 에 두고 7일 동안 다시 받지 않습니다.
"""

from __future__ import annotations

import html
import io
import json
import re
import time
import unicodedata
import urllib.request
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from xml.etree import ElementTree

from .. import netssl
from ..logging_setup import get as get_logger
from . import schedule

log = get_logger("eclass.handbook")

HOST = "www.kunsan.ac.kr"
BOARD = {"boardId": "BBS_0000009", "menuCd": "DOM_000000105001002000", "paging": "ok"}
FILE_NAME = "handbook.json"
KEEP_SEC = 7 * 86400
MAX_PAGES = 40              # 한 쪽 10개. 1년 반쯤
MAX_BYTES = 20 * 1024 * 1024
DELAY_SEC = 0.5


class HandbookError(RuntimeError):
    """수강편람을 읽지 못했습니다."""


@dataclass
class Found:
    """과목 하나. note 가 있으면 매주 하는 수업이 아닌 부분이 있음."""
    meetings: list[schedule.Meeting] = field(default_factory=list)
    note: str = ""


# ---------------------------------------------------------------------------
# 과목코드 · 시간표 칸
# ---------------------------------------------------------------------------
def split_code(course_id: str) -> tuple[int, int, str] | None:
    """eClass 과목코드 → (연도, 학기, 학수번호+분반). 정규 학기가 아니면 None."""
    m = re.fullmatch(r"(20\d{2})([12])(\d{8})", str(course_id).strip())
    return (int(m[1]), int(m[2]), m[3]) if m else None


_CIRCLED = re.compile(r"[\u2460-\u2473\u24ea]")
_PART = re.compile(r"\s*([월화수목금토일])\s*(\d{1,2}(?:\s+\d{1,2})*)\s*(?:\[([^\]]*)\]\s*)?(?:,|$)")
_NOT_WEEKLY = re.compile(r"집중|원격")


def parse_cell(raw: str) -> Found | None:
    """`시간표` 칸. 모르는 표기가 조금이라도 있으면 None(짐작하지 않음)."""
    text = _CIRCLED.sub(lambda m: f" {unicodedata.normalize('NFKC', m[0])} ", str(raw or ""))
    text = re.sub(r"\s+", " ", text).strip()
    parts, at = [], 0
    while at < len(text):
        m = _PART.match(text, at)
        if not m:
            return None
        nums = [int(n) for n in m[2].split()]
        if any(n > schedule.MAX_PERIOD for n in nums):
            return None
        parts.append([m[1], nums, m[3]])
        at = m.end()
    if not parts:
        return None
    room = ""
    for p in reversed(parts):                       # 강의실은 앞쪽 시간 모두에
        room = p[2] = room if p[2] is None else re.sub(r"\s+", " ", p[2]).strip()
    out = Found()
    for day, nums, where in parts:
        if _NOT_WEEKLY.search(where):
            out.note = f"{where} · 매주 하는 수업이 아님"
            continue
        for n in nums:
            out.meetings.append(schedule.Meeting(schedule.DAYS[schedule.DAY_KR.index(day)], *schedule.period(n), where[:60]))
    out.meetings = schedule.tidy(out.meetings)
    return out


# ---------------------------------------------------------------------------
# 엑셀 (필요한 것만. 따로 설치할 것이 없게 표준 라이브러리로)
# ---------------------------------------------------------------------------
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _xml(z: zipfile.ZipFile, name: str) -> ElementTree.Element:
    if z.getinfo(name).file_size > 4 * MAX_BYTES:
        raise HandbookError("엑셀 안의 파일이 너무 큽니다.")
    data = z.read(name)
    if b"<!DOCTYPE" in data[:2000] or b"<!ENTITY" in data:
        raise HandbookError("엑셀 안에 허용하지 않는 내용이 있습니다.")
    return ElementTree.fromstring(data)


def _words(node) -> str:
    """글자 조각을 이음. 한자 읽는 법(rPh)은 뺌."""
    return "".join(t.text or "" for x in node if x.tag != f"{_NS}rPh" for t in ([x] if x.tag == f"{_NS}t" else x.iter(f"{_NS}t")))


def read_sheets(data: bytes) -> Iterable[list[dict[int, str]]]:
    """시트마다 줄 목록. 줄은 {열 번호: 글}."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            shared = [_words(si) for si in _xml(z, "xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in names else []
            for name in sorted(n for n in names if re.fullmatch(r"xl/worksheets/[^/]+\.xml", n)):
                rows = []
                for row in _xml(z, name).iter(f"{_NS}row"):
                    line = {}
                    for c in row.iter(f"{_NS}c"):
                        kind, v = c.get("t"), c.find(f"{_NS}v")
                        text = (_words(c.find(f"{_NS}is")) if kind == "inlineStr" and c.find(f"{_NS}is") is not None
                                else (v.text or "") if v is not None else "")
                        if kind == "s" and text:
                            text = shared[int(text)]
                        col = 0
                        for ch in re.match(r"[A-Z]*", c.get("r", ""))[0]:
                            col = col * 26 + ord(ch) - 64
                        if text.strip() and col:
                            line[col] = text.strip()
                    rows.append(line)
                yield rows
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, IndexError, ValueError) as exc:
        raise HandbookError(f"엑셀을 읽지 못했습니다: {type(exc).__name__}") from exc


def read_workbook(data: bytes) -> dict[str, Found]:
    """수업시간표 엑셀 → {학수번호+분반: 수업}. 교수명 열은 보지 않음."""
    out: dict[str, Found] = {}
    clash: set[str] = set()
    for rows in read_sheets(data):
        col: dict[str, int] = {}
        for line in rows:
            if not col:
                heads = {re.sub(r"\s", "", t): i for i, t in line.items()}
                if {"학수번호", "분반", "시간표"} <= set(heads):
                    col = {k: heads[k] for k in ("학수번호", "분반", "시간표")}
                continue
            no, sec = (re.sub(r"\.0$", "", line.get(col[k], "")) for k in ("학수번호", "분반"))
            if not (no.isdigit() and sec.isdigit() and len(no) <= 6 and len(sec) <= 2):
                continue
            key, got = no.zfill(6) + sec.zfill(2), parse_cell(line.get(col["시간표"], ""))
            if got is None:
                continue
            if key in out and out[key] != got:      # 같은 과목이 다르게 적혀 있으면 어느 쪽도 안 씀
                clash.add(key)
            out[key] = got
    return {k: v for k, v in out.items() if k not in clash}


# ---------------------------------------------------------------------------
# 홈페이지
# ---------------------------------------------------------------------------
def _get(path: str, **params) -> bytes:
    url = f"https://{HOST}{path}?{urlencode({**BOARD, **params})}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (syncnote)"})
    with netssl.urlopen(req, timeout=60) as r:
        if urlsplit(r.geturl()).hostname != HOST:
            raise HandbookError("학교 홈페이지가 아닌 곳으로 넘어갔습니다.")
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HandbookError("받은 파일이 너무 큽니다.")
    return data


_LINK = re.compile(r'<a\b[^>]*?href="([^"]+)"[^>]*?title="([^"]+)"', re.S)


def _links(page: bytes, path: str) -> list[tuple[dict[str, str], str]]:
    """제목이 붙은 링크 가운데 이 경로의 것만. 주소는 값만 뽑고 다시 만들어 씀."""
    out = []
    for href, title in _LINK.findall(page.decode("utf-8", errors="replace")):
        u = urlsplit(html.unescape(href))
        if u.path == path:
            out.append(({k: v[0] for k, v in parse_qs(u.query).items()}, html.unescape(title).strip()))
    return out


def _too_old(page: bytes, year: int, term: int) -> bool:
    """이 쪽의 글이 모두 그 학기 편람이 나올 때보다 앞섰는가."""
    days = re.findall(r">\s*(20\d{2}-\d{2}-\d{2})\s*<", page.decode("utf-8", errors="replace"))
    return bool(days) and max(days) < (f"{year - 1}-11-01" if term == 1 else f"{year}-05-01")


def find_notice(year: int, term: int, get: Callable[..., bytes] = _get, pause: float = DELAY_SEC) -> str:
    """그 학기 수강편람 글 번호. 없으면 빈 글. 게시판 검색은 되지 않아 목록을 차례로 봄."""
    want = re.compile(rf"{year}\s*학년도\s*{term}\s*학기\s*수강편람")
    for n in range(1, MAX_PAGES + 1):
        page = get("/board/list.kunsan", startPage=n)
        for q, title in _links(page, "/board/view.kunsan"):
            if want.search(title) and q.get("dataSid", "").isdigit():
                return q["dataSid"]
        if _too_old(page, year, term):
            break
        time.sleep(pause)
    return ""


def download(year: int, term: int, sid: str = "", get: Callable[..., bytes] = _get,
             pause: float = DELAY_SEC) -> tuple[str, dict[str, Found]]:
    """그 학기의 (글 번호, 전 과목)."""
    log.info("학교 홈페이지에서 %d-%d 수강편람을 받습니다(30초쯤).", year, term)
    sid = sid or find_notice(year, term, get, pause)
    if not sid:
        raise HandbookError(f"{year}학년도 {term}학기 수강편람 글이 아직 없습니다.")
    files = [q["fileSid"] for q, title in _links(get("/board/view.kunsan", startPage=1, dataSid=sid), "/board/download.kunsan")
             if q.get("fileSid", "").isdigit() and re.search(r"시간표.*\.xlsx$", re.sub(r"\s", "", title), re.I)]
    out: dict[str, Found] = {}
    for f in dict.fromkeys(files):
        time.sleep(pause)
        for k, v in read_workbook(get("/board/download.kunsan", startPage=1, dataSid=sid, command="update", fileSid=f)).items():
            out.setdefault(k, v)
    if not out:
        raise HandbookError("수강편람 글에서 수업시간표를 찾지 못했습니다. 글의 모양이 바뀐 것 같습니다.")
    return sid, out


# ---------------------------------------------------------------------------
# 이 PC 에 두고 쓰기
# ---------------------------------------------------------------------------
def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("terms"), dict) else {"terms": {}}
    except (OSError, ValueError):
        return {"terms": {}}


def _courses(block: dict) -> dict[str, Found]:
    rows = block.get("courses")
    return {k: Found([m for x in v.get("meetings") or [] if (m := schedule.from_dict(x))], str(v.get("note", "")))
            for k, v in rows.items() if isinstance(v, dict)} if isinstance(rows, dict) else {}


def lookup(course_ids: Iterable[str], state_dir: Path, *, get: Callable[..., bytes] | None = None,
           now: float | None = None, pause: float = DELAY_SEC) -> dict[str, Found]:
    """eClass 과목코드 → 수업. 편람에 없는 과목은 빠짐. 홈페이지가 안 되면 전에 받은 것을 씀(예외를 올리지 않음)."""
    want: dict[tuple[int, int], dict[str, str]] = {}
    for cid in course_ids:
        if got := split_code(cid):
            want.setdefault(got[:2], {})[got[2]] = cid
    if not want or not schedule.allowed():
        return {}
    path, now, out = Path(state_dir) / FILE_NAME, time.time() if now is None else now, {}
    data = _load(path)
    for (year, term), keys in want.items():
        name = f"{year}-{term}"
        block = data["terms"].get(name)
        block = block if isinstance(block, dict) else {}
        have = _courses(block)
        if not have or not 0 <= now - float(block.get("seen_at") or 0) < KEEP_SEC:
            try:
                known = str(block.get("notice") or "")
                try:
                    sid, have = download(year, term, known, get or _get, pause)
                except HandbookError:
                    if not known:
                        raise
                    sid, have = download(year, term, "", get or _get, pause)      # 글이 새로 올라왔을 때
                data["terms"][name] = {"notice": sid, "seen_at": now, "courses": {
                    k: {"meetings": [m.as_dict() for m in f.meetings], **({"note": f.note} if f.note else {})}
                    for k, f in have.items()}}
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                tmp.replace(path)
            except Exception as exc:  # noqa: BLE001 — 부가 기능. 학교 홈페이지 사정으로 수집을 멈추지 않음
                log.warning("수강편람을 읽지 못했습니다(%s): %s", "전에 받은 것을 씁니다" if have else "수집은 계속",
                            exc if isinstance(exc, HandbookError) else type(exc).__name__)
        out.update({cid: have[k] for k, cid in keys.items() if k in have})
    return out
