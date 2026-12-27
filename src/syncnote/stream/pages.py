"""중계 페이지(게이트 · 듣기/보기). 바깥 자원을 하나도 부르지 않음.

모양은 관리 서버 화면의 파일(static/tokens.css · ui.css · theme.js)을 그대로 읽어 페이지 안에 넣습니다. 그쪽을 고치면 여기도 같이
바뀝니다. 여기에는 소리와 화면 칸의 모양만 둡니다. 부품 쓰는 법은 docs/DESIGN.md."""

from __future__ import annotations

import base64
import hashlib
import html
from pathlib import Path

from ..webcss import tokens_css

_STATIC = Path(__file__).resolve().parents[1] / "admin_server" / "static"


def _static(name: str) -> str:
    return (_STATIC / name).read_text(encoding="utf-8")       # 줄바꿈이 \r\n 이어도 \n 으로 읽어 CSP 해시가 맞음


CSS = tokens_css() + _static("ui.css") + """
audio{display:block;width:100%}
.screen{display:block;width:100%;aspect-ratio:16/9;object-fit:contain;border:1px solid var(--line);border-radius:var(--r-l);background:var(--shade)}
form.note{display:grid}
"""
THEME = _static("theme.js")

# 비밀번호 칸의 [표시]. 스크립트가 없으면 단추도 없음
GATE_JS = """
document.querySelectorAll('input[type=password]').forEach(i=>{
  const w=document.createElement('div'),b=document.createElement('button');
  w.className='pw';b.type='button';b.className='btn';
  const show=on=>{i.type=on?'text':'password';b.textContent=on?'숨김':'표시';b.setAttribute('aria-label',on?'비밀번호 숨김':'비밀번호 표시')};
  i.replaceWith(w);w.append(i,b);show(false);b.addEventListener('click',()=>{show(i.type==='password');i.focus()});
  i.form.addEventListener('submit',()=>show(false));
});
"""

JS = """
const a=document.querySelector('audio'),v=document.querySelector('.screen'),s=document.getElementById('state'),m=document.getElementById('msg');
let timer=0;
function say(text,tone,more){s.textContent=text;s.dataset.tone=tone;m.hidden=!more;m.dataset.tone=tone;m.firstElementChild.textContent=more||''}
async function again(){
  clearTimeout(timer);
  try{
    const r=await fetch('/status',{cache:'no-store'});
    if(r.status===401){location.reload();return}
    const d=await r.json();
    if(d.screen_error)say('소리만 연결됨','warn','화면을 잡지 못하고 있습니다. 다시 시도하는 중입니다.');else say('연결됨','ok');
    if(a.dataset.off){delete a.dataset.off;a.src=a.dataset.src+'?'+Date.now();a.play().catch(()=>{})}
    if(v&&v.dataset.off){delete v.dataset.off;v.src=v.dataset.src+'?'+Date.now()}
  }catch(e){say('끊김','bad','연결이 끊겼습니다. 다시 연결하는 중입니다.');a.dataset.off=1;if(v)v.dataset.off=1}
  timer=setTimeout(again,5000);
}
function lost(e){if(e.target)e.target.dataset.off=1;clearTimeout(timer);timer=setTimeout(again,3000)}
a.addEventListener('error',lost);a.addEventListener('ended',lost);if(v)v.addEventListener('error',lost);
again();
"""


