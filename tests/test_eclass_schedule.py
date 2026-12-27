"""eClass 화면에서 요일·시각·강의실 읽기."""

from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from syncnote.eclass import catalog
from syncnote.eclass import schedule as S

C = [NS(course_id="2026211605005", name="자료구조_05", professor="김교수"),
     NS(course_id="2026211784801", name="영어2_01", professor="박교수"),
     NS(course_id="2026211784823", name="영어2_23", professor="이교수"),
     NS(course_id="2026210176501", name="자료구조론_01", professor="최교수"),
     NS(course_id="2026211562501", name="아주 긴 이름의 캡스톤디자인_01", professor="정교수")]


def cell(t="", h=False, r=1, c=1, ids=()):
    return {"t": t, "h": h, "r": r, "c": c, "ids": list(ids)}


def row(*cells):
    return [c if isinstance(c, dict) else cell(c) for c in cells]


def head(*names):
    return [cell(n, True) for n in names]


@pytest.mark.parametrize("raw, want", [
    ("화6·7, 목4", "화 14:10~16:00, 목 12:10~13:00"),
    ("월,수 10:10~11:00", "월·수 10:10~11:00"),
    ("월수금 2", "월·수·금 10:10~11:00"),
    ("수 3-4교시(공학관 301)", "수 11:10~13:00 공학관 301"),
    ("월요일 1~3교시 / 공학관 301호, 목요일 5교시 / 본관 2층", "월 09:10~12:00 공학관 301호, 목 13:10~14:00 본관 2층"),
    ("화1,2,5", "화 09:10~11:00, 화 13:10~14:00"),
    ("2026년 9월 1일 2시간", ""), ("총 30시간", ""), ("월 3시간", ""), ("수업 3", ""), ("토 16", ""), ("", ""),
])
def test_when(raw, want):
    assert S.text(S.parse_when(raw)) == want


def test_week_table():
    t = [head("교시", "월", "화", "수", "목", "금"),
         row(cell("1교시", True), "", cell("자료구조_05\n김교수\n공학관 301", r=2), "", "", ""),
         row(cell("2교시", True), cell("영어2\n이교수\n(본관 205호)"), "", "", ""),
         row(cell("3교시", True), "", "", cell("자료구조론", ids=["2026210176501"]), "영어2", "점심시간")]
    got = S.read_week([t], C)
    assert S.text(got["2026211605005"]) == "화 09:10~11:00 공학관 301"           # 세로로 합친 칸
    assert S.text(got["2026211784823"]) == "월 10:10~11:00 본관 205호"          # 분반은 교수명으로
    assert S.text(got["2026210176501"]) == "수 11:10~12:00"                     # 자료구조 가 아니라 자료구조론
    assert "2026211784801" not in got                                            # 어느 분반인지 모르면 안 읽음


@pytest.mark.parametrize("text", [
    "자료구조 / 김교수\n영어2 / 이교수", "자료구조 / 김교수 영어2 / 이교수", "자료구조 / 김교수, 영어2 / 이교수",
    "자료구조 / 김교수영어2 / 이교수", "자료구조_05 / 김교수\n\n영어2_23 / 이교수", "영어2 / 이교수\n자료구조 / 김교수"])
def test_two_courses_in_one_cell(text):
    """실제 화면(2026-12)에 한 칸에 두 과목이 든 곳이 있어 뒤의 과목을 놓쳤음."""
    t = [head("교시", "월", "화", "수", "목", "금", "토"), row("0교시\n08:10~09:00", "", "", "", "", "", text),
         row("1교시\n09:10~10:00", "", "", "", "", "", text)]
    got = S.read_week([t], C)
    assert {k: S.text(v) for k, v in got.items()} == {
        "2026211605005": "토 08:10~10:00", "2026211784823": "토 08:10~10:00"}      # 교수명을 강의실로 읽지도 않음


def test_unread_lists_only_courses_on_the_page():
    t = [head("교시", "월", "화", "수", "목", "금"), row("1교시", "자료구조 / 김교수", "영어2 / 모르는교수", "", "", "")]
    got = S.read_week([t], C)
    assert list(got) == ["2026211605005"]
    assert {c.name for c in S.unread([t], C, got)} == {"영어2_01", "영어2_23"}       # 화면에 없는 과목은 안 나옴


