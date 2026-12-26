# Alfred 클라우드 녹화 (PC 없이 깃허브에서)

## 왜
HUM-4F 같은 교실은 **PC 물리 마이크가 없고**, 안드로이드 폰의 **Alfred 카메라**가 영상·음성
소스입니다. 지금 syncnote 의 Alfred 채널은 **PC 에서** Alfred 뷰어 창을 `gdigrab`(영상) +
VB-CABLE `dshow`(오디오)로 캡처합니다. 그래서 **PC 가 꺼지면 아무것도 녹화/업로드되지
않습니다**(폰은 켜져 있어도). 이를 **PC 없이 클라우드(GitHub Actions)에서** 돌게 하는 것이
목표입니다.

## 선택한 접근 (사용자 결정)
**Alfred 앱은 그대로 두고**, 클라우드가 **Playwright 헤드리스 브라우저**로 **alfred.camera 웹뷰어**를
엽니다. Alfred 계정은 **Google 로그인**이라 CI 에서 비번 자동입력이 불가 → 사람이 **한 번** 로컬에서
로그인한 **세션(storage_state: 쿠키+localStorage)**을 저장·업로드해 재사용합니다.

```
사람(로컬, 1회): alfred login → 창 브라우저로 Google 로그인 → 세션 저장
               alfred session-secret --set → base64 로 GitHub 시크릿 ALFRED_SESSION_B64

GitHub Actions (수업시간 cron, ≤6h):
  Xvfb :99 + PulseAudio
  세션 디코드 → Playwright(창 있는 모드로 Xvfb 에) 가 세션으로 라이브뷰를 염
  → x11grab(:99, 그 브라우저 창) 영상 + pulse 오디오 → 조각 mkv (alfred record, backend=linux)
  → alfred upload → GitHub 릴리스(alfred-YYYY-MM-DD)
```

- 업로드는 **이미 OS 무관**(`alfred upload` = GitHub REST). 바뀌는 건 **캡처 입력뿐**:
  `alfred.backend = "linux"` → `x11grab`(브라우저가 그려진 X 디스플레이) + `pulse`(브라우저 오디오).
  (코드: `src/syncnote/alfred/pipeline.py`.)
- 브라우저는 **헤드리스가 아니라 Xvfb 에 창을 그려야** x11grab 으로 잡힙니다(viewer.open_live_view).

## 관리 창 (GUI) — `scripts\alfred_admin.bat`
터미널 대신 창에서 버튼으로: **점검(doctor) / 로그인·세션 저장 / 세션 점검(verify) / 라이브뷰 /
시크릿 업로드 / 조각 업로드 / 클라우드 녹화 실행(gh) / 설정 편집기 / 세션 폴더**. 각 동작은
`python -m syncnote.alfred <명령>` 을 하위프로세스로 돌리고 출력을 로그창에 실시간 표시합니다
(직접 실행: `py -m syncnote.alfred gui`). 두 런처(`alfred_admin.bat`·`timetable_edit.bat`)는
**관리자 권한 실행을 원칙**으로 하되, 승격이 안 되는 계정에서는 그대로 실행합니다(best-effort).
PySide6 가 필요합니다(없으면 설치 안내). 시작 시 **필수 Alfred 설정(expect_account/expect_device)**
이 비어 있으면 배너로 알리고 [설정 편집기 열기] 로 채우게 합니다.

화면은 `src/syncnote/alfred/admin_window.ui` 입니다(배치·문구·색·스타일 전부, 체크·화살표 그림은
`alfred/icons/*.svg`). `pyside6-designer` 로 열어 바꿀 수 있고, 위젯 이름만 그대로 두면 됩니다(`admin_gui.py` 는
동작과 상태만). 흐름:
- 1→4 단계를 세로 순서로 놓고 **다음에 할 단계의 버튼만 채움색으로**. 카드 테두리·번호 배지가 대기/다음/실행 중/완료(✓)/실패(!).
- 작업이 끝날 때마다 **세션 파일을 다시 읽어** 위 막대와 버튼을 맞춤(초록 = 세션 있음, 빨강 = 없음,
  주황 = 있지만 2단계 점검 실패).
