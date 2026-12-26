# Tailscale 설치기 (저장소 내장 — 마지막 수단)

실시간 송출(`syncnote stream`)에 필요한 Tailscale 이 PC 에서 사라졌을 때 되살리는
복구 설치(`src/syncnote/stream/ts_install.py`)가 **다른 수단이 모두 안 될 때** 쓰는 파일입니다.

복구 순서: 이 PC 에 둔 파일(`tools/tailscale/`, `SYNCNOTE_TAILSCALE_INSTALLER_PATH`) →
공식 배포 `https://pkgs.tailscale.com/stable/?mode=json` 의 이 기기 종류 MSI(amd64/arm64/x86) →
작은 공식 exe → winget → **여기**.

## 들어 있는 것 (설치기를 그대로 두지 않고 잠근 7z 조각만)
| 원본 | 조각 | 쓰임 |
|---|---|---|
| `tailscale-setup-1.106.6-amd64.msi` (171.6 MB) | `tailscale-setup-1.106.6-amd64.7z.001..010` (16 MB) | **먼저** — 64비트 Windows(amd64) 에서 망 없이 설치 |
| `tailscale-setup-1.104.2.exe` (1.39 MB) | `tailscale-setup-1.104.2.7z.001..004` (128 KB) | MSI 가 안 되면 — 작은 설치기라 설치 중 MSI 를 받아 옴 |

- 원본 해시는 `SHA256SUMS`. 두 파일 모두 공식 서버 해시와 같고 Authenticode `CN=Tailscale Inc.` 서명.
- 다른 기기 종류(arm64·x86)에는 amd64 MSI 를 쓰지 않고 exe 로 넘어갑니다.
- 꺼낸 뒤 해시·서명을 다시 확인하고 `/quiet /norestart` 로 설치(관리자가 아니면 UAC 한 번).

## 잠금 암호 (`ts_install.archive_password`)
단순 해시가 아니라 **해시 + 파일 이름 규칙**을 함께 정규화해 만듭니다.
1. 이름 규칙 정규화: `Tailscale_Setup-1.106.6-AMD64.MSI` → `tailscale|setup|1.106.6|amd64|msi`
   (소문자, `_`→`-`, 낱말 / 버전 / 기기 종류 / 확장자, 없는 칸은 `-`)
2. `PBKDF2-HMAC-SHA512(원본 해시, "syncnote/vendor-lock/v1|" + 이름 규칙, 200,000회)` → base64url 86자

7z 는 LZMA2 · AES-256 · 헤더 암호화(`-mhe=on`) — 암호 없이는 안의 파일 이름도 안 보입니다.
이 프로그램이 같은 계산으로 암호를 만들어 `py7zr`(requirements)로 엽니다(없으면 PC 의 7-Zip).
해시를 그대로 넣으면 열리지 않습니다.

**가리기이지 비밀이 아닙니다** — 규칙이 이 저장소의 코드에 있으므로 코드를 읽는 사람은 만들 수
있습니다. GitHub 에서 설치기를 그대로 받거나 검색되지 않게 하는 정도입니다.

## 바꿀 때 (개발 PC, 7-Zip 필요)
```
python -m syncnote.stream.ts_install --pack <설치기 경로> [--volume 16m]
```
옛 조각을 지우고 새 조각과 `SHA256SUMS` 줄을 만듭니다(LZMA2·AES·`-mhe=on`·`-mf=off`).
`-mf=off` 가 빠지면 7-Zip 이 실행 파일용 BCJ2 필터를 써서 `py7zr` 가 못 엽니다(7-Zip 없는 PC 에서
실패) — `tests/test_ts_install.py::test_vendored_hash_matches_file` 가 7-Zip 없이 py7zr 만으로 열어
해시가 맞는지, 설치기가 그대로 들어 있지 않은지 봅니다.

## 배포 페이지 사본 (`pkgs-stable.html`)
`https://pkgs.tailscale.com/stable/` 페이지 그대로(2026-12-26). 페이지에 닿지 못할 때
`src/syncnote/stream/ts_catalog.py` 가 이 사본에서 운영체제별 파일 이름과 리눅스 배포판별 설치법을
읽습니다(구획 78개, 리눅스 배포판 73개 중 70개를 apt·dnf·yum·zypper 레시피로 정규화).
명령은 사본·페이지의 글자를 그대로 실행하지 않고, 값(저장소·키 주소, `pkgs.tailscale.com/stable/` 안만)을
뽑아 비대화식 명령을 새로 만듭니다(`tailscale up` 로그인은 하지 않음). 갱신:
```
python -m syncnote.stream.ts_install --refresh-snapshot
python -m syncnote.stream.ts_install --catalog      # 정규화 결과 보기
```
