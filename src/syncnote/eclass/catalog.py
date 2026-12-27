"""eClass 과목 목록(과목코드 ↔ 이름)을 이 PC 에 남겨 두고 찾기.

과목코드는 eClass 에 로그인해야만 보입니다(크롤러가 강의실 선택 상자에서
읽음). 시간표 편집기는 네트워크 없이 돌아야 하므로, 수집할 때 본 목록을
`<data_dir>/state/eclass_courses.json` 에 남겨 두고 편집기가 그것을 읽습니다.

남기는 것: 과목코드, 과목명, 개설 유형, 학기, 본 시각, 교수명, 수업(요일·시각·강의실).
교수명과 수업은 이 PC 에서만 남깁니다. GitHub Actions 는 이 폴더를 저장소에 올리므로
거기서는 남기지 않습니다(schedule.allowed).

편집기가 쓰는 목록은 세 곳을 합칩니다(앞쪽이 우선).
  1. 위 파일(수집 때 본 목록, 코드 있음)
  2. config 의 [[eclass.course_repos]] (id 를 적었으면 코드 있음)
  3. 수집 폴더 eclass/<학기>/<과목명>/ (이름만)
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from ..paths import ECLASS_NON_COURSE_DIRS
from . import coursematch, schedule

FILE_NAME = "eclass_courses.json"


@dataclass(frozen=True)
class Entry:
    id: str          # 과목코드. 수집 폴더에서만 알게 된 과목은 ""
    name: str
    term: str = ""
    source: str = ""  # "eclass" | "config" | "folder"
    professor: str = ""
    meetings: tuple[schedule.Meeting, ...] = ()
    note: str = ""      # '집중강의(야외) · 매주 하는 수업이 아님'

    @property
    def info(self) -> str:
        """'김교수 · 화 14:10~16:00 공학관 301'. 모르면 빈 글."""
        return " · ".join(filter(None, (self.professor, schedule.text(self.meetings), self.note)))

    @property
    def label(self) -> str:
        bits = [self.name]
        if self.id:
            bits.append(f"[{self.id}]")
        if self.term:
            bits.append(f"· {self.term}")
        return " ".join(bits)


# ---------------------------------------------------------------------------
# 저장 (크롤러가 부름)
# ---------------------------------------------------------------------------
def save(state_dir: Path, term: str, courses: Iterable) -> Path:
    """이번 학기 목록을 저장. 다른 학기 목록은 남깁니다.

    courses 는 course_id·name 속성을 가진 것(crawler.Course)이면 됩니다.
    open_type · professor · meetings 가 있으면 같이 남깁니다. 이번에 수업 시간을 못 읽은
    과목(meetings 가 None)은 지난번에 읽은 것을 그대로 둡니다. 빈 목록은 '매주 하는 수업이 없음' 입니다.
    """
    path = Path(state_dir) / FILE_NAME
    data = _read_raw(path)
    rows = []
    seen: set[str] = set()
    keep = schedule.allowed()
    old = data["terms"].get(str(term))
    before = {str(x.get("id")): x for x in (old.get("courses", []) if isinstance(old, dict) else []) if isinstance(x, dict)}
    for c in courses:
        cid = str(getattr(c, "course_id", "") or "").strip()
        name = str(getattr(c, "name", "") or "").strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        row = {"id": cid, "name": name or cid}
        open_type = str(getattr(c, "open_type", "") or "").strip()
        if open_type and open_type != "normal":
            row["open_type"] = open_type
        if keep:
            was = before.get(cid, {})
            professor = str(getattr(c, "professor", "") or "").strip() or was.get("professor", "")
            got = getattr(c, "meetings", None)
            meetings, note = (was.get("meetings", []), was.get("note", "")) if got is None \
                else ([m.as_dict() for m in got], str(getattr(c, "note", "") or ""))
            if professor:
                row["professor"] = professor
            if meetings:
                row["meetings"] = meetings
            if note:
                row["note"] = note
        rows.append(row)
    data.setdefault("terms", {})[str(term)] = {
        "seen_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "courses": rows,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def _read_raw(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
        return {"version": 1, "terms": {}}
    if not isinstance(data, dict) or not isinstance(data.get("terms"), dict):
        return {"version": 1, "terms": {}}
    return data


# ---------------------------------------------------------------------------
# 읽기
# ---------------------------------------------------------------------------
def load(state_dir: Path) -> list[Entry]:
    """저장된 목록. 최근 학기가 먼저."""
    data = _read_raw(Path(state_dir) / FILE_NAME)
    # 본 시각이 최근인 학기 먼저. 같은 초에 저장했으면 학기 이름이 큰 쪽(2026-2 > 2026-1).
    terms = sorted(data["terms"].items(),
                   key=lambda kv: (str(kv[1].get("seen_at", "")) if isinstance(kv[1], dict)
                                   else "", str(kv[0])),
                   reverse=True)
    out: list[Entry] = []
    for term, block in terms:
        for row in block.get("courses", []) if isinstance(block, dict) else []:
            if isinstance(row, dict) and str(row.get("id", "")).strip():
                out.append(Entry(str(row["id"]).strip(), str(row.get("name", "")).strip(),
                                 str(term), "eclass", str(row.get("professor", "") or "").strip(),
                                 tuple(m for x in row.get("meetings") or [] if (m := schedule.from_dict(x))),
                                 str(row.get("note", "") or "")))
    return out


def from_config(raw_course_repos) -> list[Entry]:
    out = []
    for item in raw_course_repos or []:
        if isinstance(item, dict) and str(item.get("name", "")).strip():
            out.append(Entry(str(item.get("id", "") or "").strip(),
                             str(item["name"]).strip(), "", "config"))
    return out


def from_folders(eclass_dir: Path) -> list[Entry]:
    """수집 폴더의 과목명(코드 없음). 최근 학기 폴더가 먼저."""
    root = Path(eclass_dir)
    if not root.is_dir():
        return []
    out = []
    for term_dir in sorted((d for d in root.iterdir() if d.is_dir()), reverse=True):
        for d in sorted(term_dir.iterdir()):
            if d.is_dir() and d.name not in ECLASS_NON_COURSE_DIRS:
                out.append(Entry("", d.name, term_dir.name, "folder"))
    return out


def merge(*sources: Iterable[Entry]) -> list[Entry]:
    """앞쪽 출처 우선으로 합침. 같은 코드는 하나, 코드 없는 것은 같은 이름이
    이미 있으면 버립니다(코드 있는 쪽을 남기려고)."""
    out: list[Entry] = []
    ids: set[str] = set()
    names: set[str] = set()
    for src in sources:
        for e in src:
            key = e.name.strip()
            if e.id:
                if e.id in ids:
                    continue
                ids.add(e.id)
            elif key in names:
                continue
            names.add(key)
            out.append(e)
    return out


def gather(data_dir: Path | None, raw_course_repos=()) -> list[Entry]:
    if data_dir is None:
        return merge(from_config(raw_course_repos))
    d = Path(data_dir)
    return merge(load(d / "state"), from_config(raw_course_repos), from_folders(d / "eclass"))


# ---------------------------------------------------------------------------
# 이름 -> 과목
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Suggestion:
    entry: Entry | None
    score: float
    ambiguous: bool = False

    @property
    def confident(self) -> bool:
        return self.entry is not None and not self.ambiguous

    def as_dict(self) -> dict:
        return {"entry": asdict(self.entry) if self.entry else None,
                "score": self.score, "ambiguous": self.ambiguous}


def _newest(entries: Iterable[Entry]) -> list[Entry]:
    """최근 학기 먼저(2026-2 → 2026-1). 학기를 모르는 것은 뒤. 같은 학기 안에서는 받은 순서."""
    return sorted(entries, key=lambda e: [int(n) for n in re.findall(r"\d+", e.term)], reverse=True)


@dataclass(frozen=True)
class Option:
    """펼침 목록의 한 줄."""
    entry: Entry
    score: float | None = None      # 일치율. 적은 글과 견주지 않은 줄은 None

    @property
    def label(self) -> str:
        return self.entry.label + (f" · 일치 {self.score:.0%}" if self.score is not None else "")


def rank(text: str, entries: Iterable[Entry]) -> list[Option]:
    """적은 글(이름 또는 과목코드)과 가까운 차례. 일치율 → 글이 그대로 들어 있는 것 → 최근 학기."""
    want = "".join(text.split()).casefold()

    def one(e: Entry) -> tuple[float, bool]:
        if want and want == e.id.casefold():
            return 1.0, True
        return coursematch.ratio(text, e.name), want in "".join(e.name.split()).casefold()
    scored = [(*one(e), e) for e in _newest(entries)]
    scored.sort(key=lambda t: (-t[0], not t[1]))            # 안정 정렬이라 같은 점수는 최근 학기가 앞
    return [Option(e, score) for score, _in, e in scored]


def options(text: str, entries: Iterable[Entry], *, rest: bool = False) -> list[Option]:
    """펼침 목록에 보일 과목. 글이 없으면 전부. rest 면 안 비슷한 것도 뒤에 붙임(목록 열기 버튼)."""
    entries = list(entries)
    if not text.strip():
        return [Option(e) for e in _newest(entries)]
    code = "".join(text.split()).casefold()
    near, far = [], []
    for o in rank(text, entries):
        if o.score >= coursematch.DEFAULT_THRESHOLD:
            near.append(o)
        elif len(code) > 1 and code in o.entry.id.casefold():
            near.append(Option(o.entry))
        else:
            far.append(Option(o.entry))
    return near + (far if rest else [])


def suggest(name: str, entries: list[Entry], course_id: str = "") -> Suggestion:
    """시간표 수업 이름(또는 과목코드)에 가장 가까운 eClass 과목.

    띄어쓰기·음절 순서 무관 퍼지 매칭(coursematch)을 그대로 씁니다.
    임계값 미만이면 entry=None. 1·2위가 붙으면 ambiguous. 같은 과목이 여러 학기에 있으면
    최근 학기를 고르고, 지난 학기 것은 경쟁자로 치지 않습니다(같은 학기의 분반은 침).
    """
    if not entries:
        return Suggestion(None, 0.0)
    if course_id.strip():
        hit = next((e for e in entries if e.id == course_id.strip()), None)
        if hit is not None:
            return Suggestion(hit, 1.0)
    if not name.strip():
        return Suggestion(None, 0.0)
    best, *others = rank(name, entries)
    if best.score < coursematch.DEFAULT_THRESHOLD:
        return Suggestion(None, best.score)
    b = best.entry
    rivals = [o.score for o in others if not (o.entry.name.strip() == b.name.strip() and o.entry.term != b.term)]
    return Suggestion(b, best.score, bool(rivals) and best.score - rivals[0] < coursematch.DEFAULT_MARGIN)


def filled(entry: Entry, course_id: str, entries: Iterable[Entry]) -> str:
    """과목을 고른 뒤 과목코드 칸에 들어갈 글. 코드를 모르는 과목이면 적어 둔 코드를 남기되, 다른 과목 코드면 지움."""
    cid = course_id.strip()
    return entry.id or ("" if any(e.id == cid for e in entries) else cid)


def fill(entry: Entry, now: dict, entries: list[Entry]) -> dict:
    """과목을 고른 뒤 수업 창의 칸들. now·결과 = name course_id professor room days start end.

    직접 적은 값은 그대로 둡니다. 바꾸는 것은 빈 칸과, 다른 과목을 골랐을 때 채워졌던 값뿐입니다.
    시간이 두 가지 이상이면 지금 적힌 시간에 맞는 것, 없으면 첫 번째를 씁니다.
    """
    out = {**now, "name": entry.name, "course_id": filled(entry, now["course_id"], entries)}
    mine = schedule.groups(entry.meetings)
    known = {g for e in entries for g in schedule.groups(e.meetings)}
    slot = (tuple(now["days"]), now["start"], now["end"])
    if not now["professor"] or now["professor"] in {e.professor for e in entries}:
        out["professor"] = entry.professor
    at = next((g for g in mine if g[:3] == slot), None)
    if at is None and (not now["days"] or slot in {g[:3] for g in known}):
        at = mine[0] if mine else ((), now["start"], now["end"], "")
        out["days"], out["start"], out["end"] = list(at[0]), at[1], at[2]
    if at is not None and (not now["room"] or now["room"] in {g[3] for g in known}):
        out["room"] = at[3]
    return out


@dataclass(frozen=True)
class Verdict:
    """수업 창의 'eClass' 줄. GUI 와 웹이 이 값을 그대로 보여 줌."""
    state: str                      # none | empty | unknown | linked | renamed | mismatch | suggest
    tone: str                       # qt_theme · ui.css 의 톤 이름("" = 보통 글자)
    text: str
    apply: Entry | None = None      # [적용] 이 채울 과목
    code: str = ""                  # 그때 과목코드 칸에 들어갈 글

    def as_dict(self) -> dict:
        a = self.apply
        return {"state": self.state, "tone": self.tone, "text": self.text,
                "apply": {"name": a.name, "course_id": self.code} if a else None}


def judge(name: str, course_id: str, entries: list[Entry]) -> Verdict:
    """적은 수업명과 과목코드가 eClass 과목과 맞는지. 문구까지 여기서 정합니다."""
    name, cid = name.strip(), course_id.strip()
    if not entries:
        return Verdict("none", "dim", "과목 목록이 아직 없습니다. eClass 수집을 한 번 돌리면 과목을 고를 수 있습니다.")
    if not name and not cid:
        return Verdict("empty", "dim", "수업명을 적거나 목록을 펼쳐 eClass 과목을 고르세요.")
    note = ""
    own = next((e for e in entries if cid and e.id == cid), None)
    if own is not None:
        if own.name.strip() == name:
            return Verdict("linked", "ok", f"✔ 연결됨: {own.label}" + (f" · {own.info}" if own.info else "")
                           + (" · 시간이 여러 가지라 수업을 따로 추가하세요" if len(schedule.groups(own.meetings)) > 1 else ""))
        same = coursematch.ratio(name, own.name) if name else 0.0
        other = suggest(name, entries)                     # 이름은 다른 과목과 확실히 더 맞는가
        if not name or same >= coursematch.DEFAULT_THRESHOLD and not (
                other.entry is not None and other.entry.name != own.name and other.score - same >= coursematch.DEFAULT_MARGIN):
            return Verdict("renamed", "", f"이 코드의 과목: {own.label}" + (f" · 일치 {same:.0%}" if name else ""), own, own.id)
        note = f"⚠ 이 코드는 다른 과목 것입니다({own.name}). "
    elif cid:
        note = "목록에 없는 코드입니다. "
    s = suggest(name, entries)
    state, tone = ("mismatch", "warn") if own is not None else ("suggest", "")
    if s.entry is None:
        return Verdict(state if own is not None else "unknown", tone or "dim", note + "비슷한 eClass 과목이 없습니다.")
    code = filled(s.entry, cid, entries)
    same = s.entry.name == name and code == cid                 # 눌러도 바뀔 것이 없음
    return Verdict(state, tone, f"{note}{s.entry.label} · 일치 {s.score:.0%}" + (" · ⚠ 비슷한 과목이 여럿" if s.ambiguous else "")
                   + ("" if s.entry.id else " · 코드 모름"), None if same else s.entry, code)


def from_config_file(path: Path) -> list[Entry]:
    """config.toml 하나로 목록 모으기: data_dir 아래 수집 기록 + course_repos + 수집 폴더.
    설정 전체 검증은 하지 않습니다(다른 설정이 틀려도 시간표는 고칠 수 있게)."""
    from .. import config as config_module

    try:
        raw = config_module.tomllib.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):                       # 없음 · 깨진 TOML · 깨진 글자
        raw = {}
    try:
        data_dir = config_module.Config(data=raw).data_dir
    except Exception:  # noqa: BLE001 — 경로를 못 구해도 config 쪽 목록은 씀
        data_dir = None
    ec = raw.get("eclass")
    repos = ec.get("course_repos", []) if isinstance(ec, dict) else []
    try:
        return gather(data_dir, repos)
    except OSError:
        return gather(None, repos)
