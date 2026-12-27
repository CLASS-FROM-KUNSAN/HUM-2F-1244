"""공개 수강편람(수업시간표 엑셀)에서 요일·시각·강의실 읽기."""

import io
import json
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS
from xml.sax.saxutils import escape

import pytest

from syncnote.eclass import handbook as H
from syncnote.eclass import schedule as S

HEAD = ["학수번호", "교과목명", "분반", "담당교원", "시간표", "대면/\n비대면"]
ROWS = [["102176", "영어2", "23", "김비밀", "목1 2 [인문관-1331]", "대면"],
        ["101765", "스키", "01", "이비밀", "토① ② [집중강의(야외)]", "대면"],
        ["111111", "엇갈림", "01", "가", "월1 [가-101]", "대면"], ["111111", "엇갈림", "01", "가", "월2 [가-101]", "대면"]]


def book(rows=ROWS, extra=""):
    """진짜 파일처럼: 1줄 제목, 2줄 빈 줄, 3줄 머리글. 글은 sharedStrings 에."""
    words, lines = [], []
    for y, row in enumerate([["2026-2 수업시간표"], [], HEAD, *rows], 1):
        cells = ""
        for x, t in enumerate(row):
            words.append(t)
            cells += f'<c r="{chr(66 + x)}{y}" t="s"><v>{len(words) - 1}</v></c>'
        lines.append(f'<row r="{y}">{cells}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("xl/sharedStrings.xml", f"{extra}<sst {ns}>" + "".join(f"<si><t>{escape(w)}</t></si>" for w in words) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{''.join(lines)}</sheetData></worksheet>")
    return out.getvalue()


def a(path, title, **q):
    return f'<a href="{path}?{"&amp;".join(f"{k}={v}" for k, v in q.items())}" title="{title}">{title[:9]}..</a>'


class Site:
    """실제 게시판 HTML 의 모양(2026-12)."""

    def __init__(self, page=2, xlsx=None):
        self.seen, self.page, self.xlsx, self.down = [], page, xlsx or book(), False

    def __call__(self, path, **q):
        self.seen.append((path, q))
        if self.down:
            raise OSError("끊김")
        if path.endswith("list.kunsan"):
            n = q["startPage"]
            title = "[학사공지] 2026학년도 2학기 수강편람(수강안내서) 안내" if n == self.page else "[학사공지] 2026학년도 1학기 수강편람 안내"
            return (a("/board/view.kunsan", title, boardId="B", dataSid=70 + n) + f"<td>\n2026-{9 - n:02d}-01 </td>").encode()
        if path.endswith("view.kunsan"):
            return "".join(a("/board/download.kunsan", t, dataSid=q["dataSid"], fileSid=f) for f, t in (
                (1, "(붙임1)2026학년도2학기수강편람(수강안내서).pdf"), (2, "(붙임2)2026학년도2학기교양·교직·자유선택수업시간표.xlsx"),
                (5, "(붙임5)2026학년도2학기OCU개설교과목.xlsx"))).encode()
        assert q["fileSid"] == "2", "시간표가 아닌 파일을 받음"
        return self.xlsx


@pytest.mark.parametrize("raw, want", [
    ("월3 4,수1 [인문관-1105]", "월 11:10~13:00 인문관-1105, 수 09:10~10:00 인문관-1105"),
    ("화6 7 [공학3-13225],화⑧ ⑨ [공학3-13226(PC실)]", "화 14:10~16:00 공학3-13225, 화 16:10~18:00 공학3-13226(PC실)"),
    ("월6 7,수⑥⑦ [공학3-13524(PC실)]", "월·수 14:10~16:00 공학3-13524(PC실)"),
    ("화11 12 13 [인문관-1]", "화 19:10~22:00 인문관-1"),
])
def test_cell(raw, want):
    assert S.text(H.parse_cell(raw).meetings) == want


@pytest.mark.parametrize("raw", ["", "추후공지", "월3 4 [가-1] 외", "월99 [가-1]", "월 [가-1]", "3 4 [가-1]"])
def test_unknown_notation_is_not_guessed(raw):
    assert H.parse_cell(raw) is None


@pytest.mark.parametrize("raw", ["토① ② [집중강의(야외)]", "수4,금3 4 [원격강의]"])
def test_classes_that_do_not_meet_weekly_have_no_time(raw):
    """시간을 남기면 매주 그 시각에 녹화함."""
    f = H.parse_cell(raw)
    assert f.meetings == [] and "매주 하는 수업이 아님" in f.note


def test_course_code():
    assert H.split_code("2026210217623") == (2026, 2, "10217623")
    for bad in ("", "C001", "2026310217623", "202621021762"):
        assert H.split_code(bad) is None


def test_workbook():
    got = H.read_workbook(book())
    assert sorted(got) == ["10176501", "10217623"]                       # 서로 다르게 적힌 과목은 안 씀
    with pytest.raises(H.HandbookError):
        H.read_workbook(b"<html>")
    with pytest.raises(H.HandbookError):
        H.read_workbook(book(extra='<!DOCTYPE x [<!ENTITY a "b">]>'))


IDS = ["2026210217623", "2026210176501", "2026299999901", "MOOC"]


def test_lookup_caches_and_survives_a_dead_site(tmp_path):
    site = Site()
    kw = {"get": site, "pause": 0}
    got = H.lookup(IDS, tmp_path, now=1000, **kw)
    assert sorted(got) == sorted(IDS[:2]) and S.text(got[IDS[0]].meetings) == "목 09:10~11:00 인문관-1331"
    raw = (tmp_path / H.FILE_NAME).read_text(encoding="utf-8")
    assert "비밀" not in raw and "영어2" not in raw                       # 교수명도 과목명도 안 남김
    n = len(site.seen)
    assert H.lookup(IDS, tmp_path, now=1000 + H.KEEP_SEC - 1, **kw) == got and len(site.seen) == n
    H.lookup(IDS, tmp_path, now=1000 + H.KEEP_SEC, **kw)
    assert not any("list" in p for p, _q in site.seen[n:])               # 글 번호를 알면 목록을 다시 훑지 않음
    site.down = True
    assert H.lookup(IDS, tmp_path, now=9e9, **kw) == got
    assert H.lookup(IDS, tmp_path / "new", **kw) == {}


def test_search_stops_at_old_posts(tmp_path):
    site = Site(page=99)
    assert H.lookup(IDS, tmp_path, get=site, pause=0) == {}
    assert len(site.seen) <= 6


def test_not_used_on_github_actions(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    site = Site()
    assert H.lookup(IDS, tmp_path, get=site, pause=0) == {} and site.seen == [] and not list(tmp_path.iterdir())


def test_crawler_prefers_handbook_over_the_timetable_page(tmp_path, monkeypatch):
    from syncnote.eclass import crawler as C
    from syncnote.eclass.urls import Site as Url
    from syncnote.paths import Layout
    from syncnote.state import Store
    monkeypatch.setattr(H, "_get", Site())
    monkeypatch.setattr(H, "DELAY_SEC", 0)
    week = [[{"t": t, "h": True} for t in ("교시", "월", "화", "수", "목", "금", "토")],
            [{"t": t} for t in ("1교시", "승마입문 / 박", "", "", "", "", "스키 / 이")]]
    page = NS(evaluate=lambda _js: json.dumps([week]))
    c = C.Crawler(NS(page=page, goto=lambda _u: None), Url(), Layout(tmp_path), Store.open(tmp_path / "s.json"), term="t", menus={})
    rows = [C.Course(IDS[0], "영어2_23", "김"), C.Course(IDS[1], "스키_01", "이"), C.Course("2026299999901", "승마입문_01", "박"),
            C.Course("X", "의무교육", "")]
    c.read_schedule(rows)
    assert S.text(rows[0].meetings) == "목 09:10~11:00 인문관-1331"
    assert rows[1].meetings == [] and "집중강의" in rows[1].note           # eClass 표의 토요일을 쓰지 않음
    assert S.text(rows[2].meetings) == "월 09:10~10:00"                   # 편람에 없으면 eClass 에서
    assert rows[3].meetings is None


def test_only_the_school_site_is_contacted():
    src = Path(H.__file__).read_text(encoding="utf-8")
    assert re.findall(r"https?://[^{\"'\s]+", src) == ["http://schemas.openxmlformats.org/spreadsheetml/2006/main}"]
    assert H.HOST == "www.kunsan.ac.kr"
