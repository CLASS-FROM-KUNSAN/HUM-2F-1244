"""관리 서버와 중계가 내보내는 tokens.css. 기기(OS)의 라이트·다크를 스크립트 없이도 따르게 서버가 규칙을 덧붙입니다.

기기 설정은 서버가 요청만 보고는 알 수 없습니다(iPhone 의 Safari 는 알려 주지 않고, Chrome 도 https 에서만 알려 줌).
그래서 두 색을 모두 보내고 브라우저가 고르게 합니다.
  1) theme.js 가 돌면: 자동이면 기기 설정, 아니면 고른 모드를 html[data-theme] 에 적음 → 그것이 이김
  2) theme.js 가 못 돌면: data-theme 이 없으므로 아래 @media 가 기기 설정대로 고름(예전에는 늘 다크였음)
라이트 값은 tokens.css 의 한 곳에만 적습니다. 여기서는 그것을 옮겨 담기만 합니다.
"""

from __future__ import annotations

import re
from pathlib import Path

TOKENS = Path(__file__).with_name("admin_server") / "static" / "tokens.css"
_LIGHT = re.compile(r":root\[data-theme=light\]\{([^{}]*)\}")


def tokens_css() -> str:
    text = TOKENS.read_text(encoding="utf-8")
    found = _LIGHT.findall(text)
    if len(found) != 1:                 # 파일을 잘못 고쳐도 화면은 떠야 함(시험이 알림)
        return text
    return f"{text}@media (prefers-color-scheme:light){{:root:not([data-theme]){{{found[0]}}}}}\n"
