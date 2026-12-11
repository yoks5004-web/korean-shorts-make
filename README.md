# korean-shorts-make

한국어 유튜브 쇼츠 자동 제작 프로그램. 대본 입력부터 사진·영상 배치, AI 음성, 자동 자막, MP4 출력까지 지원.

## 현재 기능 (최소 버전 v0.1)

- **대본 → 장면 나누기**: 빈 줄로 장면을 구분
- **배경 배치**: 장면마다 사진(천천히 확대 효과), 영상(반복 재생), 단색 배경
- **AI 음성**: Microsoft Edge 무료 한국어 음성 (여성 `sunhi`, 남성 `injoon`, `hyunsu`)
- **자동 자막**: 대사를 짧게 나눠 화면에 입히고, 업로드용 `.srt`도 함께 저장
- **자막 싱크**: AI 음성이 알려 주는 단어별 시간에 맞춰 각 자막이 실제로 말하는 순간에 나타남
- **상단 제목 고정**: 영상 위쪽에 제목을 계속 띄움. 두 줄, 강조 색, 반투명 띠 지원. 장면마다 바꿀 수도 있음
- **자막 강조 색**: `*별표*`로 감싼 말은 강조 색으로, 지금 말하는 단어는 다른 색으로 표시 (글자 색도 변경 가능)
- **배경음악**: 선택 사항, 음량 조절 가능
- **장면 전환 효과**: 부드럽게 겹치기, 검은/흰 화면 거쳐 가기, 밀기, 닦아내기, 원형, 확대 등 11가지 + 무작위
- **출력**: 1080×1920 세로 MP4 (30fps, H.264 + AAC)

## 설치

