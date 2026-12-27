"""관리 서버 접속 링크를 config.toml 의 저장소([admin_server] repo, 비우면 github.owner/repo) 설명란에 올리고, 바뀌면 갱신(사용자 결정).

설명란의 다른 글은 그대로 두고 `관리 서버: <URL>` 구간만 바꾸거나 덧붙입니다. 바뀐 때만 PATCH 합니다.
100.x(태일넷) 주소는 Tailscale 망 밖에서는 열리지 않습니다 — 그래도 공개 저장소면 기기·tailnet 이름은 보입니다.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from ..logging_setup import get as get_logger

log = get_logger("admin_server.link")

LABEL = "관리 서버:"
_SEG = re.compile(r"\s*(?:·\s*)?관리 서버:\s*\S+")
CHECK_SEC = 5 * 60      # 설명란에 링크가 있는지 보는 주기(사용자 결정)
MAX_DESC = 350          # GitHub 설명란 한도(넉넉히 아래로)


def server_url(ipv4: str, port: int, *, https: bool = False, dns_name: str = "") -> str:
    if https and dns_name:
        return f"https://{dns_name}:{port}"
    return f"http://{ipv4}:{port}"


def merge_description(current: str | None, url: str) -> str:
    """설명란에 링크 구간을 넣거나 바꿈(다른 글 보존)."""
    base = _SEG.sub("", current or "").strip()
    seg = f"{LABEL} {url}"
    merged = f"{base} · {seg}" if base else seg
    if len(merged) > MAX_DESC:                         # 너무 길면 앞 글을 줄임(링크는 남김)
        keep = MAX_DESC - len(seg) - 4
        merged = f"{base[:max(0, keep)].rstrip()}… · {seg}"
    return merged


NO_REPO = "저장소가 정해지지 않았습니다. config.toml 의 [admin_server] repo 나 [github] owner·repo 를 적으세요."
NO_LOGIN = ("GitHub 로그인이 없습니다. scripts\\set_password.bat 에서 github 토큰을 저장하거나 gh auth login 을 하세요.")
SAME = "이미 최신"


def _routes(owner: str, repo: str):
    """써 볼 길: 저장해 둔 토큰 → gh 로그인. 토큰은 릴리스만 되고 저장소 설정은 못 바꾸는 경우가 있어 둘 다."""
    from .. import incidents

    first = incidents.make_transport(owner, repo)
    if first is not None:
        yield first
    if isinstance(first, incidents.RestTransport) and incidents.gh_ready():       # 앞의 길이 안 됐을 때만 물어봄
        yield incidents.GhTransport(owner, repo)


def _other_server(current: str, url: str) -> str:
    """설명란에 다른 PC 의 관리 서버가 올라가 있고 지금 열려 있으면 그 주소. 두 PC 가 5분마다 서로 덮어쓰지 않게.
    태일넷 주소(100.x)만 두드려 봄. 닫혀 있으면(IP 가 바뀐 옛 링크 포함) 빈 글."""
    from .server import port_busy

    m = re.search(r"관리 서버:\s*https?://(100(?:\.\d{1,3}){3}):(\d{1,5})(?!\d)", current)
    if not m or f"//{m[1]}:" in url or int(m[2]) > 65535:
        return ""
    return m[0].split(":", 1)[1].strip() if port_busy(m[1], int(m[2])) else ""


def _why(exc: Exception) -> str:
    text = str(exc)
    if "401" in text:
        return "토큰이 만료됐거나 틀렸습니다. 새 토큰을 scripts\\set_password.bat 으로 저장하세요."
    if "403" in text or "404" in text:
        return ("저장소 설정을 바꿀 권한이 없습니다. fine-grained 토큰이면 Administration 을 읽기·쓰기로, "
                "classic 이면 repo 를 켜세요(docs/GITHUB_TOKENS.md).")
    return re.sub(r"\s+", " ", text)[:200] or type(exc).__name__


def _put(t, path: str, url: str, dry_run: bool) -> tuple[bool, str]:
    info = t.get_json(path)
    if not isinstance(info, dict):
        raise RuntimeError("404 저장소를 볼 수 없음")
    current = info.get("description") or ""
    new = merge_description(current, url)
    if new == current:
        return False, SAME
    if other := _other_server(current, url):
        return False, f"다른 PC 의 관리 서버가 올라가 있습니다({other}). PC 마다 [admin_server] repo 를 다르게 적거나 한쪽 publish_link 를 끄세요."
    if dry_run:
        return True, f"(미리보기) {current!r} → {new!r}"
    t.patch(path, {"description": new})
    # 보냈다고 믿지 않고 다시 읽어 봄: gh 는 권한이 없을 때(404) 오류 대신 빈 답을 줌
    if url not in str((t.get_json(path) or {}).get("description") or ""):
        raise RuntimeError("404 보냈지만 설명란이 바뀌지 않음")
    return True, new


def publish(url: str, owner: str, repo: str, *, transport=None, dry_run: bool = False) -> tuple[bool, str]:
    """(바꿨는지, 설명). 실패해도 예외 없이 (False, 이유). 이미 올라가 있으면 (False, SAME)."""
    if not owner or not repo:
        return False, NO_REPO
    routes = [transport] if transport is not None else _routes(owner, repo)
    why = NO_LOGIN
    for t in routes:
        try:
            return _put(t, f"/repos/{owner}/{repo}", url, dry_run)
        except Exception as exc:  # noqa: BLE001 — 게시 실패로 서버를 멈추지 않음
            log.debug("설명란 게시 실패(%s): %s", getattr(t, "name", "?"), exc)
            why = _why(exc)
    return False, why


class Status:
    """마지막 게시 결과. 서버가 적고 doctor 가 읽음(왜 안 올라왔는지 로그를 뒤지지 않게)."""

    def __init__(self, state_dir: Path) -> None:
        self.path = Path(state_dir) / "admin_server" / "link.json"

    def read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def write(self, *, ok: bool, msg: str, url: str, repo: str) -> None:
        """결과가 바뀐 때만 로그(실패하면 5분마다 다시 하므로)."""
        was = self.read()
        if (was.get("ok"), was.get("msg"), was.get("url")) != (ok, msg, url):
            if ok:
                log.info("관리 서버 링크를 저장소 설명란에 올렸습니다: %s", repo)
            else:
                log.warning("관리 서버 링크를 저장소 설명란에 올리지 못했습니다(5분마다 다시): %s", msg)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name("link.json.tmp")
            tmp.write_text(json.dumps({"ok": ok, "msg": msg, "url": url, "repo": repo, "at": time.time()}, ensure_ascii=False),
                           encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.debug("링크 상태를 적지 못함: %s", exc)


def report(cfg, state_dir: Path) -> list[tuple[str, str, str]]:
    """doctor 에 보일 줄: (표시, 이름, 설명). 네트워크를 쓰지 않음(마지막 결과와 이 PC 의 포트만)."""
    from .server import port_busy

    last = Status(state_dir).read()
    url = str(last.get("url") or "")
    host = re.fullmatch(r"https?://([^:/]+):(\d+)", url)
    if not last:
        return [("-", "서버", "아직 뜬 적이 없습니다 — scripts\\admin_server.bat 을 실행하거나 PC 에 다시 로그온하세요")]
    up = bool(host) and port_busy(host[1], int(host[2]))
    out = [("O", "서버", f"{url} 열려 있음") if up else
           ("-", "서버", "열려 있지 않음 — " + (str(last.get("msg")) if not url else "scripts\\admin_server.bat 을 실행하세요"))]
    if bool(cfg.get("admin_server.publish_link", True)) and url:
        when = time.strftime("%m-%d %H:%M", time.localtime(float(last.get("at") or 0)))
        out.append(("O", "설명란 링크", f"{last.get('repo')} ({when})") if last.get("ok") else
                   ("X", "설명란 링크", f"{last.get('msg')} ({when})"))
    return out
