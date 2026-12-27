# 설정 안내

전체 항목과 주석은 [`config.example.toml`](../config.example.toml) 에
있습니다. 여기서는 **자주 고치게 되는 것**과 **실수하기 쉬운 것**만
다룹니다.

```bat
REM 설정이 올바른지 검사
scripts\doctor.bat
REM 또는
.venv\Scripts\python -m syncnote config check
```

잘못된 값은 **한꺼번에 모아서** 알려 줍니다. 하나 고치고 다시 돌리는
일을 반복하지 않아도 됩니다.

---

## 장소마다 설정을 다르게 쓰기

집 데스크탑과 강의실 노트북에서 설정이 달라야 한다면, 저장소를 두 번
clone 하지 말고 **환경변수로 설정 파일을 바꿔치기** 하세요.

```bat
set SYNCNOTE_CONFIG=D:\설정\노트북.toml
scripts\record_now.bat
```

`general.machine_label` 을 서로 다르게 두면 릴리스 에셋 이름에
구분자가 붙어 어느 PC에서 올린 것인지 알 수 있습니다.

> `machine_label` 은 에셋 이름에 들어가므로 **영문/숫자**로 두세요.
> GitHub 가 비ASCII 문자를 버리기 때문에 한글로 두면 사라집니다.

---

## 녹화

### 용량을 줄이고 싶을 때

슬라이드 위주 강의는 아래 정도로 충분히 읽힙니다.

```toml
[recording.video]
fps          = 5
crf          = 32
scale_width  = 1280
preset       = "veryfast"
```

1시간에 대략 150~400MB 수준이 됩니다. `fps` 를 올리거나 `crf` 를
내리면 빠르게 커집니다.

### 세그먼트 길이

```toml
[recording]
segment_minutes = 30
```

| 값 | 결과 |
|---|---|
| 15 | 파일이 많아져 관리가 번거롭지만 **동영상** 세그먼트의 크래시 피해가 가장 작음 |
| 30 | 기본값. 2GiB 를 거의 넘지 않음. **오디오 트랙은 30초마다 fsync** 되므로 크래시·전원손실 시 최대 ~30초만 손실 |
| 60 | 고화질이면 2GiB 를 넘어 분할 업로드 발생 |
| 0 | 끊지 않음. **권하지 않습니다** |

> 오디오 트랙(.wav)은 세그먼트 중간에도 약 30초 간격으로 디스크에 강제 플러시됩니다(`os.fsync`).
> 세그먼트가 길어도 오디오 손실 창은 ~30초로 제한됩니다. 동영상(.mkv)은 ffmpeg 가 관리하는
> 컨테이너라 중간 플러시 보장 없이 세그먼트 단위로 완결됩니다. 동영상 손실 창을 더 줄이고 싶으면
> 세그먼트를 15분으로 낮추세요.

### 오디오 트랙 구성

```toml
[recording.audio]
track_layout = "separate"
```

- `separate` — 시스템/마이크를 별도 트랙. 나중에 한쪽만 쓸 수 있습니다.
- `mixed` — 하나로 합침. 파일이 작지만 분리 불가, 전사 품질도 떨어집니다.
- `both` — 둘 다. 트랙 3개.

`separate` 를 권합니다. mkv 는 트랙이 여러 개여도 대부분의 플레이어가
잘 재생하고, VLC 에서 `오디오 > 오디오 트랙` 으로 고를 수 있습니다.

### 녹화 트리거

네 가지를 동시에 켜 둬도 됩니다. 단, 같은 시각에 둘이 겹치면
**두 번째는 무시**됩니다 (작업 스케줄러의 `IgnoreNew`).

```toml
[recording.triggers]
manual           = true    # record start   (false 면 녹화하지 않고 알림)
schedule         = true    # record schedule (시간표)
watch            = true    # record watch   (프로그램 감지)
```

시간표는 이렇게 씁니다.

```toml
[[recording.timetable]]
name  = "자료구조"
day   = "mon"        # mon tue wed thu fri sat sun
start = "09:00"
end   = "10:50"

[[recording.timetable]]
name  = "운영체제"
day   = "wed"
start = "13:00"
end   = "14:50"
```

```bat
REM 등록한 시간표와 다음 녹화 시각 확인
scripts\show_timetable.bat
```

### 시간표 편집기 (GUI)

손으로 적는 대신 화면에서 편집할 수 있습니다. PySide6 가 필요합니다
(`pip install PySide6`).

