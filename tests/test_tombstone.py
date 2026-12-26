"""끝난 접속의 묘비: 관리 서버와 중계가 같은 규칙(Gatekeeper), 따로 둔 상태."""

from __future__ import annotations

import json
import secrets
import threading

import pytest

from syncnote.admin_server import checks, core
from syncnote.admin_server import gate as G
from syncnote.admin_server.audit import Audit
from syncnote.stream import gate as SG

PHONE, OTHER = "100.64.0.2", "100.64.0.3"


class Admin:
    def __init__(self, tmp_path):
        self.t, self.cookie, self.hook = 1_800_000_000.0, "", lambda: None
        now = lambda: self.t  # noqa: E731
        self.gk = G.Gatekeeper(now=now)
        self.log = tmp_path / "audit.jsonl"
        self.core = core.Core(label="s", gatekeeper=self.gk, audit=Audit(self.log, now=now),
                              device_check=lambda ip, f: checks.DeviceResult(True, ip, name="phone"),
                              student_check=lambda i, p: p == "pw", pc_check=lambda u, p: (self.hook() or True, u))

    def req(self, method, path, body=None, *, ip=PHONE, cookie=None):
        r = self.core.handle({"method": method, "target": path, "ip": ip, "cookie": self.cookie if cookie is None else cookie,
                              "body": "" if body is None else json.dumps(body)})
        if r.cookie and cookie is None:
            self.cookie = r.cookie
        r_json = json.loads(r.body) if r.type.startswith("application/json") else {}
        return r, r_json

    def enter(self):
        self.req("GET", "/api/gate")
        self.req("POST", "/api/gate/student", {"id": "2023", "password": "pw"})
        assert self.req("POST", "/api/gate/pc", {"user": "me", "password": ""})[1]["step"] == "done"
        return self.cookie

    def odd(self):
        return [json.loads(x)["detail"] for x in self.log.read_text(encoding="utf-8").splitlines() if "끝난 쿠키" in x]


@pytest.fixture
def adm(tmp_path):
    return Admin(tmp_path)


def test_logout_replaces_the_cookie_and_the_old_one_is_dead(adm):
    old = adm.enter()
    r, d = adm.req("POST", "/api/gate/logout", {})
    assert d["step"] == "student" and "ended" not in d and r.cookie and r.cookie != old        # 브라우저의 예전 쿠키를 덮음
    assert "나가기" in adm.log.read_text(encoding="utf-8")
    r, d = adm.req("GET", "/api/overview", cookie=old)
    assert r.status == 401 and d["ended"] == "logout" and adm.odd() == []                     # 늦게 닿은 요청일 수 있음
    adm.t += G.LATE_SEC + 1
    for _ in range(3):
        assert adm.req("GET", "/api/overview", cookie=old)[0].status == 401
    assert adm.req("GET", "/alfred", cookie=old)[0].location == "/?expired=logout"
    assert adm.odd() == [G.SUSPECT["logout"]]
    assert old not in repr(adm.gk) and old not in adm.log.read_text(encoding="utf-8")
    assert adm.req("GET", "/api/gate")[1]["step"] == "student" and adm.enter()


def test_a_cookie_from_another_address_is_recorded_at_once(adm):
    c = adm.enter()
    for _ in range(2):
        assert adm.req("GET", "/api/gate", cookie=c, ip=OTHER)[1]["step"] == "student"
    assert adm.odd() == [G.SUSPECT["moved"]]
    assert adm.req("GET", "/api/overview")[1]["ended"] == "moved" and len(adm.odd()) == 1


@pytest.mark.parametrize(("why", "end"), [
    ("dropped", lambda a, c: a.gk.drop([c[:8]])), ("dropped", lambda a, c: a.gk.drop_device(PHONE, "")),
    ("dropped", lambda a, c: a.gk.revoke_all()), ("dropped", lambda a, c: a.gk.revoke_others(None)),
    ("expired", lambda a, c: setattr(a, "t", a.t + 31 * 60))])
def test_every_other_way_out_says_why_but_is_not_suspicious(adm, why, end):
    c = adm.enter()
    end(adm, c)
    adm.t += 60
    assert adm.req("GET", "/api/overview", cookie=c)[1]["ended"] == why and adm.odd() == []


def test_logging_out_in_the_middle_neither_revives_the_login_nor_runs_an_approval(adm):
    adm.req("GET", "/api/gate")
    adm.req("POST", "/api/gate/student", {"id": "2023", "password": "pw"})
    adm.hook = lambda: adm.gk.end(adm.cookie, "logout") and None
    assert adm.req("POST", "/api/gate/pc", {"user": "me", "password": ""})[1]["step"] != "done"
    assert adm.gk.listing() == [] and not adm.log.exists()          # 들어왔다는 기록도 없음
    adm.hook = lambda: None
    c = adm.enter()
    s = adm.gk._sessions[c]
    adm.gk.approve(s, "digest")
    adm.gk.end(c, "logout")
    assert not adm.gk.consume(s, "digest")


def test_only_well_formed_cookies_are_looked_up_and_guesses_say_nothing(adm):
    for c in ("", None, "x", "a" * 44, "é" * 43, secrets.token_urlsafe(32)):
        assert adm.gk.came_back(c) == ("", "")
    r, d = adm.req("GET", "/api/overview", cookie=secrets.token_urlsafe(32))
    assert r.status == 401 and d["ended"] == "" and not adm.log.exists()


def test_a_login_that_never_got_in_is_not_suspicious(adm):
    adm.req("GET", "/api/gate")
    c = adm.cookie
    adm.req("GET", "/api/gate", cookie=c, ip=OTHER)
    assert not adm.log.exists()


def test_the_memory_is_bounded(adm, monkeypatch):
    monkeypatch.setattr(G, "MAX_GRAVES", 5)
    ids = [adm.gk.session(None, PHONE).sid for _ in range(9)]
    threads = [threading.Thread(target=adm.gk.end, args=(i, "logout")) for i in ids]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(adm.gk._graves) == 5


def test_the_two_servers_share_the_rule_but_not_the_graves(adm):
    relay = SG.Gate(alarm=SG.StreamAlarm(secret=lambda: ""))
    assert type(relay.keeper).came_back is G.Gatekeeper.came_back and type(relay.keeper)._bury is G.Gatekeeper._bury
    c = adm.enter()
    adm.gk.end(c, "logout")
    assert relay.keeper.came_back(c) == ("", "")