def _sha(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode() + "'"


CSP = (f"default-src 'none'; style-src {_sha(CSS)}; script-src {_sha(THEME)} {_sha(GATE_JS)} {_sha(JS)}; img-src 'self'; media-src 'self'; "
       "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


def _page(title: str, body: str) -> bytes:
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width,initial-scale=1"><meta name="robots" content="noindex"><meta name="color-scheme" content="dark light">'
            f"<title>{html.escape(title)}</title><style>{CSS}</style><script>{THEME}</script></head><body>{body}</body></html>").encode()


STEP_NAMES = (("device", "이 기기"), ("student", "학번"), ("pc", "PC 계정"), ("totp", "인증 앱"))


def _field(name: str, label: str, attrs: str, hint: str = "") -> str:
    more = f'<p class="sub" id="{name}-hint">{hint}</p>' if hint else ""
    return (f'<div class="field"><label for="{name}">{label}</label><input id="{name}" name="{name}" {attrs}'
            f'{f" aria-describedby={chr(34)}{name}-hint{chr(34)}" if hint else ""}>{more}</div>')


def _form(v) -> str:
    """지금 단계에서 넣을 것."""
    e = html.escape
    bad = f'<p class="err" role="alert">{e(v.error)}</p>' if v.error else ""
    if v.step == "device":
        return f'<form class="step-body" method="get" action="/">{bad}<button class="btn btn-block">다시 확인</button></form>'
    if v.step == "student":
        note = "송출하는 PC에 저장된 학번과 비밀번호입니다. 다른 사람은 자기 학교 비밀번호를 넣지 마세요."
        rows = (_field("name", "학번", 'inputmode="numeric" autocomplete="section-student username" autocapitalize="none" required maxlength="100" autofocus')
                + _field("secret", "비밀번호", 'type="password" autocomplete="section-student current-password" required maxlength="200"'))
    elif v.step == "pc":
        note = "송출하는 PC의 Windows 계정입니다."
        rows = (_field("name", "Windows 사용자명", 'autocomplete="section-pc username" autocapitalize="none" required maxlength="100" autofocus')
                + _field("secret", "비밀번호", 'type="password" autocomplete="section-pc current-password" maxlength="200"',
                         "PIN이 아닌 계정 비밀번호입니다. 비밀번호가 없는 계정이면 비워 두세요."))
    elif not v.totp:
        return (f'<div class="step-body"><p>비정상 접속이 의심되어({e(v.alarm)}) 인증 앱 코드가 필요한데, 아직 등록되지 않았습니다. 송출하는 PC에서 '
                '<code>scripts\\doctor.bat</code>을 실행해 등록한 뒤 다시 여세요.</p></div>')
    else:
        note = f"비정상 접속이 의심되어 한 번 더 확인합니다. 이유: {v.alarm}"
        rows = _field("secret", "인증 앱 6자리 코드", 'class="key" inputmode="numeric" autocomplete="one-time-code" required maxlength="7" autofocus')
    return (f'<form class="step-body" method="post" action="/gate/{v.step}"><p class="sub">{e(note)}</p>{rows}{bad}'
            f'<button class="btn btn-primary btn-block">{"다음" if v.step == "student" else "들어가기"}</button></form>')


def gate(title: str, v) -> bytes:
    """단계 목록. 관리 서버 화면과 순서와 이름, 모양이 같음."""
    at, out = [k for k, _ in STEP_NAMES].index(v.step), []
    for n, (key, name) in enumerate(STEP_NAMES):
        if key == "totp" and v.step != "totp":
            continue
        said = html.escape({"device": f"{v.device} {v.ip}", "student": v.student}.get(key, "")) if n < at else ""
        state, mark = ("done", "✓") if n < at else ("todo", n + 1) if n > at else ("failed", "!") if key == "device" else ("next", n + 1)
        word = {"done": "완료", "failed": "확인 실패"}.get(state, "")
        out.append(f'<li class="step" data-state="{state}"{" aria-current=" + chr(34) + "step" + chr(34) if n == at else ""}>'
                   f'<div class="step-head"><span class="badge" aria-hidden="true">{mark}</span><h2><span class="step-name">{name}</span></h2>'
                   f'<span class="step-sum">{said or word}</span></div>{_form(v) if n == at else ""}</li>')
    script = f"<script>{GATE_JS}</script>" if v.step in ("student", "pc") else ""
    return _page(title, f'<main><header class="stack"><h1>{html.escape(title)}</h1><p class="sub">접속을 확인합니다.</p></header>'
                        f'<ol class="steps" aria-label="접속 확인 단계">{"".join(out)}</ol></main>{script}')


def _bell(alarm: str, error: str) -> str:
    if not alarm:
        return ""
    bad = f'<p class="err" role="alert">{html.escape(error)}</p>' if error else ""
    return (f'<form class="note" data-tone="bad" method="post" action="/alarm"><p>경보 중입니다. 이유: {html.escape(alarm)}. '
            '새로 들어오는 접속은 인증 앱 코드까지 넣어야 합니다.</p>'
            + _field("secret", "새 인증 앱 코드", 'class="key" inputmode="numeric" autocomplete="one-time-code" maxlength="7" required')
            + f'{bad}<button class="btn">경보 끄기</button></form>')


def _audio(src: str) -> str:
    return f'<audio controls autoplay preload="none" src="{src}" data-src="{src}"></audio>'


def watch(title: str, audio_path: str, *, screen: bool, alarm: str = "", error: str = "") -> bytes:
    pic = '<img class="screen" src="/screen" data-src="/screen" alt="송출하는 PC의 화면">' if screen else ""
    return _page(title, f"""<main class="{"week" if screen else "page"}"><header class="top"><div><h1>{html.escape(title)}</h1></div>
<span class="status" id="state" role="status">연결 중…</span><form method="post" action="/logout"><button class="btn">나가기</button></form></header>
<p class="note" id="msg" hidden><span></span></p>{_bell(alarm, error)}
{_audio(html.escape(audio_path, quote=True))}{pic}</main><script>{JS}</script>""")


def token_player(title: str, src: str) -> bytes:
    """토큰 방식(auth = "token")의 재생 화면. src 는 토큰까지 붙은 주소."""
    return _page(title, f"""<main class="page"><h1>{html.escape(title)}</h1>{_audio(html.escape(src, quote=True))}
<p class="sub">소리가 안 나면 재생 버튼을 누르세요. 끊기면 새로고침하세요.</p></main>""")
