# 야담수첩 포맷 렌더러 (7번 야담 포맷)

1080x1920 · 24fps. 상단 65%(y=0~1248) 실사 영상, 하단 35% 다크 우드 배경에 2단 축소·전환 자막 박스와 골드 구독 문구.

```bash
pip install -r requirements.txt
python yadam/make_yadam.py yadam/day5_ice/project.json
# -> yadam/day5_ice/output/day5_ice.mp4 (+ .srt)
```

- 컷별 실사 클립을 `yadam/day5_ice/media/cut1.mp4` ~ `cut5.mp4`로 넣고 다시 실행하면 완성본이 됩니다.
  (`.jpg/.png` 사진도 됩니다. 이 경우 천천히 확대됩니다.) 파일이 없는 컷은 교체 안내 화면으로 채웁니다.
- 컷 길이는 AI 음성(Edge TTS, `InJoon`, `+12%`) 길이에 맞춰 자동으로 정해지며, 자막 박스 1→2 전환은 두 번째 문장 시작에 맞춥니다.
- 제목·배지·자막·내레이션·속도는 `project.json`에서 고칩니다. `bgm`(파일 경로)과 `bgm_volume`을 넣으면 배경음악이 깔립니다.