```bat
scripts\timetable_edit.bat
REM 또는: python -m syncnote timetable edit [-c config.toml]
```

- **시간표 탭**: 빈 칸을 드래그하면 수업 추가, 블록을 끌면 이동, 아래
  가장자리를 끌면 길이 조절, 더블클릭하면 수정. 5분 단위로 맞춥니다.
  여러 요일 수업은 시간이 함께 움직이고, **Shift** 를 누른 채 끌면 그
  요일만 떼어 옮깁니다. 시간이 겹치는 수업은 나란히 그립니다. 녹화는 한 번에 하나라,
  **실제로 녹화되지 않는 구간**이 생기는 수업만 빨간 테두리로 표시하고(마우스를 올리면
  "수 기초웹프로그래밍 10:30~10:50 (20분) 녹화 안 됨 — 자료구조 녹화 중 · 정책: 앞 수업 우선"),
  상태줄에도 보여 줍니다. 계산은 녹화기(`record schedule`·`stream schedule`)와 같습니다.

### 겹치는 수업 — `recording.overlap`

| 값 | 겹치는 구간 | 잃는 것 |
|---|---|---|
| `"merge"` (기본) | 앞 수업 시작부터 뒤 수업 끝까지 **한 번에 쭉(원테이크)**, 파일 이름에 둘 다 | 없음 — 수업별 시작·끝은 파일 안 메타데이터에 |
| `"first"` | 앞 수업을 끝까지, 뒤 수업은 그 뒤부터 | 뒤 수업 앞부분 |
| `"last"` | 뒤 수업이 시작하면 넘김. 뒤 수업이 앞 수업 안에 들어가면 끝난 뒤 앞 수업을 이어서 | 앞 수업 일부 |

- 여유 시간(`pre_roll_minutes`·`post_roll_minutes`)끼리만 겹치면(바로 이어지는 수업) 값과
  상관없이 두 수업 사이 한가운데서 나눕니다. 예전에는 앞 수업의 post-roll 때문에 뒤 수업이
  앞부분을 잃었습니다.
- `record schedule --show` 도 요일별로 녹화되지 않는 구간을 보여 줍니다.

### 녹화 파일 안 메타데이터

겹치든 안 겹치든 **모든 녹화 파일(mkv/mp4)** 에 수업 정보를 넣습니다. 파일만 따로
돌아다녀도 무슨 수업을 언제 어떻게 녹화했는지 알 수 있습니다.

- **태그**: `TITLE`, `DATE_RECORDED`, `COMMENT`(사람이 읽는 요약), `SYNCNOTE_CLASSES`(수업별
  JSON — 이름·요일·예정 시작/끝·과목코드·과목명·레포·강의실·교수·전사 언어),
  `SYNCNOTE_TRIGGER`(schedule/manual/watch), `SYNCNOTE_OVERLAP_POLICY`(겹칠 때),
  `SYNCNOTE_WINDOW_START/END`(이 녹화 전체 계획), `SYNCNOTE_SEGMENT`·`_START`·`_END`(이 파일),
  `SYNCNOTE_PRE_ROLL_MIN`·`POST_ROLL_MIN`, `SYNCNOTE_MACHINE`, `SYNCNOTE_VERSION`.
- **챕터**: `수업 전 여유 → 자료구조 → 자료구조 + 영어2 (겹침) → 영어2 → 수업 후 여유`.
  30분 단위로 나뉜 파일마다 그 파일 안 시각으로 잘라 넣어, 플레이어(VLC 등)에서 수업
  시작으로 바로 건너뛸 수 있습니다.
- 수동(`record start`)·감지(`record watch`) 녹화도 남깁니다. 그때 시간표에 걸린 수업이
  있으면 그 수업 정보까지.
- 강의실·교수·과목코드는 시간표 편집기의 칸에서 옵니다. 비밀번호·토큰·학번은 넣지 않습니다.
- 확인: `ffprobe -show_format -show_chapters 파일.mkv`
- **수업 목록 탭**: 표로 보고 추가/수정/복제/삭제.
- **공휴일 탭**: 쉬는 날. 그날 수업은 녹화·송출 일정에서 건너뜁니다.
  "3월 1일(일) 삼일절" 같은 목록을 붙여넣어 한 번에 넣을 수 있습니다.
