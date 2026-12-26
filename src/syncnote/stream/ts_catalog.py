"""Tailscale 배포 페이지(https://pkgs.tailscale.com/stable/)를 읽어 운영체제별 설치법으로 정규화합니다.

페이지는 운영체제·배포판마다 `<details id="debian-bookworm" class="os-linux linux-distro">` 구획에
`<pre>` 설치 명령, Windows·macOS·static 구획에 파일 링크가 있습니다. 이 모듈은 DOM 을 훑어 구획을
모으고(parse_page), 리눅스 구획은 **값만** 뽑아 레시피로 만듭니다(normalize_distro) — 키·저장소 주소와
패키지 관리자 종류. 실행할 명령은 레시피로부터 우리가 만듭니다(recipe_commands: 비대화식 -y, 주소는
https://pkgs.tailscale.com/stable/ 안만, `tailscale up`(로그인)은 하지 않음). 긁어온 글자를 셸에 그대로
넣지 않습니다 — 바뀐 웹페이지가 곧 실행 코드가 되지 않게.

페이지에 못 닿으면 저장소에 넣어 둔 같은 페이지의 사본(vendor/tailscale/pkgs-stable.html)을 씁니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from .. import netssl
from ..logging_setup import get as get_logger

log = get_logger("stream.ts_catalog")

PKGS = "https://pkgs.tailscale.com/stable/"
_URL = re.compile(r"https://pkgs\.tailscale\.com/stable/[A-Za-z0-9._/-]+")


@dataclass
class Section:
    id: str
    title: str = ""
    classes: tuple[str, ...] = ()
    text: str = ""                    # <pre> 안 명령(여러 개면 이어서)
    links: list[str] = field(default_factory=list)   # <a href> (상대 주소는 PKGS 기준)
    note: str = ""                    # <p> 설명


class _Walker(HTMLParser):
    """<details id=…> 구획(과 그 안의 summary·pre·a·p)을 모읍니다. 구획은 겹치지 않습니다."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sections: dict[str, Section] = {}
        self._cur: Section | None = None
        self._depth = 0
        self._in: str | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "details" and a.get("id"):
            self._cur = Section(a["id"], classes=tuple((a.get("class") or "").split()))
            self.sections[self._cur.id] = self._cur
            self._depth = 1
            return
        if self._cur is None:
            return
        if tag == "details":
            self._depth += 1
        elif tag in ("summary", "pre", "p"):
            self._in = tag
        elif tag == "a" and a.get("href") and not a["href"].startswith(("#", "mailto:")):
            href = a["href"]
            self._cur.links.append(href if href.startswith("http") else PKGS + href.lstrip("/"))

    def handle_endtag(self, tag):
        if self._cur is None:
            return
        if tag == "details":
            self._depth -= 1
            if self._depth == 0:
                self._cur = None
        elif tag == self._in:
            self._in = None

    def handle_data(self, data):
        if self._cur is None or self._in is None:
            return
        if self._in == "summary":
            self._cur.title += data.strip()
        elif self._in == "pre":
            self._cur.text += data
        elif self._in == "p":
            self._cur.note += " ".join(data.split()) + " "


def parse_page(html: str) -> dict[str, Section]:
    w = _Walker()
    w.feed(html)
    return w.sections


# ---------------------------------------------------------------------------
# 리눅스 배포판 → 레시피
# ---------------------------------------------------------------------------
@dataclass
class Recipe:
    id: str
    family: str                        # apt | yum | dnf | zypper
    repo_url: str = ""                 # yum·dnf·zypper 의 .repo, apt 의 .list
    key_url: str = ""                  # apt 의 키(.gpg/.asc)
    key_mode: str = ""                 # keyring(/usr/share/keyrings) | apt-key(옛 방식)
    dnf5: bool = False                 # `dnf config-manager addrepo --from-repofile=` (dnf5)
    enable_service: bool = False       # 페이지가 systemctl enable --now tailscaled 를 시킴