- 세션이 없으면 세션을 읽는 버튼(점검·라이브뷰·시크릿)을 잠그고, **시크릿 업로드는 2단계 점검을 통과해야 열림**
  (신원 게이트 — 엉뚱한 계정·카메라 세션을 올리지 않게).
- dry-run 을 끄면 "녹화하고 업로드" · "조각 업로드 (실제)" 로 글자·색이 바뀜(누르기 전에 결과를 알 수 있게).
- 창 크기·위치는 고정하지 않고 시간표 편집기와 같이 **작업 가능 영역(화면 − 작업 표시줄)** 에 맞춤(`syncnote.qt_screen`):
  처음엔 영역의 92% 까지 줄여 가운데, 영역 밖으로 옮기면 놓은 뒤 되돌림, 모니터·해상도·작업 표시줄이 바뀌어도 다시 맞춤.
  긴 세션 경로는 `…`로 줄이고 전체는 툴팁(1024×768 화면에도 들어가게).
Qt 6 가 뜨지 않는 Windows 10 1703 전 빌드에서는 창 대신 같은 일을 하는 명령을 안내합니다.

> Alfred 설정(`viewer_url`·`backend`·`expect_account`·`expect_device` 등)은 **설정 편집기**
> (`scripts\timetable_edit.bat`)와 **config.example.toml** 에서 관리합니다. `enabled=true` 면
> `expect_account`/`expect_device` 는 **필수**(doctor 경고 + 클라우드는 `verify-session --require`
> 가 차단).

## 준비 (사람이 하는 2단계 — 사용자 요청)
1. **세션 저장(로컬, 창 브라우저):**
   ```
   # 권장: Chrome 을 완전히 닫고(트레이·백그라운드 포함) 평소 프로필을 그대로 연다 — 이미
   #       Alfred/Google 로그인돼 있어 OAuth 없이 라이브뷰가 바로 뜬다.
   python -m syncnote.alfred login --real-chrome
   # 라이브뷰가 보이면 터미널에서 Enter → state/alfred_session.json 저장(alfred.camera 쿠키만)
   #
   # Chrome 을 닫기 싫으면(프로필 복사본, 세션이 빠질 수 있음):
   #   python -m syncnote.alfred login --real-chrome --copy-profile
   # 평소 프로필이 아닌 전용 프로필로 새로 로그인(대개 Google 이 자동화 브라우저를 막음):
   #   python -m syncnote.alfred login
   ```
2. **세션을 GitHub 시크릿으로:**
   ```
   python -m syncnote.alfred session-secret --set        # gh 로 ALFRED_SESSION_B64 설정(값은 stdin)
   # (gh 없으면 --set 없이 실행 → base64 파일 + 올릴 명령 안내)
   ```
   세션 쿠키는 **채팅/argv 에 남기지 말 것** — session-secret 이 stdin 으로 넘깁니다.

## 솔직한 난관 (깨지기 쉬움 — 러너에서 반복 검증 필요)
1. **Alfred 의 에뮬레이터/루팅 탐지**: 많은 앱이 에뮬레이터에서 로그인·재생을 거부. Play
   Integrity/SafetyNet 우회는 불안정.
2. **로그인/2FA/캡차**: 계정 자동 로그인이 막히거나 수동 개입이 필요할 수 있음.
3. **WebRTC(P2P)가 데이터센터 IP 에서 붙는지**: Alfred 라이브뷰는 P2P — 러너↔폰 연결이
   TURN 없이는 실패할 수 있음.
4. **오디오 캡처**: `adb screenrecord` 는 **영상만·3분 제한**. 그래서 에뮬레이터 오디오를
   PulseAudio sink 로 빼서 `ffmpeg -f pulse` 로 따로 받아야 함(이 설계가 그렇게 함).
5. **Actions 한도**: 호스트 러너 작업은 **최대 6시간**·일회성. 하루종일은 수업 블록별 cron
   으로 쪼개야 함. (상시 24/7 이 꼭 필요하면 작은 클라우드 VM 이 더 맞음 — 그 경우 같은
   `backend=linux` 캡처를 VM 에서 돌리면 됨.)

## 단계 계획
- **단계 0 (완료)**: 캡처를 backend-agnostic 로. `backend="linux"` → x11grab+pulse. 업로드 재사용.
  (이 PR: pipeline.py/config.py + 테스트, 그리고 아래 워크플로 스캐폴드.)
