"""과목 셀렉터 → 실제 과목 퍼지 매칭.

GitHub Action 환경변수(`SYNCNOTE_ECLASS_COURSES`)나 CLI 인자로 '수집할 과목'을
자유 텍스트로 받습니다. 사용자가 **띄어쓰기를 어떻게 하든, 음절/철자 순서를
어떻게 바꿔 적든** 비슷한 과목을 찾아내야 하므로:

- 조각내기: NFKC → casefold → 한글은 음절 하나씩, 영어 단어와 숫자는 통째로 한 조각.
  조각의 순서와 띄어쓰기는 보지 않습니다.
- 일치율 ∈ [0,1]: 같은 조각의 비율(Dice). 자모 하나만 다른 음절은 오타로 보고 0.6 만 줍니다.
  서로 다른 조각으로 바뀐 자리는 더 깎습니다(실험1 ↔ 실험2). 짧은 약칭이 긴 이름에
  들어 있으면 0.9 까지 줍니다.
  예전에는 자모를 순서 없이 세어서, 이름이 긴 과목은 무엇을 적어도 비슷하다고 나왔습니다.
- 자동 선택(`select`): 일치율이 AUTO_THRESHOLD 이상일 때만 고릅니다. 1위와 붙은 과목(분반 등)은
  모두 고릅니다. 없으면 '매칭 없음'. 과목코드 정확 일치는 1.0 fast-path.
  사람이 보고 고르는 화면(시간표 편집기 · 관리 서버)은 더 느슨한 DEFAULT_THRESHOLD 를 씁니다.

크롤러(`Crawler.filter_courses`)는 이름 일부로 걸리는 셀렉터를 예전처럼
먼저 처리하고, 하나도 안 걸린 셀렉터만 여기로 넘깁니다. 여기서도 못 찾은
셀렉터가 있으면 **크롤러가** 전 과목 수집으로 폴백합니다(이 모듈 자체는
폴백하지 않고 '매칭 없음' 만 알려 줍니다).

브라우저·네트워크가 필요 없는 순수 로직이라 단위 테스트가 쉽습니다.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

# 사람이 보고 고르는 목록·제안에 올리는 기준.
DEFAULT_THRESHOLD = 0.55
# 사람 없이 고르는 기준(크롤러). 못 미치면 전 과목 수집으로 넘어가므로, 틀리게 고르느니 안 고름.
AUTO_THRESHOLD = 0.85
# 1위와의 차이가 이보다 작으면 '모호'. 화면은 경고하고, 크롤러는 붙은 과목을 모두 받음.
DEFAULT_MARGIN = 0.05

_TYPO = 0.6             # 자모 하나만 다른 음절
_PIECE = re.compile(r"[^\W\d_가-힣]+|\d+|[가-힣]")


def _squash(text: str) -> str:
    """전각·대소문자·띄어쓰기·구두점을 없앤 글."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text or "").casefold() if ch.isalnum())


def _pieces(text: str) -> Counter[str]:
    return Counter(_PIECE.findall(unicodedata.normalize("NFKC", text or "").casefold()))


def _weight(piece: str) -> int:
    return 1 if "가" <= piece[0] <= "힣" else 2         # 영어 단어·숫자는 과목을 가르는 말이라 더 무겁게


