"""강의실 PC 가 '조용해졌는지' 를 PC 밖(GitHub Actions)에서 봅니다.

왜 PC 밖인가:
  PC 가 바깥에 남기는 모든 것 — 녹화 업로드, incident 이슈 — 이 GitHub 토큰 하나를
  거칩니다(incidents.make_transport 도 같은 토큰). 토큰이 죽으면 업로드가 실패하고,
  그 실패를 알리는 이슈도 실패합니다. PC 안에서는 어떤 점검을 더해도 이 경우를 알릴
  길이 없습니다. 실제로 한 강의실 PC 가 업로드 100% 실패(401) 상태로 조용히 돌았습니다.
  이 모듈은 저장소 쪽에서 GitHub 자체 토큰으로 돌므로 PC 토큰과 무관합니다.

무엇을 보나 — PC 가 남긴 흔적의 가장 최근 시각:
  1. 릴리스 에셋 중 이름이 release.machine_prefix(PC) 로 시작하는 것(녹화·홈 백업 등)
  2. incident 라벨 이슈 중 pc:<PC> 라벨이 붙은 것의 생성 시각
  3. 그 이슈에 PC 가 단 댓글(이슈 작성자와 같은 계정)
  PC 목록은 저장소의 pc:* 라벨 + WATCHDOG_MACHINES(쉼표).

무엇을 하나 — 알리기만 합니다:
  마지막 흔적 뒤로 지나간 평일(KST 월~금)이 기준 이상이면 PC 마다 이슈 하나를 열고,
  날이 늘면 댓글을 답니다. 흔적이 다시 생기면 댓글을 남기고 닫습니다. PC·업로드·
  다른 작업은 어떤 경우에도 건드리지 않습니다.

한계:
  - 휴일·방학·휴강은 모릅니다(시간표는 각 PC 의 config 에만 있습니다). 그런 날은 오탐이
    될 수 있습니다. 이슈를 닫으면 되고, 다음 흔적이 생기면 저절로 닫힙니다.
  - 한 번도 incident 를 올린 적 없고 WATCHDOG_MACHINES 에도 없는 PC 는 모릅니다.

실행: python -m syncnote.watchdog  (환경변수 GITHUB_TOKEN. 볼 저장소는 config 의 [github] —
      repo_target.py. 워크플로가 도는 저장소와 다르면 그 저장소에 권한 있는 토큰이 필요)
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import netssl
from .release import machine_prefix

KST = timezone(timedelta(hours=9))
WATCH_LABEL = "watchdog"
INCIDENT_LABEL = "incident"
CODE = "WATCHDOG.SILENT"
MARKER = re.compile(r"<!-- watchdog:weekdays=(-?\d+) seen=(\S*) -->")
BOT_LOGINS = {"github-actions[bot]"}


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# ---------------------------------------------------------------------------
#  판단 — 네트워크 없이 시험할 수 있게 순수 함수로
# ---------------------------------------------------------------------------

@dataclass
class Seen:
    at: datetime | None = None
    what: str = ""

    def offer(self, at: datetime | None, what: str) -> None:
        if at is not None and (self.at is None or at > self.at):
            self.at, self.what = at, what


def machines_from_labels(labels: list[str], extra: str = "") -> list[str]:
    names = {name[3:] for name in labels if name.startswith("pc:") and name[3:].strip()}
    names |= {m.strip() for m in extra.split(",") if m.strip()}
    return sorted(names)


def last_seen_from_assets(machines: list[str], releases: list[dict]) -> dict[str, Seen]:
    seen = {m: Seen() for m in machines}
    prefixes = {m: machine_prefix(m) for m in machines}
    for rel in releases:
        for asset in rel.get("assets", []):
            name = asset.get("name", "")
            for m, pre in prefixes.items():
                if name.startswith(pre):
                    seen[m].offer(parse_ts(asset.get("created_at")),
                                  f"업로드 {rel.get('tag_name', '')}/{name}")
    return seen


def pc_labels_of(issue: dict) -> list[str]:
    return [lb["name"][3:] for lb in issue.get("labels", []) if lb.get("name", "").startswith("pc:")]


def is_pc_issue(issue: dict) -> bool:
    """PC 가 연 incident 이슈인가(워치독 자신이 연 것·사람이 연 것 제외)."""
    names = {lb.get("name") for lb in issue.get("labels", [])}
    return (INCIDENT_LABEL in names and WATCH_LABEL not in names
            and issue.get("user", {}).get("login") not in BOT_LOGINS
            and "pull_request" not in issue)


def silent_weekdays(last: datetime | None, now: datetime) -> int | None:
    """마지막 흔적 다음 날부터 어제까지의 평일 수(KST). 흔적이 없으면 None."""
    if last is None:
        return None
    start = last.astimezone(KST).date() + timedelta(days=1)
    end = now.astimezone(KST).date()  # 오늘은 아직 끝나지 않았으므로 빼고 셉니다
    n, d = 0, start
    while d < end:
        if d.weekday() < 5:
            n += 1
        d += timedelta(days=1)
    return n


@dataclass
class Action:
    kind: str                 # create | comment | close | none
    machine: str
    weekdays: int | None = None
    issue: int | None = None
    body: str = ""
    extra: dict = field(default_factory=dict)


def _fmt(at: datetime | None) -> str:
    return at.astimezone(KST).strftime("%Y-%m-%d %H:%M KST") if at else "기록 없음"


def issue_body(machine: str, seen: Seen, weekdays: int | None, threshold: int) -> str:
    days = "알 수 없음(흔적이 하나도 없음)" if weekdays is None else f"{weekdays}일"
    return "\n".join([
        f"🔕 **{machine}** 에서 평일 {days} 동안 아무 흔적이 없습니다 (기준 {threshold}일).",
        "",
        "| 항목 | 값 |", "|---|---|",
        f"| PC | {machine} |",
        f"| 마지막 흔적 | {_fmt(seen.at)} |",
        f"| 무엇 | {seen.what or '-'} |",
        f"| 흔적 없는 평일 | {days} |",
        "",
        "**흔적** = 이 PC 이름으로 올라온 릴리스 에셋, 또는 이 PC 의 incident 이슈·댓글.",
        "",
        "**가능한 원인** (위에서부터 확인)",
        "- [ ] 휴강·휴일·방학 — 수업이 없었다면 정상입니다. 이 이슈를 닫으면 됩니다.",
        "- [ ] PC 가 꺼져 있음 / 네트워크 끊김",
        "- [ ] **GitHub 토큰 만료·폐기** — 이 경우 업로드도 incident 이슈도 함께 멈춥니다. "
        "PC 에서 `scripts\\doctor.bat` 로 확인하고 `python -m syncnote secrets set github` 로 갱신.",
        "- [ ] 작업 스케줄러 작업이 멈춤",
        "",
        "_PC 밖에서 도는 워치독이 올린 이슈입니다(src/syncnote/watchdog.py, "
        ".github/workflows/pc-watchdog.yml). 알리기만 하고 아무것도 막지 않습니다. "
        "흔적이 다시 생기면 저절로 닫힙니다._",
        marker(weekdays, seen),
    ])


def seen_key(seen: Seen) -> str:
    return seen.at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if seen.at else "none"


def marker(weekdays: int | None, seen: Seen) -> str:
    return f"<!-- watchdog:weekdays={weekdays if weekdays is not None else -1} seen={seen_key(seen)} -->"


def read_marker(body: str | None) -> tuple[int, str] | None:
    m = MARKER.search(body or "")
    return (int(m.group(1)), m.group(2)) if m else None


def decide(machine: str, seen: Seen, now: datetime, threshold: int,
           open_issue: dict | None, closed_issues: list[dict] | None = None) -> Action:
    days = silent_weekdays(seen.at, now)
    silent = days is None or days >= threshold
    if silent and open_issue is None:
        # 사람이 '이번 침묵' 을 보고 닫았으면(휴강 등) 다시 열지 않습니다. 같은 침묵인지는
        # 마지막 흔적 시각으로 가립니다 — 흔적이 새로 생긴 뒤 다시 조용해지면 새로 엽니다.
        for old in closed_issues or []:
            mk = read_marker(old.get("body"))
            if mk and mk[1] == seen_key(seen):
                return Action("none", machine, days, old["number"], extra={"acknowledged": True})
        return Action("create", machine, days, body=issue_body(machine, seen, days, threshold))
    if silent and open_issue is not None:
        mk = read_marker(open_issue.get("body"))
        before = mk[0] if mk else -2
        now_days = days if days is not None else -1
        if now_days > before:
            return Action("comment", machine, days, open_issue["number"],
                          body=f"평일 {days}일째 흔적 없음. 마지막 흔적: {_fmt(seen.at)} ({seen.what or '-'})",
                          extra={"new_body": issue_body(machine, seen, days, threshold)})
        return Action("none", machine, days, open_issue["number"])
    if not silent and open_issue is not None:
        return Action("close", machine, days, open_issue["number"],
                      body=f"✅ 다시 흔적이 있습니다: {_fmt(seen.at)} — {seen.what}. 닫습니다.")
    return Action("none", machine, days)


# ---------------------------------------------------------------------------
#  GitHub REST — 표준 라이브러리만
# ---------------------------------------------------------------------------

class GitHub:
    def __init__(self, repo: str, token: str, api: str = "https://api.github.com") -> None:
        self.repo, self.token, self.api = repo, token, api.rstrip("/")

    def _req(self, method: str, path: str, payload: dict | None = None):
        url = path if path.startswith("http") else f"{self.api}/repos/{self.repo}/{path.lstrip('/')}"
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "syncnote-watchdog",
        })
        with netssl.urlopen(req, timeout=30) as resp:
            body = resp.read()
        return json.loads(body) if body else None

    def pages(self, path: str, *, limit: int = 10) -> list:
        out: list = []
        sep = "&" if "?" in path else "?"
        for page in range(1, limit + 1):
            chunk = self._req("GET", f"{path}{sep}per_page=100&page={page}") or []
            out.extend(chunk)
            if len(chunk) < 100:
                break
        return out

    def get(self, path):
        return self._req("GET", path)

    def post(self, path, payload):
        return self._req("POST", path, payload)

    def patch(self, path, payload):
        return self._req("PATCH", path, payload)


def collect(gh: GitHub, machines: list[str]) -> dict[str, Seen]:
    seen = last_seen_from_assets(machines, gh.pages("releases"))
    issues = [i for i in gh.pages(f"issues?state=all&labels={INCIDENT_LABEL}&sort=updated&direction=desc")
              if is_pc_issue(i)]
    for issue in issues:
        for m in pc_labels_of(issue):
            if m in seen:
                seen[m].offer(parse_ts(issue.get("created_at")), f"incident #{issue['number']}")
    # 댓글은 이슈가 마지막 흔적보다 나중에 갱신됐을 때만 봅니다(호출 수 절약).
    for issue in issues:
        updated = parse_ts(issue.get("updated_at"))
        targets = [m for m in pc_labels_of(issue) if m in seen]
        if not targets or not issue.get("comments"):
            continue
        if all(seen[m].at is not None and updated <= seen[m].at for m in targets):
            continue
        author = issue.get("user", {}).get("login")
        for c in gh.pages(f"issues/{issue['number']}/comments", limit=3):
            if c.get("user", {}).get("login") == author:
                for m in targets:
                    seen[m].offer(parse_ts(c.get("created_at")), f"incident #{issue['number']} 댓글")
    return seen


def watch_issues(gh: GitHub) -> tuple[dict[str, dict], dict[str, list[dict]]]:
    """워치독 이슈를 PC 별로 — 열린 것 하나, 닫힌 것들(최근 갱신 순)."""
    opened: dict[str, dict] = {}
    closed: dict[str, list[dict]] = {}
    for issue in gh.pages(f"issues?state=all&labels={WATCH_LABEL}&sort=updated&direction=desc", limit=3):
        if "pull_request" in issue:
            continue
        for m in pc_labels_of(issue):
            if issue.get("state") == "open":
                opened.setdefault(m, issue)
            else:
                closed.setdefault(m, []).append(issue)
    return opened, closed


def apply(gh: GitHub, action: Action, *, dry_run: bool) -> str:
    line = f"{action.machine}: {action.kind} (평일 {action.weekdays}일" + \
           (f", #{action.issue})" if action.issue else ")")
    if dry_run or action.kind == "none":
        return line
    if action.kind == "create":
        res = gh.post("issues", {"title": f"[{action.machine}] {CODE} — PC 소식 끊김",
                                 "body": action.body,
                                 "labels": [WATCH_LABEL, f"pc:{action.machine}"]})
        line += f" -> #{res['number']}"
    elif action.kind == "comment":
        gh.post(f"issues/{action.issue}/comments", {"body": action.body})
        gh.patch(f"issues/{action.issue}", {"body": action.extra["new_body"]})
    elif action.kind == "close":
        gh.post(f"issues/{action.issue}/comments", {"body": action.body})
        gh.patch(f"issues/{action.issue}", {"state": "closed", "state_reason": "completed"})
    return line


def main() -> int:
    from . import repo_target

    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        print("GITHUB_TOKEN 이 필요합니다.", file=sys.stderr)
        return 2
    try:
        repo = repo_target.slug()                 # config 의 [github] — 사용자 결정
    except (OSError, ValueError) as exc:
        print(f"볼 저장소를 정하지 못했습니다: {exc}", file=sys.stderr)
        return 2
    threshold = max(1, int(os.environ.get("WATCHDOG_SILENT_WEEKDAYS") or 2))
    dry_run = (os.environ.get("WATCHDOG_DRY_RUN") or "").lower() in {"1", "true", "yes"}
    gh = GitHub(repo, token)
    labels = [lb["name"] for lb in gh.pages("labels")]
    machines = machines_from_labels(labels, os.environ.get("WATCHDOG_MACHINES", ""))
    if not machines:
        print("지켜볼 PC 가 없습니다(pc:* 라벨도 WATCHDOG_MACHINES 도 없음).")
        return 0
    now = datetime.now(timezone.utc)
    seen = collect(gh, machines)
    opened, closed = watch_issues(gh)
    print(f"기준: 평일 {threshold}일, PC {len(machines)}대{' (dry-run)' if dry_run else ''}")
    failed = 0
    for m in machines:
        print(f"  {m}: 마지막 흔적 {_fmt(seen[m].at)} — {seen[m].what or '-'}")
        try:
            act = decide(m, seen[m], now, threshold, opened.get(m), closed.get(m))
            note = " — 사람이 이번 침묵을 확인하고 닫음" if act.extra.get("acknowledged") else ""
            print("   ", apply(gh, act, dry_run=dry_run) + note)
        except urllib.error.HTTPError as exc:
            failed += 1
            print(f"    이슈 처리 실패: {exc}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
