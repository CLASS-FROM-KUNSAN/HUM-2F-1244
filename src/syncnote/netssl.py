"""HTTPS 내려받기용 인증서 검증 — Windows 인증서 체계 먼저, 실패하면 certifi.

Python 의 기본 ssl 은 Windows ROOT 저장소에 **이미 들어 있는** 루트만 읽습니다. Windows 는 루트를 처음 쓸
때 하나씩 받아 오는데(자동 루트 갱신), Python 은 그 과정을 일으키지 않아서 업데이트가 덜 된 PC(Windows
10 1607 LTSB 등)에서는 Let's Encrypt(ISRG Root X1) 같은 사이트가 CERTIFICATE_VERIFY_FAILED 로 실패할 수
있었습니다(2026-12-26 다중 에이전트 검토).

  1) truststore — Windows 의 인증서 검증 엔진(CryptoAPI)을 그대로 씀: 빠진 루트를 자동으로 받아 오고,
     학교망이 TLS 검사용 인증서를 Windows 에 깔아 둔 경우도 통과.
  2) certifi — 프로그램이 들고 다니는 최신 루트 묶음(자동 갱신이 정책으로 막힌 PC).
  3) 기본 ssl.

인증서 검증 실패일 때만 다음 것으로 다시 시도합니다(망 끊김 같은 다른 오류는 그대로 올립니다).
"""

from __future__ import annotations

import ssl
import urllib.error
import urllib.request


def contexts() -> list[tuple[str, ssl.SSLContext]]:
    out: list[tuple[str, ssl.SSLContext]] = []
    try:
        import truststore

        out.append(("windows", truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)))
    except Exception:  # noqa: BLE001 — 없거나(옛 가상환경) 이 OS 에서 못 쓰면 다음으로
        pass
    try:
        import certifi

        out.append(("certifi", ssl.create_default_context(cafile=certifi.where())))
    except Exception:  # noqa: BLE001
        pass
    out.append(("default", ssl.create_default_context()))
    return out


def _cert_error(exc: BaseException) -> bool:
    if isinstance(exc, ssl.SSLCertVerificationError):
        return True
    reason = getattr(exc, "reason", None)
    return isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(exc)


class _Opener:
    def __init__(self, handlers: tuple) -> None:
        self.handlers = handlers

    def open(self, req, timeout: float | None = None):
        last: BaseException | None = None
        for _name, ctx in contexts():
            opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), *self.handlers)
            fetch = opener.open            # 네트워크 열기(파일 open 이 아님)
            try:
                return fetch(req, timeout=timeout)
            except (urllib.error.URLError, ssl.SSLError) as exc:
                if not _cert_error(exc):
                    raise
                last = exc
        assert last is not None
        raise last


def build_opener(*handlers) -> _Opener:
    """urllib.request.build_opener 와 같지만 인증서 검증을 위 순서로."""
    return _Opener(handlers)


def urlopen(req, timeout: float | None = None):
    """urllib.request.urlopen 대신(같은 인자)."""
    fetch = _Opener(()).open               # 네트워크 열기(파일 open 이 아님)
    return fetch(req, timeout=timeout)
