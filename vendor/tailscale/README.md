# Tailscale 설치기 (저장소 내장 — 마지막 수단)

실시간 송출(`syncnote stream`)에 필요한 Tailscale 이 PC 에서 사라졌을 때 되살리는
복구 설치(`src/syncnote/stream/ts_install.py`)가 **다른 수단이 모두 안 될 때** 쓰는 파일입니다.

복구 순서: 이 PC 에 둔 파일(`tools/tailscale/`, `SYNCNOTE_TAILSCALE_INSTALLER_PATH`) →
공식 배포 `https://pkgs.tailscale.com/stable/?mode=json` 의 이 기기 종류 MSI(amd64/arm64/x86) →
작은 공식 exe → winget → **여기**.

- 파일: `tailscale-setup-1.104.2.7z.001` .. `.004` — Tailscale 공식 Windows 설치기
  `tailscale-setup-1.104.2.exe`(1.39 MB)를 **7z 로 잠가 128 KB 조각으로 나눈 것**. 실행 파일은 그대로
  두지 않습니다.
  - 암호: 설치기의 SHA-256(`SHA256SUMS` 의 값). 이 프로그램이 그 값을 알아 스스로 엽니다
    (`ts_install.embedded_payload` — `py7zr`, 없으면 PC 의 7-Zip).
  - AES-256 + 헤더 암호화(`-mhe=on`): 암호 없이는 안의 파일 이름도 보이지 않습니다.
  - **가리기이지 비밀이 아닙니다** — 암호가 같은 저장소에 있으므로 코드를 읽는 사람은 열 수 있습니다.
    GitHub 에서 실행 파일을 그대로 받거나 검색되지 않게 하는 정도입니다.
- 꺼낸 뒤 SHA-256 을 다시 확인하고, Authenticode `CN=Tailscale Inc.` 서명도 확인합니다.
- 실행: 관리자가 아니면 UAC 한 번, `/quiet /norestart`.

## 한계
이 파일은 **작은 설치기**라 설치 중에 이 기기에 맞는 MSI 를 Tailscale 서버에서 받아 옵니다
(전체 MSI 는 amd64 171 MB). 그래서 이 단계가 살리는 경우는 "프로그램(Python)의 내려받기·검증
경로는 막혔지만 Windows 자체 통신은 되는 PC"(프록시·인증서 검사 등)입니다. **완전히 망이 끊긴
PC** 는 첫 단계를 쓰세요 — 공식 MSI 를 `tools/tailscale/` 에 넣어 두면(.gitignore, PC 마다) 가장
먼저 그것으로 설치합니다.

## 바꿀 때
새 설치기 `<이름>.exe` 를 받은 폴더에서(7-Zip):
```
sha256sum <이름>.exe > SHA256SUMS
7z a -t7z -m0=LZMA2 -mx=9 -mf=off -mhe=on -p<SHA256SUMS 의 해시> -v128k <이름>.7z <이름>.exe
```
`-mf=off` 를 빼면 7-Zip 이 실행 파일용 BCJ2 필터를 써서 `py7zr` 가 못 엽니다(7-Zip 이 없는
강의실 PC 에서 실패) — 테스트가 7-Zip 없이 py7zr 만으로 열리는지 봅니다.
`<이름>.7z.001..` 과 `SHA256SUMS` 만 여기에 넣고 `.exe` 는 넣지 않습니다.
`tests/test_ts_install.py::test_vendored_hash_matches_file` 가 실제로 열어 해시가 맞는지, `.exe` 가 없는지 봅니다.