@pytest.mark.parametrize("text, want", [
    ("자료구조 영어2 / 김교수 이교수", {"2026211605005", "2026211784823"}),    # 이름 먼저, 교수명 뒤에 같은 차례
    ("자료구조 영어2 / 최교수 이교수", {"2026211784823"}),                     # 실기(2026-12): 교수가 다른 과목 이름이 섞임
])
def test_a_name_with_another_courses_professor_is_not_read(text, want):
    """그대로 읽으면 그 과목을 매주 토요일에 녹화했음(공식 수강편람에는 그 시간에 없음)."""
    t = [head("교시", "월", "화", "수", "목", "금", "토"), row("1교시\n09:10~10:00", "", "", "", "", "", text)]
    assert set(S.read_week([t], C)) == want


def test_period_zero():
    assert S.text(S.parse_when("월0·1")) == "월 08:10~10:00"


def test_week_table_uses_printed_clock():
    t = [head("시간", "월", "화", "수", "목", "금"), row("09:00~09:50", "자료구조_05", "", "", "", ""),
         row("10:00~10:50", "자료구조_05", "", "", "", "")]
    assert S.text(S.read_week([t], C)["2026211605005"]) == "월 09:00~10:50"


def test_list_table():
    t = [head("번호", "과목명", "담당교수", "요일/시간", "강의실"),
         row("1", "자료구조_05", "김교수", "화1·2", "공학관 301"), row("2", "영어2_23", "이교수", "목 5교시", "본관 205")]
    got = S.read_week([t], C)
    assert S.text(got["2026211605005"]) == "화 09:10~11:00 공학관 301"
    assert S.text(got["2026211784823"]) == "목 13:10~14:00 본관 205"


def test_plan_table():
    side = [[cell("교과목명", True), cell("자료구조"), cell("강의시간", True), cell("화1·2")],
            [cell("강의실", True), cell("공학관 301"), cell("학점", True), cell("3")]]
    assert S.text(S.read_plan([side])) == "화 09:10~11:00 공학관 301"
    below = [head("강의시간", "강의실"), row("목 5", "본관 205")]
    assert S.text(S.read_plan([below])) == "목 13:10~14:00 본관 205"
    assert S.read_plan([[head("주차", "내용"), row("월 3", "9월 1일")]]) == []


def test_rooms_from_plan_only_fill_gaps():
    had, got = S.parse_when("화1 목2(공학관 301)"), S.parse_when("화1(본관 205) 목2(본관 205)")
    assert S.text(S.with_rooms(had, got)) == "화 09:10~10:00 본관 205, 목 10:10~11:00 공학관 301"
    assert S.with_rooms([], got) == got


def test_catalog_keeps_schedule_when_a_later_read_fails(tmp_path, monkeypatch):
    c = NS(course_id="A", name="자료구조", professor="김교수", meetings=S.parse_when("화1·2(공학관 301)"))
    catalog.save(tmp_path, "2026-2", [c])
    c.meetings = None                                     # 이번에는 모름
    catalog.save(tmp_path, "2026-2", [c])
    e = catalog.load(tmp_path)[0]
    assert e.info == "김교수 · 화 09:10~11:00 공학관 301"
    assert e.info in catalog.judge("자료구조", "A", [e]).text
    c.meetings, c.note = [], "집중강의(야외) · 매주 하는 수업이 아님"          # 매주 하는 수업이 없는 것을 알게 됨
    catalog.save(tmp_path, "2026-2", [c])
    e = catalog.load(tmp_path)[0]
    assert e.meetings == () and e.info.endswith("매주 하는 수업이 아님")


