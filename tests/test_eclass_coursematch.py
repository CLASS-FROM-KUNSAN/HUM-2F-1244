"""과목 셀렉터 퍼지 매칭."""

from syncnote.eclass import coursematch as cm

COURSES = [
    ("C001", "운동과건강"),
    ("C002", "영어2"),
    ("C003", "자료구조및알고리즘"),
    ("C004", "Python 프로그래밍"),
]


def _sel(selectors, **kw):
    return cm.select(COURSES, selectors, id_of=lambda c: c[0],
                     name_of=lambda c: c[1], **kw)


def test_spacing_and_case_do_not_matter():
    r = _sel(["운동 과 건강", "python프로그래밍"])
    assert [c[0] for c in r.selected] == ["C001", "C004"]


def test_syllable_order_does_not_matter():
    assert cm.ratio("건강과운동", "운동과건강") == 1.0
    assert _sel(["건강과운동"]).selected == [COURSES[0]]


def test_short_alias_matches_by_containment():
    assert _sel(["자료구조"]).selected == [COURSES[2]]


def test_course_code_exact_match_wins():
    r = _sel(["c003"])
    assert r.selected == [COURSES[2]] and r.matches[0].score == 1.0


def test_below_threshold_is_skipped_never_falls_back_to_all():
    r = _sel(["양자역학"])
    assert r.selected == [] and r.all_failed


def test_duplicates_are_removed():
    r = _sel(["운동과건강", "건강 운동과", "C001"])
    assert r.selected == [COURSES[0]]


def test_split_selectors():
    assert cm.split_selectors("영어2, 운동과건강;자료구조\n\n") == [
        "영어2", "운동과건강", "자료구조"]
    assert cm.split_selectors("") == []


# -- 크롤러 필터 연결 ------------------------------------------------------
def _filter(include, exclude=()):
    from types import SimpleNamespace

    from syncnote.eclass.crawler import Course, Crawler, Stats

    courses = [Course(cid, name) for cid, name in COURSES] + [Course("C005", "영어1")]
    fake = SimpleNamespace(stats=Stats())
    out = Crawler.filter_courses(fake, courses, list(include), list(exclude))
    return [c.course_id for c in out], fake.stats


def test_filter_substring_still_takes_every_hit():
    ids, _ = _filter(["영어"])
    assert ids == ["C002", "C005"]


def test_filter_falls_back_to_fuzzy_for_reordered_names():
    ids, stats = _filter(["건강 운동과", "영어2"])
    assert ids == ["C001", "C002"] and not stats.errors


ALL_IDS = ["C001", "C002", "C003", "C004", "C005"]


def test_filter_unmatched_selector_falls_back_to_all_courses():
    ids, stats = _filter(["양자역학"])
    assert ids == ALL_IDS and not stats.errors


def test_filter_partial_miss_also_takes_all_so_nothing_is_lost():
    ids, _ = _filter(["영어2", "양자역학"])
    assert ids == ALL_IDS


def test_filter_fallback_still_honours_exclude():
    ids, _ = _filter(["양자역학"], exclude=["영어"])
    assert ids == ["C001", "C003", "C004"]


LONG = "인공지능융합학과 캡스톤디자인 실습과 응용"


def _filter_names(include, names):
    from types import SimpleNamespace

    from syncnote.eclass.crawler import Course, Crawler, Stats
    courses = [Course(f"X{i}", n) for i, n in enumerate(names)]
    return [c.name for c in Crawler.filter_courses(SimpleNamespace(stats=Stats()), courses, list(include), [])]


def test_filter_does_not_pick_a_long_name_for_anything():
    names = [LONG, "영어2", "경영학원론"]
    for typed in ("영어회화", "직접 쓴 과목", "경제학원론", "일반화학"):
        assert _filter_names([typed], names) == names, typed          # 엉뚱한 하나 대신 전 과목
    assert _filter_names(["캡스톤 디자인"], names) == [LONG]            # 실제로 들어 있으면 고름


def test_one_different_word_is_another_course():
    for a, b in (("일반물리학실험1", "일반물리학실험2"), ("프로그래밍실습1", "프로그래밍실습2"), ("영어1", "영어2"),
                 ("C프로그래밍실습", "Java프로그래밍실습"), ("일반물리학", "일반생물학"),
                 ("현대영문학의이해", "현대국문학의이해"), ("통계학개론", "교육학개론")):
        assert cm.ratio(a, b) < cm.AUTO_THRESHOLD, (a, b)


def test_small_mistakes_are_still_found():
    for typed, name in (("자료 구조 알고리즘", "자료구조및알고리즘"), ("컴퓨터네트웍크", "컴퓨터네트워크"),
                        ("Web Programming", "WebProgramming"), ("입문 파이썬", "파이썬입문")):
        assert cm.ratio(typed, name) >= cm.AUTO_THRESHOLD, (typed, name)


def test_filter_takes_every_section_of_the_same_course():
    """이름이 같은 분반이 둘이면, 띄어쓰기를 달리 적어도 둘 다 받음."""
    assert _filter_names(["자료 구조"], ["자료구조", "자료구조", "영어2"]) == ["자료구조", "자료구조"]


def test_workflow_passes_courses_only_through_env():
    """입력값을 run 스크립트에 ${{ }} 로 끼우면 셸 주입이 됩니다."""
    from pathlib import Path

    wf = (Path(__file__).resolve().parents[1] / ".github/workflows/eclass-sync.yml"
          ).read_text(encoding="utf-8")
    assert "SYNCNOTE_ECLASS_COURSES: ${{ github.event.inputs.courses" in wf
    run_lines = [ln for ln in wf.splitlines()
                 if "inputs.courses" in ln and "SYNCNOTE_ECLASS_COURSES:" not in ln
                 and "description" not in ln]
    assert run_lines == [], run_lines