- **파일 메뉴**: 저장(Ctrl+S), iPad 시간표 앱(Swift) 백업 JSON 가져오기/내보내기.
- Ctrl+Z / Ctrl+Y 로 실행 취소 / 다시 실행.
- **eClass 과목 연결**: 수업명과 과목코드 칸에 글을 적거나 `▾`(아래 화살표)를 누르면 eClass 과목이
  `자료구조 [코드] · 학기 · 일치 90%` 로 펼쳐집니다(띄어쓰기·음절 순서 무관, 최근 학기 먼저). 하나를 고르면
  수업명과 과목코드가 한 번에 채워집니다. 목록에 없으면 그냥 적으면 됩니다. `eClass` 줄은 적은 것이
  eClass 과목과 맞는지 알려 줍니다(코드가 다른 과목 것이면 경고). 관리 서버의 시간표 화면도 똑같습니다 —
  판정은 두 곳 모두 `eclass/catalog.py` 의 `options`·`judge` 를 부릅니다. 편집 메뉴 `eClass 과목과 연결…` 은 과목코드가 빈 수업을
  한꺼번에 연결합니다(확신 있는 것만 미리 체크, 한 번에 실행 취소).
  - 과목 목록이 아직 없으면 `eClass 과목과 연결…` 이 **바로 `scripts\eclass_probe.bat` 을
    실행**해 받아 옵니다(브라우저 창이 뜸, 출력은 편집기 창에 표시). 비밀번호가 저장돼
    있지 않아 `secrets set eclass` 안내가 나오면, 편집기가 probe 를 닫고
    `scripts\set_password.bat 1` 을 새 콘솔 창으로 엽니다. 거기에 비밀번호를 넣고 창을
    닫으면 probe 를 다시 돌려 목록을 받습니다(두 번째도 비밀번호를 달라고 하면 멈추고 알림).
  - 수집할 과목을 이름으로 적었을 때(`eclass.courses`)도 같은 일치율을 씁니다. 다만 사람이 보지 않고 고르므로
    85% 이상일 때만 고르고, 똑같이 비슷한 분반은 모두 받습니다. 맞는 과목이 없으면 전 과목을 받습니다.
    과목코드로 적으면 이름과 상관없이 그 과목만 받습니다.
  - 받은 목록은 `<data_dir>/state/eclass_courses.json` 에 남습니다(과목코드·과목명·학기·
    교수명·요일·수업 시간·강의실). `eclass sync`·`eclass probe` 둘 다 이 파일을 갱신합니다.
  - 요일·시간·강의실은 학교 홈페이지에 공개된 수강편람(학사/장학 게시판의 수업시간표 엑셀)에서 읽습니다. eClass 에는
    강의실이 없습니다. 과목은 이름이 아니라 과목코드(연도·학기·학수번호·분반)로 찾습니다. 편람에 없는 과목만 eClass
    `학습 시간표` 에서 읽습니다. 편람은 7일마다 다시 받고, 엑셀은 남기지 않습니다. 끄려면 `eclass.handbook = false`.
    `집중강의`·`원격강의` 는 매주 그 시각에 하는 수업이 아니므로 시간을 채우지 않고 그렇다고 알립니다.
    GitHub Actions 에서는 이 폴더가 저장소에 올라가므로 교수명·요일·시간·강의실을 읽지도 남기지도 않습니다.
  - 과목을 고르면 이 값도 수업 창에 채워집니다. 직접 적은 값은 바꾸지 않습니다. 요일마다 시간이 다르면 하나만
    채우고 나머지는 따로 추가하라고 알립니다. **저장하면 그 시각에 녹화하므로 저장 전에 확인하세요.**
  - 과목코드가 있으면 녹화 파일이 어느 과목인지 이름이 조금 달라도 정확히 판정됩니다.

**저장(Ctrl+S)하면** 다음 순서로 이어집니다.

1. 설정 확인
   - config.toml 이 **없으면**: `새 config.toml 만들기` 창 → `만들기` 를 눌러야 다음으로.
   - config.toml 이 **있으면**: config.example.toml 과 비교해 빠진 설정을 찾습니다. 있으면
     경고와 함께 설정 창이 열리고(빠진 항목이 맨 위), 저장하면 고친 값(안 고치면 예시 값)으로
     채워 넣습니다. 없으면 바로 다음으로.