def normalize_distro(s: Section) -> Recipe | None:
    """구획의 명령에서 값만 뽑습니다. 아는 꼴이 아니면 None(그 배포판은 다른 수단으로)."""
    t = s.text
    urls = _URL.findall(t)
    service = "systemctl enable --now tailscaled" in t
    if "apt-get install tailscale" in t or "apt install tailscale" in t:
        key = next((u for u in urls if u.endswith((".gpg", ".asc"))), "")
        lst = next((u for u in urls if u.endswith(".list")), "")
        if key and lst:
            mode = "keyring" if "/usr/share/keyrings" in t else "apt-key"
            return Recipe(s.id, "apt", repo_url=lst, key_url=key, key_mode=mode, enable_service=service)
        return None
    repo = next((u for u in urls if u.endswith(".repo")), "")
    if not repo:
        return None
    if "zypper" in t:
        return Recipe(s.id, "zypper", repo_url=repo, enable_service=service)
    if "dnf " in t:
        return Recipe(s.id, "dnf", repo_url=repo, dnf5="addrepo" in t, enable_service=service)
    if "yum" in t:
        return Recipe(s.id, "yum", repo_url=repo, enable_service=service)
    return None


@dataclass
class Catalog:
    sections: dict[str, Section]
    source: str = ""                   # live | snapshot

    def recipe(self, target: str) -> Recipe | None:
        s = self.sections.get(target)
        return normalize_distro(s) if s is not None and "linux-distro" in s.classes else None

    def distros(self) -> list[str]:
        return [k for k, s in self.sections.items() if "linux-distro" in s.classes and k != "static"]

    def _files(self, sid: str) -> list[str]:
        s = self.sections.get(sid)
        return [Path(u).name for u in (s.links if s else []) if u.startswith(PKGS)]

    def index(self) -> dict:
        """`?mode=json` 과 같은 꼴(ts_install 이 그대로 씀) — 그 주소가 막혔을 때 페이지 링크로."""
        win = self._files("windows")
        msis = {}
        for n in win:
            m = re.fullmatch(r"tailscale-setup-[\d.]+-(amd64|arm64|x86)\.msi", n)
            if m:
                msis[m.group(1)] = n
        exes = [n for n in win if n.endswith(".exe")]
        mac = self._files("macos")
        pkg = next((n for n in mac if n.endswith(".pkg")), None)
        tars = {}
        for n in self._files("static"):
            m = re.fullmatch(r"tailscale_[\d.]+_([a-z0-9]+)\.tgz", n)
            if m:
                tars[m.group(1)] = n
        apk = next((n for n in self._files("android") if n.endswith(".apk")), None)
        out: dict = {"MSIs": msis, "Exes": exes, "Tarballs": tars}
        if pkg:
            out["MacZips"] = {"universal-package": pkg}
        if apk:
            out["APKs"] = {"universal": apk}
        return out


def snapshot_path() -> Path:
    return Path(__file__).resolve().parents[3] / "vendor" / "tailscale" / "pkgs-stable.html"


def _fetch_html(timeout: int) -> str:
    import urllib.request
    req = urllib.request.Request(PKGS, headers={"User-Agent": "syncnote"})
    with netssl.urlopen(req, timeout=timeout) as r:  # noqa: S310 — 고정한 https 주소
        return r.read().decode("utf-8", "replace")


def load(*, fetch=_fetch_html, timeout: int = 30) -> Catalog | None:
    """살아 있는 페이지 → 없으면 저장소 사본. 둘 다 없으면 None."""
    try:
        secs = parse_page(fetch(timeout))
        if secs:
            return Catalog(secs, "live")
    except Exception as exc:  # noqa: BLE001 — 망 차단: 사본으로
        log.info("배포 페이지에 닿지 못해 저장소 사본을 씁니다: %s", exc)
    p = snapshot_path()
    if p.is_file():
        secs = parse_page(p.read_text(encoding="utf-8"))
        if secs:
            return Catalog(secs, "snapshot")
    return None


def refresh_snapshot(*, fetch=_fetch_html) -> Path:
    """(개발용) 페이지를 다시 받아 저장소 사본을 바꿉니다."""
    html = fetch(30)
    if not parse_page(html):
        raise RuntimeError("페이지에서 구획을 하나도 찾지 못했습니다 — 사본을 바꾸지 않음")
    p = snapshot_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(html, encoding="utf-8", newline="\n")
    return p


