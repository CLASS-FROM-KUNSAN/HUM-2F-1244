"""관리 서버 화면의 디자인 규칙(docs/DESIGN.md)을 코드로 지킴."""

import re

import pytest

from syncnote import alfred
from syncnote.admin_server.core import APPS, STATIC

_DARK, _LIGHT = (dict(re.findall(r"--([\w-]+):\s*([^;]+);", x))
                 for x in (STATIC / "tokens.css").read_text(encoding="utf-8").split(":root[data-theme=light]"))
TOKENS = _DARK
THEMES = {"dark": _DARK, "light": {**_DARK, **_LIGHT}}
UI = re.sub(r"/\*.*?\*/", "", (STATIC / "ui.css").read_text(encoding="utf-8"), flags=re.S)
HTML = {n: (STATIC / n).read_text(encoding="utf-8") for n in ["gate.html", *APPS.values()]}
JS = {p.name: p.read_text(encoding="utf-8") for p in STATIC.glob("*.js")}


def _lum(hex_: str) -> float:
    v = [int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in v)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str, theme: str) -> float:
    t = THEMES[theme]
    x, y = sorted((_lum(t[a]), _lum(t[b])), reverse=True)
    return (x + 0.05) / (y + 0.05)


def test_ui_css_uses_only_tokens():
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", UI), "색은 tokens.css 에만"
    rules = re.sub(r"@media[^{]+", "", UI)
    assert set(_LIGHT) <= set(_DARK) and all(v.startswith("#") for v in _LIGHT.values()), "라이트에서는 색만 바뀜"
    assert set(re.findall(r"[\d.]+px", rules)) <= {"1px", "2px"}, "선 두께 말고는 토큰으로"
    used = set(re.findall(r"var\(--([\w-]+)\)", UI + "".join(JS.values())))
    local = {"tb", "tl", "tt"}                                  # 톤에 따라 바뀌는 지역 이름
    assert used - local <= set(TOKENS), used - local - set(TOKENS)
    assert set(TOKENS) <= used, f"안 쓰는 토큰: {set(TOKENS) - used}"


def test_scripts_do_not_hardcode_colors():
    for name, text in JS.items():
        assert not re.search(r"[\"'`:]#[0-9a-fA-F]{6}\b", text), name


def test_every_class_in_markup_is_defined():
    defined = set(re.findall(r"\.([a-z][\w-]*)", UI))
    for name, text in HTML.items():
        used = {c for m in re.findall(r'class="([^"]+)"', text) for c in m.split()}
        assert used <= defined, (name, used - defined)
    for name, text in JS.items():
        used = {c for m in re.findall(r'\bel\("\w+","([^"]+)"', text) for c in m.split()}
        assert used <= defined, (name, used - defined)


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize(("fg", "bg"), [
    ("text", "bg"), ("text", "surface"), ("text", "raised"), ("text", "inset"), ("text", "info-bg"), ("text", "bad-bg"),
    ("text-2", "bg"), ("text-2", "surface"), ("text-2", "raised"), ("text-2", "info-bg"), ("text-2", "bad-bg"),
    ("text-2", "inset"), ("info-text", "bg"), ("info-text", "info-bg"), ("ok-text", "ok-bg"), ("ok-text", "ok-fill"),
    ("ok-text", "surface"), ("warn-text", "warn-bg"), ("warn-text", "surface"), ("warn-text", "info-bg"),
    ("bad-text", "bad-bg"), ("bad-text", "bad-fill"), ("bad-text", "surface"), ("on-primary", "info-fill"),
    ("on-primary", "info-fill-2"), ("on-fill", "warn-fill"), ("on-fill", "warn-fill-2")])
def test_text_contrast(fg, bg, theme):
    assert contrast(fg, bg, theme) >= 4.5


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize(("line", "bg"), [("line-strong", "bg"), ("line-strong", "surface"), ("line-strong", "inset"),
                                          ("info-line", "bg"), ("bad-line", "bg"), ("text-off", "surface")])
def test_control_boundary_contrast(line, bg, theme):
    assert contrast(line, bg, theme) >= 3


def test_colors_match_the_qt_window():
    """웹과 Qt 관리 창이 따로 놀지 않게. line-strong 만 대비 때문에 다름."""
    from pathlib import Path
    qt = (Path(alfred.__file__).parent / "admin_window.ui").read_text(encoding="utf-8").lower()
    colors = {k: v.lower() for k, v in TOKENS.items() if v.startswith("#") and k != "line-strong"}
    assert not {k: v for k, v in colors.items() if v not in qt}


def test_every_page_picks_the_theme_before_it_is_drawn():
    for name, text in HTML.items():
        head = text.split("</head>")[0]
        assert '<script src="/static/theme.js"></script>' in head and 'content="dark light"' in head, name


def test_ios_date_and_time_boxes_are_drawn_like_the_others():
    """실기 2026-12-27(iPhone): 날짜·시각 칸이 안쪽 여백만큼 넓어져 옆 칸을 덮고 창 밖으로 나감."""
    rule = re.search(r"input\[type=date\],input\[type=time\]\{([^}]*)\}", UI).group(1)
    assert "-webkit-appearance:none" in rule and "min-width:0" in rule
    assert not re.search(r"repeat\(\d+,1fr\)|:1fr 1fr", UI), "1fr 은 내용보다 좁아지지 않음 → minmax(0,1fr)"


def test_the_windows_timetable_uses_the_light_colors():
    text = (STATIC.parents[1] / "timetable" / "gui.py").read_text(encoding="utf-8")
    warm = dict(re.findall(r'"(\w+)": "(#[0-9a-f]{6})"', text.split("WARM = {")[1].split("}")[0]))
    assert len(warm) == 11 and set(warm.values()) <= set(THEMES["light"].values())


def test_dialog_buttons_and_errors_stay_in_view():
    assert "position:sticky" in re.search(r"\.dialog-acts\{([^}]*)\}", UI).group(1)
    for i in ("ed", "hd"):
        assert f'<div class="dialog-acts"><p class="err" id="{i}-err"' in HTML["timetable.html"]


def test_the_error_page_uses_the_same_colors():
    from syncnote.admin_server import web
    a, b = web.ERROR_CSS.split("@media(prefers-color-scheme:light)")
    assert set(re.findall(r"#[0-9a-f]{6}", b)) <= set(_LIGHT.values()) and set(re.findall(r"#[0-9a-f]{6}", a)) <= set(_DARK.values())


def test_the_relay_uses_these_very_files():
    """중계 페이지는 색과 부품을 따로 갖지 않음."""
    from types import SimpleNamespace

    from syncnote.stream import pages
    files = [(STATIC / n).read_text(encoding="utf-8") for n in ("tokens.css", "ui.css", "theme.js")]
    assert pages.CSS.startswith(files[0] + files[1]) and files[2] == pages.THEME
    extra = pages.CSS[len(files[0] + files[1]):]
    assert "#" not in extra and set(re.findall(r"var\(--([\w-]+)\)", extra)) <= set(TOKENS)
    defined = set(re.findall(r"\.([a-z][\w-]*)", UI + extra))
    v = SimpleNamespace(error="x", device="d", ip="i", student="s", alarm="a", totp=True)
    made = [pages.watch("t", "/live", screen=k, alarm="a", error="x") for k in (True, False)] + [pages.token_player("t", "/live")]
    for step in ("device", "student", "pc", "totp"):
        made.append(pages.gate("t", SimpleNamespace(**{**vars(v), "step": step})))
    for body in (m.decode().split("<body>")[1] for m in made):
        assert {c for m in re.findall(r'class="([^"]+)"', body) for c in m.split()} <= defined