1. Python 3.10 이상
2. [ffmpeg](https://ffmpeg.org/download.html) 설치 후 `ffmpeg -version`이 실행되는지 확인
   - Windows: `winget install ffmpeg` / macOS: `brew install ffmpeg` / Ubuntu: `sudo apt install ffmpeg`
3. 의존성 설치

```bash
pip install -r requirements.txt
```

## 사용법 1: 화면(GUI)으로 만들기

```bash
python -m shorts_maker.gui
```

Windows에서는 `run_gui.bat`을 더블클릭해도 됩니다.

![GUI 화면](docs/gui.png)

1. 왼쪽에 대본을 씁니다. 빈 줄로 장면을 나눕니다.
   대본 위 **상단 제목** 칸에 제목을 쓰면 영상 위쪽에 계속 표시됩니다. `|`는 줄바꿈, `*별표*`는 강조 색이고, 크기·색·**띠**(반투명 배경)를 고를 수 있습니다.
2. 대사를 넣을 장면에 커서를 두고 **사진 넣기 / 영상 넣기 / 배경색 넣기**를 누르면 그 장면의 배경이 지정됩니다.
   강조하고 싶은 말을 선택하고 **★ 강조 표시**를 누르면 `*별표*`로 감싸집니다. (다시 누르면 풀림)
3. 오른쪽에서 목소리, 속도, 자막 글꼴·크기·색, 배경음악, 장면 전환 효과, 저장 위치를 고릅니다.
   색 상자를 누르면 색을 바꿀 수 있고, **말하는 단어**를 체크하면 지금 읽는 단어가 그 색으로 바뀝니다.
4. **영상 만들기**를 누르고, 끝나면 **영상 보기**로 확인합니다.

대본은 **저장/열기**로 `.txt` 파일로 보관할 수 있습니다.

> Linux에서 `No module named 'tkinter'`가 나오면 `sudo apt install python3-tk`를 설치하세요. Windows·macOS 공식 Python에는 포함되어 있습니다.

## 사용법 2: 명령줄로 만들기

```bash
python -m shorts_maker examples/sample_script.txt -o output/sample.mp4
```

음성 생성에는 인터넷 연결이 필요합니다. 음성 없이 화면과 자막만 먼저 확인하려면 `--tts silent`를 붙이세요.

### 대본 형식

```text
# '#'으로 시작하는 줄은 주석입니다.
[title: 물 한 잔의 | *놀라운* 효과]

[image: assets/cat.jpg]
첫 번째 장면 대사입니다. 여러 줄로 써도 한 장면으로 이어집니다.

[video: assets/street.mp4]
두 번째 장면 대사입니다.

[color: #0f3d3e]
배경 지정이 없으면 기본 단색 배경을 씁니다. *별표*로 감싼 말은 강조 색으로 보입니다.
```

- 장면은 **빈 줄**로 나눕니다.
- 미디어 경로는 **대본 파일이 있는 폴더 기준**입니다.
- 사진·영상은 세로 화면에 맞게 자동으로 잘립니다.
- `[title: ...]`은 그 장면부터 영상 위쪽에 고정할 제목입니다. `|`는 줄바꿈, `*별표*`는 강조 색입니다. 다른 장면에서 `[title: 새 제목]`으로 바꾸거나, `[title:]`로 비워 숨길 수 있습니다.
- `*별표*`로 감싼 말은 자막에서 강조 색으로 보입니다. 별표는 음성과 `.srt`에서는 빠집니다. 여는 별표와 닫는 별표의 짝이 맞아야 합니다.

### 주요 옵션

| 옵션 | 설명 | 기본값 |
|---|---|---|
| `-o` | 출력 파일 경로 | `output/shorts.mp4` |
| `--tts` | `edge`(AI 음성) / `silent`(무음 테스트) | `edge` |
| `--voice` | `sunhi`, `injoon`, `hyunsu` 또는 edge 음성 이름 | `sunhi` |
| `--rate` | 말하기 속도, 예: `+15%` | `+0%` |
| `--font` | 자막 글꼴 이름 (Windows: `Malgun Gothic`, macOS: `Apple SD Gothic Neo`) | `Noto Sans CJK KR` |
| `--fonts-dir` | 글꼴 파일이 있는 폴더 (설치하지 않은 글꼴 사용 시) | |
| `--font-size` | 자막 크기 | `84` |
| `--caption-chars` | 자막 한 줄 최대 글자 수 | `16` |
| `--text-color` | 자막 글자 색 (`#RRGGBB`) | `#FFFFFF` |
| `--highlight-color` | `*강조*` 색 | `#FFD400` (노랑) |
| `--active-color [색]` | 지금 말하는 단어를 이 색으로 표시. 색을 생략하면 하늘색 | 사용 안 함 |
| `--title` | 처음부터 쓸 상단 제목 (대본의 `[title:]`이 나오면 그 장면부터 바뀜) | 없음 |
| `--title-size`, `--title-color` | 상단 제목 크기와 색 | `100`, `#FFFFFF` |
| `--title-box` | 상단 제목 뒤에 화면 너비의 반투명 검은 띠 | 사용 안 함 |
| `--bgm`, `--bgm-volume` | 배경음악 파일과 음량(0~1) | 없음, `0.12` |
| `--transition` | 장면 전환: `fade`, `fadeblack`, `fadewhite`, `dissolve`, `slideleft`, `slideup`, `wipeleft`, `smoothleft`, `circleopen`, `zoomin`, `radial`, `random`, `none` | `fade` |
| `--transition-duration` | 전환 길이(초). 짧은 장면에서는 자동으로 줄어듭니다 | `0.5` |
| `--keep-temp` | 중간 파일 남기기 (디버깅) | |

결과 영상 옆에 같은 이름의 `.srt` 자막 파일이 생깁니다.

자막 싱크는 AI 음성(edge)이 보내 주는 단어별 시작 시각을 대본 글자에 맞춰 정합니다. 띄어쓰기·문장부호가 달라도 맞추고, 숫자처럼 다르게 읽힌 부분은 앞뒤 단어 시간으로 채웁니다. 무음 모드(`--tts silent`)에서는 단어 시간이 없어 글자 수 비율로 추정합니다. 진행 기록의 `자막 싱크:` 줄에서 어느 방식이 쓰였는지 볼 수 있습니다.

장면 전환은 장면 경계를 가운데에 두고 앞뒤 화면을 겹쳐서 만듭니다. 음성은 그대로 이어지므로 전환 효과를 넣어도 대사가 잘리거나 영상 길이가 바뀌지 않습니다.

## 구조

```text
shorts_maker/
  script.py     대본 파싱
  tts.py        음성 생성 (edge / silent)
  align.py      음성 단어 시간 ↔ 대본 글자 맞추기
  subtitles.py  자막 나누기·시간 정하기, 강조 색, 상단 제목, ASS/SRT 작성
  render.py     장면 렌더링 → 전환 효과로 잇기 → 자막·배경음악 → MP4
  cli.py        명령줄 실행
  gui.py        데스크톱 화면 (tkinter)
examples/       예시 대본과 샘플 사진·영상
tests/          단위 테스트 (python -m pytest)
```

## 다음 단계 후보

- 썸네일 이미지 자동 생성
- 여러 대본 한 번에 만들기