def _typo(a: str, b: str) -> bool:
    """같은 자리의 초성·중성·종성 가운데 하나만 다른 음절인가."""
    if not all("가" <= x <= "힣" for x in (a, b)):
        return False
    x, y = ord(a) - 0xAC00, ord(b) - 0xAC00
    return (x // 588 != y // 588) + (x % 588 // 28 != y % 588 // 28) + (x % 28 != y % 28) == 1


def ratio(query: str, candidate: str) -> float:
    """두 문자열의 일치율 ∈ [0,1]. 순서/공백 무관."""
    sq, sc = _squash(query), _squash(candidate)
    if not sq or not sc:
        return 0.0
    if sq == sc:
        return 1.0
    q, c = _pieces(query), _pieces(candidate)
    size = lambda pieces: sum(_weight(p) * n for p, n in pieces.items())  # noqa: E731
    qn, cn = size(q), size(c)
    if not qn or not cn:
        return 0.0
    hit = float(size(q & c))
    left, right = list((q - c).elements()), list((c - q).elements())
    for a in list(left):
        b = next((b for b in right if _typo(a, b)), None)
        if b is not None:
            left.remove(a)
            right.remove(b)
            hit += _TYPO
    swapped = min(sum(map(_weight, left)), sum(map(_weight, right)))
    alias = 1.0 if sq in sc else hit / qn
    if alias < 0.75:                    # 흔한 글자 몇 개가 긴 이름에 흩어져 있는 것은 약칭이 아님
        alias = 0.0
    return max(2 * hit / (qn + cn + 2 * swapped), 0.9 * alias)


@dataclass
class Match:
    """셀렉터 하나의 매칭 결과."""
    selector: str
    course: Any | None          # 채택된 과목(없으면 None)
    score: float                # 최고 일치율
    runner_up: float = 0.0      # 2위 일치율(모호성 판단용)
    ambiguous: bool = False     # 1·2위가 margin 이내로 붙음


@dataclass
class SelectResult:
    selected: list[Any] = field(default_factory=list)   # 중복 제거된 채택 과목
    matches: list[Match] = field(default_factory=list)  # 셀렉터별 결과
    report: list[str] = field(default_factory=list)     # 사람이 읽는 로그 줄

    @property
    def any_selected(self) -> bool:
        return bool(self.selected)

    @property
    def all_failed(self) -> bool:
        """셀렉터는 있었는데 하나도 못 뽑았는가(= CI 에서 전체 수집 사고 방지)."""
        return bool(self.matches) and not self.selected


def select(
    courses: Sequence[Any],
    selectors: Iterable[str],
    *,
    id_of: Callable[[Any], str],
    name_of: Callable[[Any], str],
    threshold: float = AUTO_THRESHOLD,
    margin: float = DEFAULT_MARGIN,
) -> SelectResult:
    """셀렉터들을 실제 과목에 매칭한다.

    각 셀렉터는 (1) 과목코드와 정확 일치하면 그 과목(1.0), 아니면 (2) 이름
    일치율이 가장 높은 과목을 채택한다(1위와 margin 안에 붙은 과목도 함께).
    최고점이 threshold 미만이면 그 셀렉터는 버린다. 결과 과목은 course_id 로 중복 제거한다.
    """
    result = SelectResult()
    chosen_ids: set[str] = set()

    for raw in selectors:
        sel = (raw or "").strip()
        if not sel:
            continue

        # (1) 과목코드 정확 일치 — 가장 확실.
        nsel = _squash(sel)
        exact = next((c for c in courses if _squash(id_of(c)) == nsel and nsel), None)
        if exact is not None:
            m = Match(sel, exact, 1.0)
            result.matches.append(m)
            _append(result, chosen_ids, exact, id_of)
            result.report.append(f'"{sel}" → {name_of(exact)} (과목코드 정확 일치)')
            continue

        # (2) 이름 일치율 최댓값.
        scored = sorted(
            ((ratio(sel, name_of(c)), id_of(c), c) for c in courses),
            key=lambda t: (-t[0], t[1]),   # 점수 내림차순, 동점은 course_id 오름차순(결정적)
        )
        if not scored:
            result.matches.append(Match(sel, None, 0.0))
            result.report.append(f'"{sel}" → 과목 목록이 비어 매칭 불가')
            continue

        best_score, _bid, best = scored[0]
        runner = scored[1][0] if len(scored) > 1 else 0.0
        ambiguous = len(scored) > 1 and (best_score - runner) < margin and best_score > 0

        if best_score >= threshold:
            m = Match(sel, best, best_score, runner, ambiguous)
            result.matches.append(m)
            tied = [c for score, _i, c in scored if score >= threshold and best_score - score < margin]
            for c in tied:
                _append(result, chosen_ids, c, id_of)
            line = f'"{sel}" → {name_of(best)} (일치율 {best_score:.0%})'
            if len(tied) > 1:
                line += " ⚠ 비슷한 과목도 함께 받음: " + ", ".join(f"{name_of(c)} [{id_of(c)}]" for c in tied[1:])
            result.report.append(line)
        else:
            result.matches.append(Match(sel, None, best_score, runner, ambiguous))
            result.report.append(
                f'"{sel}" → 임계값({threshold:.0%}) 미달 (최고 {name_of(best)} '
                f"{best_score:.0%}) — 건너뜀"
            )

    return result


def _append(result: SelectResult, chosen_ids: set[str], course: Any,
            id_of: Callable[[Any], str]) -> None:
    cid = id_of(course)
    if cid not in chosen_ids:
        chosen_ids.add(cid)
        result.selected.append(course)


def split_selectors(raw: str) -> list[str]:
    """환경변수/인자 문자열을 셀렉터 목록으로. 콤마·줄바꿈·세미콜론 구분."""
    if not raw:
        return []
    out: list[str] = []
    for chunk in raw.replace(";", "\n").replace(",", "\n").splitlines():
        chunk = chunk.strip()
        if chunk:
            out.append(chunk)
    return out