# ---------------------------------------------------------------------------
# 이 리눅스가 어느 구획인가 (/etc/os-release)
# ---------------------------------------------------------------------------
def read_os_release(path: str = "/etc/os-release") -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k and _:
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def linux_targets(osr: dict[str, str]) -> list[str]:
    """os-release → 페이지 구획 id 후보(앞이 우선). 파생 배포판은 ID_LIKE 로 부모 구획을 봅니다."""
    i = osr.get("ID", "").lower()
    like = osr.get("ID_LIKE", "").lower().split()
    ver = osr.get("VERSION_ID", "")
    major = ver.split(".")[0] if ver else ""
    code = osr.get("VERSION_CODENAME", "").lower()
    ubuntu_code = osr.get("UBUNTU_CODENAME", "").lower()
    c: list[str] = []
    if i in ("debian", "ubuntu", "raspbian") and code:
        c.append(f"{i}-{code}")
    if i == "fedora":
        c += [f"fedora-{ver}", "fedora"]
    if i in ("centos", "rhel"):
        c.append(f"{i}-{major}")
    if i == "ol":
        c.append(f"oracle-{major}")
    if i in ("rocky", "almalinux"):
        c.append(f"rhel-{major}")
    if i == "amzn":
        c.append(f"amazon-linux-{ver}")
    if i == "opensuse-leap":
        c.append(f"opensuse-leap-{ver}")
    if i == "opensuse-tumbleweed":
        c.append("opensuse-tumbleweed")
    if i == "photon":
        c.append(f"photon-{major}")
    if i == "arch":
        c.append("archlinux")
    # 파생(민트·팝OS 등): 우분투 코드네임 → 데비안 코드네임 → RHEL 계열
    if ubuntu_code:
        c.append(f"ubuntu-{ubuntu_code}")
    if "debian" in like and code:
        c.append(f"debian-{code}")
    if ("rhel" in like or "centos" in like or "fedora" in like) and major:
        c.append(f"rhel-{major}")
    seen: list[str] = []
    for x in c:
        if x not in seen:
            seen.append(x)
    return seen


def recipe_commands(r: Recipe, *, key_file: str = "", list_file: str = "") -> list[list[str]]:
    """레시피 → 실행할 명령(root 로). apt 의 키·목록은 ts_install 이 먼저 받아 검사한 임시 파일."""
    if r.family == "apt":
        cmds: list[list[str]] = []
        if r.key_mode == "keyring":
            cmds += [["mkdir", "-p", "-m", "0755", "/usr/share/keyrings"],
                     ["install", "-m", "0644", key_file, "/usr/share/keyrings/tailscale-archive-keyring.gpg"]]
        else:
            cmds.append(["apt-key", "add", key_file])
        cmds += [["install", "-m", "0644", list_file, "/etc/apt/sources.list.d/tailscale.list"],
                 ["apt-get", "update"],
                 ["env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y", "tailscale"]]
    elif r.family == "yum":
        cmds = [["yum", "install", "-y", "yum-utils"],
                ["yum-config-manager", "--add-repo", r.repo_url],
                ["yum", "install", "-y", "tailscale"]]
    elif r.family == "dnf":
        add = (["dnf", "config-manager", "addrepo", f"--from-repofile={r.repo_url}"] if r.dnf5
               else ["dnf", "config-manager", "--add-repo", r.repo_url])
        cmds = [add, ["dnf", "install", "-y", "tailscale"]]
    elif r.family == "zypper":
        cmds = [["zypper", "--non-interactive", "--gpg-auto-import-keys", "ar", "-g", "-r", r.repo_url],
                ["zypper", "--non-interactive", "--gpg-auto-import-keys", "ref"],
                ["zypper", "--non-interactive", "in", "tailscale"]]
    else:
        return []
    if r.enable_service:
        cmds.append(["systemctl", "enable", "--now", "tailscaled"])
    return cmds