2. 시간표 저장
3. **설치 · 점검 창**
   1. `scripts\setup.bat` 실행(가상환경·라이브러리·브라우저·ffmpeg). 출력은 창 안에, 끝나면 다음으로.
   2. `requirements.txt` 와 실제 설치(.venv)를 맞춰 보고, 빠졌거나 버전이 안 맞는 줄만 설치.
   3. eClass 비밀번호가 OS 자격증명 저장소에 없으면 `scripts\set_password.bat 1` 을 새 콘솔로.
   4. `scripts\doctor.bat --json` · `scripts\devices.bat --json` 결과를 그림으로. 맨 위에는
      setup.bat 이 끝에 안내하던 '다음 순서'(설정 → 비밀번호 → 점검 → 오디오 장치)를
      했는지/안 했는지 체크 목록으로 보여 줍니다. `닫기` 로 끝.

창을 닫으며 저장할 때는 설치·점검을 건너뜁니다. 다시 돌리려면 **파일 → 설치 · 점검 다시 실행…**.

실패했을 때:

- **이미 된 것은 건너뜀** — `.venv`·패키지·ffmpeg·Chromium 이 다 있으면 setup.bat 을 안 돌립니다.
  돌린 뒤에는 종료 코드가 아니라 실제 상태로 성공을 판정합니다.
- **원인 추정**(출력 문구) 후 종류별로 대응:
  - 일시적(파일 잠김·네트워크·프록시·멈춤) → 2·4·8초 뒤 다시(최대 3회)
  - 자동 해결(파이썬 없음 → 편집기 파이썬으로 `.venv`, Chromium·ffmpeg 만 빠짐 → 그것만 다시)
  - 사용자 할 일(디스크 부족·긴 경로·인증서·설정 오류 → 설정 창, 숨은 비밀번호 창 → 다시 열기)
  - 다시 해도 안 됨(이 파이썬용 패키지 없음) → 이유와 수동 방법
- 편집기가 쓰는 중인 패키지(PySide6 등)는 **'편집기를 닫고 설치'** 버튼으로 — 새 콘솔이
  편집기가 닫히기를 기다렸다가 설치하고 편집기를 다시 엽니다.
- 버전은 맞는데 import 가 안 되는 패키지는 한 번 강제 재설치, 그래도 안 되면 VC++ 재배포 패키지 안내.
- 프로세스마다 시간 한도·'출력 없이' 한도(멈춤 감지).
- 시도 이력: `<data_dir>/state/setup_history.json`. 같은 단계가 같은 이유로 연달아 두 번
  실패했으면 다음엔 자동 재시도를 생략하고 수동 방법을 바로 보여 줍니다.
- 마이크 실측: 마이크만 1초씩 열어 소리가 들어오는지 잽니다(저장 안 함). 쓰는 마이크가 정확히
  0(신호 경로 없음)이면 경고하고 소리가 들어오는 장치를 제안합니다.

**파일 → 설정 편집…(Ctrl+,)** 으로 언제든 설정을 고칠 수 있습니다. config.toml 이
있으면 지금 값을 보여 주고, 저장하면 바꾼 줄만 고칩니다(주석·시간표 그대로, 원본은
`.bak`). config.toml 에 없는 항목을 바꾸면 그 섹션 끝에 넣고, 섹션이 없으면 새로
만듭니다. 창을 연 사이 파일이 다른 곳에서 바뀌었으면 저장하지 않습니다.
`예시 값으로` 는 config.example.toml 의 값으로 되돌립니다.

`config.example.toml` 은 편집기를 열 때 읽어 둡니다. 예시 파일을 고쳤다면
**파일 → 디스크에서 다시 읽기(F5)** 로 config.toml 과 함께 다시 읽으세요.

**config.toml 이 아직 없으면** 저장 전에 `새 config.toml 만들기` 창이 뜹니다.

- 설정 목록·기본값·설명·분류를 전부 `config.example.toml` 에서 읽습니다
  (코드에 목록이 없습니다 — 예시 파일을 고치면 창도 따라 바뀝니다).
- 왼쪽: 분류(공통 → eClass 수집 → 릴리스 업로드 → 녹화 → 전사 → 송출 → 백업 →
  활동 기록) 와 섹션. 맨 위 **먼저 확인할 항목** 은 실제 설정 검사에 걸린
  항목만 모읍니다(예: 학번이 비어 있음).
- 오른쪽: 항목마다 설명 첫 줄을 제목으로, 나머지 설명과 키 이름을 같이
  보여 줍니다. 켜기/끄기는 체크, 숫자는 숫자 칸, 목록은 한 줄에 하나.
  바꾼 항목은 왼쪽 띠가 호두색, 검사에 걸린 항목은 붉은색. `예시 값으로` 로 되돌림.