- **단계 1**: 워크플로 스캐폴드(`.github/workflows/alfred-cloud-capture.yml`, **수동 실행만**)에서
  에뮬레이터 부팅 + PulseAudio + Xvfb + `alfred record`(backend=linux, 소스는 테스트 패턴/정적
  화면) + `alfred upload` 의 **파이프라인 전체가 도는지** 검증(Alfred 앱 없이 먼저 배선 확인).
- **단계 2**: 에뮬레이터에 Alfred APK 설치 + 로그인(시크릿) + 라이브뷰 열기 자동화. 탐지/P2P
  난관을 여기서 실측하며 해결(또는 한계 확인).
- **단계 3**: 안정화되면 cron(수업 시간) + 재시도·실패알림. 필요 시 VM 로 승격.

## 신원 게이트 (엉뚱한 카메라 수집 방지)
한 레포(이 레포)가 여러 교실을 담으므로 **레포명↔기기명 유사도(퍼지) 매칭은 부적절**합니다
(과매칭/누락). 대신 세션 안의 **명시적 식별자로 정확 일치**합니다. 세션 localStorage 에
신뢰할 수 있는 신원이 있습니다: 로그인 계정(`*.email` / `*.appUserId`)과 카메라 리소스
(`ac.viewer.device.resource`). 워크플로는 디코드한 세션이 **지정한** 계정/기기와 정확히 같을
때만 수집하고, 다르면 job 을 실패시켜(녹화·업로드 안 함) 엉뚱한 카메라를 잡지 않습니다.

- 설정: 시크릿 `ALFRED_EXPECT_ACCOUNT`(email 또는 appUserId), `ALFRED_EXPECT_DEVICE`
  (device.resource). 레포에 PII 를 커밋하지 않도록 **값은 시크릿으로**.
- 로컬 점검:  `python -m syncnote.alfred verify-session --state state/alfred_session.json
  --expect-account <email>`  (일치=0, 불일치=1; ID 는 출력에 마스킹됨).
- `--require`(CI 가 씀): 기대값이 하나도 없으면 통과시키지 않고 거부(의도적 1:1 지정 강제).
- 설정은 `[alfred] expect_account/expect_device` 로도 가능하나, CI 는 env(시크릿)가 우선.

## 필요한 시크릿(러너)
- `ALFRED_SESSION_B64`: 로컬에서 저장한 Google 로그인 세션(base64). `login` + `session-secret`.
- `ALFRED_EXPECT_ACCOUNT` / `ALFRED_EXPECT_DEVICE`: 신원 게이트 기대값(위 참고).
- 업로드 토큰(릴리스 쓰기): 업로더(`secrets.py`)는 env **`GITHUB_TOKEN`**(없으면 `GH_TOKEN`/
  `GITHUB_PAT`)를 읽는다. 워크플로의 Upload 단계가 `GITHUB_TOKEN = secrets.SYNCNOTE_GITHUB_TOKEN
  || secrets.GITHUB_TOKEN` 로 넣는다 — 전용 PAT 시크릿 `SYNCNOTE_GITHUB_TOKEN` 이 있으면 그걸,
  없으면 Actions 자동 토큰(같은 레포 릴리스 쓰기엔 `permissions: contents: write` 로 충분)을 쓴다.
  (주의: env 이름을 `SYNCNOTE_GITHUB_TOKEN` 으로만 두면 업로더가 못 읽는다 — 반드시 `GITHUB_TOKEN`.)
- `ALFRED_EMAIL` / `ALFRED_PASSWORD`: 에뮬레이터 Alfred 로그인(단계 2).
- (선택) `ALFRED_APK_URL`: 설치할 APK 위치(Play Store 설치는 Google 계정 필요).

## 관련 코드
- `src/syncnote/alfred/pipeline.py` — `backend` 별 ffmpeg 입력(gdigrab/dshow ↔ x11grab/pulse).
- `src/syncnote/alfred/__main__.py` — `record` / `upload` 진입점(업로드는 OS 무관).
- `src/syncnote/alfred/upload.py` — `alfred-<날짜>` 릴리스 업로드(재사용).
- `.github/workflows/alfred-cloud-capture.yml` — 클라우드 녹화 워크플로(WIP, 수동 실행).