def test_nothing_personal_is_stored_on_github_actions(tmp_path, monkeypatch):
    """Actions 는 state 폴더를 캐시·진단 자료로 저장소에 올림."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    p = catalog.save(tmp_path, "2026-2", [NS(course_id="A", name="자료구조", professor="김교수",
                                             meetings=S.parse_when("화1·2(공학관 301)"))])
    raw = p.read_text(encoding="utf-8")
    assert "자료구조" in raw and not any(x in raw for x in ("김교수", "공학관", "09:10"))


NOW = {"name": "", "course_id": "", "professor": "", "room": "", "days": [], "start": "09:00", "end": "10:30"}


def test_fill():
    a = catalog.Entry("A", "자료구조", professor="김교수", meetings=tuple(S.parse_when("화1·2(공학관 301), 목5(본관 205)")))
    b = catalog.Entry("B", "영어2", professor="이교수", meetings=tuple(S.parse_when("수3(본관 101)")))
    n = catalog.Entry("N", "모르는과목")
    every = [a, b, n]
    v = catalog.fill(a, NOW, every)
    assert v == {"name": "자료구조", "course_id": "A", "professor": "김교수", "room": "공학관 301",
                 "days": ["tue"], "start": "09:10", "end": "11:00"}
    w = catalog.fill(b, v, every)                                    # 다른 과목을 고르면 채웠던 값은 바뀜
    assert (w["professor"], w["days"], w["room"]) == ("이교수", ["wed"], "본관 101")
    x = catalog.fill(n, w, every)                                    # 모르는 과목에 앞 과목 시간이 남지 않음
    assert (x["professor"], x["days"], x["room"]) == ("", [], "")
    mine = {**NOW, "professor": "내가 적음", "days": ["fri"], "start": "18:00", "end": "19:00", "room": "집"}
    k = catalog.fill(a, mine, every)                                 # 직접 적은 값은 그대로
    assert {q: k[q] for q in ("professor", "days", "start", "end", "room")} == {q: mine[q] for q in ("professor", "days", "start", "end", "room")}
    thu = {**NOW, "days": ["thu"], "start": "13:10", "end": "14:00"}
    assert catalog.fill(a, thu, every)["room"] == "본관 205"           # 두 번째 시간의 수업
    assert "따로 추가" in catalog.judge("자료구조", "A", every).text


FIXTURES = sorted((Path(__file__).parent / "fixtures").glob("eclass_*.html"))


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_real_pages_without_a_timetable_give_nothing(path):
    """실제 eClass 화면(과제·게시판·학습 목차 …)의 표를 수업 시간으로 잘못 읽지 않음."""
    pw = pytest.importorskip("playwright.sync_api")
    import json
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch(args=["--no-sandbox"])
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"Chromium 을 띄울 수 없습니다: {exc}")
        page = b.new_page(java_script_enabled=True)
        page.route("**/*", lambda r: r.abort())
        page.set_content(path.read_text(encoding="utf-8", errors="replace"), wait_until="domcontentloaded")
        tables = json.loads(page.evaluate(S.TABLES_JS))
        b.close()
    assert S.read_week(tables, C) == {} and S.read_plan(tables) == []


@pytest.mark.parametrize("week", [True, False])
def test_probe_opens_syllabus_only_when_the_timetable_gives_nothing(tmp_path, week):
    import json

    from syncnote.eclass import probe
    from syncnote.eclass.urls import Site
    timetable = [[head("과목명", "요일/시간"), row("자료구조_05", "화1·2")]] if week else []
    plan = [[[cell("강의시간", True), cell("목 5(본관 205)")]]]

    class Br:
        page = property(lambda s: s)

        def __init__(self):
            self.seen = []

        def goto(self, url):
            self.seen.append(url)

        def content(self):
            return "<html>2601057</html>"

        def evaluate(self, _js):
            url = self.seen[-1]
            return json.dumps(timetable if "menu_00252" in url else plan if "menu_00052" in url else [])
    br, rows = Br(), [{"course_id": c.course_id, "name": c.name, "professor": c.professor} for c in C[:2]]
    told = probe._read_schedule(br, Site(), rows, tmp_path, True)
    if week:
        assert S.text(rows[0]["meetings"]) == "화 09:10~11:00" and rows[1]["meetings"] is None and told["unread"] == []
        assert len(br.seen) == 1
    else:
        assert all(S.text(r["meetings"]) == "목 13:10~14:00 본관 205" for r in rows)
    assert "2601057" not in (tmp_path / "05-학습시간표.html").read_text(encoding="utf-8")