- 위쪽 검색과 `바꾼 항목만`, 아래쪽 실시간 설정 검사(누르면 그 항목으로 이동).
- `만들기` 를 누르면 예시 파일 **본문 그대로**에 바꾼 값만 그 줄에 넣어
  config.toml 을 만들고(설명 주석이 그대로 남음), 그 뒤에 시간표를 붙입니다.
  취소하면 아무 파일도 만들지 않습니다.

저장하면 config.toml **맨 아래 표시줄 사이만** 다시 씁니다.

```toml
# >>> syncnote 시간표 편집기 (이 아래부터 END 까지는 편집기가 다시 씁니다) >>>
[[recording.timetable]]
name  = "자료구조"
day   = "mon"
start = "09:00"
end   = "10:50"
room  = "공학관 401호"

[[recording.holidays]]
date = "2026-12-25"
name = "성탄절"
# <<< syncnote 시간표 편집기 <<<
```

- 표시줄 밖의 설정과 주석은 그대로 둡니다. 원본은 `config.toml.bak` 으로 남습니다.
- 손으로 적어 둔 `[[recording.timetable]]` 이 있으면 같은 수업이 두 번
  잡히지 않도록 **주석 처리**합니다(지우지 않음).
- `room`·`professor`·`color`·`course_id` 는 편집기 표시용 칸입니다.
  녹화에는 `name/day/start/end/language` 만 쓰입니다(`course_id` 는 과목 판정에도 쓰임).
- 수업 추가/수정 창은 `src/syncnote/timetable/course_dialog.ui` 입니다.
  `pyside6-designer` 로 열어 드래그 앤 드롭으로 배치를 바꿀 수 있습니다
  (위젯 이름만 그대로 두면 됩니다). 색과 모양은 `src/syncnote/qt_base.qss`, 라이트·다크는 편집기의
  **보기 → 화면 모드** 입니다([DESIGN.md](DESIGN.md)).

---

## 전사

### 저사양 노트북 권장 조합

```toml
[transcribe]
engine       = "faster-whisper"
language     = "ko"
source_track = "system"

[transcribe.batch]
model = "small"
mode  = "queue"      # 쌓아 뒀다가 충전 중에 처리
device = "cpu"
compute_type = "int8"
cpu_threads = 0      # 0 = 코어 수 - 1

[transcribe.realtime]
enabled = false      # 켜지 마세요
```

### 실시간 전사를 꼭 켜야 한다면

```toml
[transcribe.realtime]
enabled     = true
model       = "tiny"
cpu_threads = 2
chunk_sec   = 10     # 길게 잡을수록 문장이 덜 잘립니다

[recording.video]
fps = 5              # 반드시 같이 낮추세요
```

실시간 전사가 입력을 못 따라가면 로그에 경고가 남습니다.
그 경고가 보이면 끄는 게 맞습니다.

---

## 업로드

### 릴리스 태그 — 전부 일 단위

릴리스는 종류와 상관없이 **날짜별**(`<접두사>-년-월-일`)입니다. 한 달치가 한
릴리스에 쌓이지 않습니다. 같은 파일은 업로드 기록으로 걸러지므로 그날 새로
올린 것만 그날 릴리스에 들어갑니다.

| 무엇 | 접두사 키 | 태그 예시 |
|---|---|---|
| 녹화·전사 | `github.tag_prefix_recording` | `recordings-2026-11-21` |
| e-class 자료 | `github.tag_prefix_eclass` | `eclass-2026-11-21` |
| 홈 백업 | `backup.home.tag_prefix` | `home-2026-11-21` |

예전 키 `tag_strategy`·`tag_strategy_eclass`·`fixed_tag` 는 없앴습니다. 남아 있으면
무시하고 `doctor` 가 지워도 된다고 알려 줍니다. `upload --tag` 로 직접 준 태그만 예외입니다.

### 민감한 것은 올리지 않기

```toml
[eclass.upload]
exclude_menus    = ["grade", "attendance"]
allow_extensions = ["pdf", "pptx", "hwp", "docx", "md"]
max_file_mb      = 0     # 0 = 제한 없음
```

### 업로드 없이 수집만

```bat
scripts\eclass_sync.bat --no-upload
```

또는 설정에서:

```toml
[eclass.upload]
enabled = false
```

### 업로드 흉내만 내 보기

실제로 올리지 않고 무엇이 올라갈지 확인합니다.

```bat
.venv\Scripts\python -m syncnote eclass sync --dry-run
```

---

## 강의실 PC 홈 백업

```toml
[backup.home]
enabled = true          # 기본 false

[backup.home.prune]
enabled = true          # 기본 false — 켜면 올라간 파일을 로컬에서 지웁니다
min_age_hours = 24
```

- `python -m syncnote backup home` 이 `%USERPROFILE%` 를 `home-2026-11-13` 릴리스에 올립니다.
  홈 바로 아래 `AppData` 와 `.` 폴더, 정션, OneDrive 클라우드 전용 파일, `exclude_names` 는 빠집니다.
- 올릴 때마다 매니페스트(어느 디렉터리의 어느 파일이 어느 묶음에 있는지)를 같은 릴리스에 올리고,
  앞 매니페스트의 sha256 으로 사슬을 잇습니다. 매니페스트 하나에는 최대 5만 개까지 들어갑니다.
- `python -m syncnote backup prune` 은 GitHub 의 사슬을 내려받아 확인한 뒤, 지금 파일의 해시가
  사슬의 값과 같은 것만 지웁니다. 디렉터리는 남깁니다. 먼저 `--dry-run` 으로 목록을 보세요.
- 상태는 `state/home_backup.sqlite` 에 있습니다(파일 수십만 개라 JSON 이 아닙니다).
- 업로드/삭제 목록: `logs/home-chain.log`, `logs/home-prune.log`.
  자세한 것은 [배포 문서](DEPLOYMENT.md) 를 보세요.

## 데이터 폴더 옮기기

```toml
[general]
data_dir = "D:\\강의자료"
```

- 역슬래시는 **두 번** 써야 합니다 (`\\`). 또는 슬래시(`/`)를 쓰세요.
- `%USERPROFILE%` 같은 환경변수도 씁니다.
- **OneDrive/드롭박스 폴더는 피하세요.** 녹화 중인 파일을 동기화하려
  들면서 충돌하고, 수 GB 를 클라우드에 올려 버립니다.

## 설정 창의 켬/끔 설명 (예시 파일에 적는 법)

시간표 편집기의 **설정 편집** 창은 true/false 항목마다 스위치 옆에 켬·끔 설명을 보여
줍니다. 이 글은 코드에 없고 **`config.example.toml` 의 주석에서 그대로** 읽습니다.
예시 파일만 고치면 됩니다.

```toml
# 녹화 화면에 마우스 커서를 그릴지.          ← 첫 줄은 항목 제목
#   true  = 켬 — 녹화 화면에 마우스 커서가 보입니다   [기본]
#   false = 끔 — 녹화 화면에 마우스 커서가 보이지 않습니다
# (그 밖의 설명은 보통 주석 줄로 — 창에서 회색 글로 나옵니다)
draw_mouse = true
```

- `true  = 켬 — …` / `false = 끔 — …` 두 줄. 예시 값 쪽 줄 끝에 `[기본]`.
- 설명은 **한 문장, 80자 이내**. 무엇이 어떻게 되는지를 주어·목적어·서술어 순서대로
  씁니다(예: "녹화 화면에 마우스 커서가 보입니다"). 자세한 사정은 다른 주석 줄로.
- 더 들여 쓴 줄은 바로 위 켬/끔 줄의 이어지는 설명입니다.
- 한 줄로 `# true = 켬 — A / false = 끔 — B [기본]` 처럼 적어도 읽습니다.
- 키 줄 끝 주석(`enabled = true   # …`) 아래 들여쓴 주석으로 적어도 됩니다.

설정 창을 연 채로 예시 파일을 저장하면 창 위에 **"…이 바뀌었습니다 — 새 설명
불러오기"** 가 뜹니다. 누르면 바뀐 항목·설명이 바로 반영되고, 그때까지 고친 값은
그대로입니다. 창을 닫았다면 **파일 → 디스크에서 다시 읽기**.

설명이 없는 스위치는 창에 "켬/끔 설명이 없습니다" 와 적는 법이 노란 칸으로 나옵니다.
`tests/test_settings_toggle.py` 가 예시 파일의 모든 스위치에 켬/끔 설명이 있고 `[기본]`
이 값과 맞는지, 80자를 넘지 않는지 확인합니다.