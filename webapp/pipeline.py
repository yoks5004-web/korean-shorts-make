"""웹 작업 하나: 대본 → 장면 분할 → 이미지 수집 → 음성·자막·효과 → MP4."""

from __future__ import annotations

import logging
import random
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from shorts_maker import autoscene, bgm, ffmpeg, images
from shorts_maker.render import MOTIONS, TRANSITIONS, Options, make_video
from shorts_maker.script import Scene, ScriptError

log = logging.getLogger(__name__)

DURATIONS = (30, 45, 60)
VOICES = {  # 화면 이름: edge 음성
    "female": ("여성 (선희)", "sunhi"),
    "male": ("남성 (인준)", "injoon"),
    "male2": ("남성 (현수)", "hyunsu"),
}
BGM_CHOICES = {"none": "없음", **{k: v[0] for k, v in bgm.MOODS.items()}, "upload": "직접 올리기"}
WEB_TRANSITIONS = ["fade", "random", "fadeblack", "slideleft", "slideup", "circleopen", "zoomin",
                   "dissolve", "none"]
MAX_SCRIPT_CHARS = 2000
MIN_SCRIPT_CHARS = 10


@dataclass
class JobParams:
    script: str
    duration: int = 45
    voice: str = "female"
    bgm: str = "calm"
    bgm_volume: float = 0.12
    transition: str = "fade"
    title: str = ""
    topic: str = ""                      # 이미지 검색 힌트 (선택)
    active_word: bool = True             # 지금 말하는 단어 색 강조
    image_paths: list[str] = field(default_factory=list)  # 직접 올린 사진 (장면 순서대로)
    bgm_path: str | None = None          # 직접 올린 배경음악


@dataclass
class Settings:
    tts_engine: str = "edge"
    image_search: bool = True
    threads: int = 2                     # FFmpeg 스레드 수 (무료 서버 메모리 보호)
    quality: str = "fast"                # fast | high
    bgm_cache: Path | None = None


class UserError(ValueError):
    """사용자에게 그대로 보여 줄 한국어 오류."""


def recommended_chars(duration: int) -> tuple[int, int]:
    cps = autoscene.CHARS_PER_SECOND
    return int(duration * cps * 0.8), int(duration * cps * 1.3)


def validate(p: JobParams) -> None:
    text = autoscene.clean_script(p.script)
    chars = len(re.sub(r"\s", "", text))
    if chars < MIN_SCRIPT_CHARS:
        raise UserError(f"대본이 너무 짧습니다. {MIN_SCRIPT_CHARS}자 이상 입력해 주세요.")
    if len(p.script) > MAX_SCRIPT_CHARS:
        raise UserError(f"대본이 너무 깁니다. {MAX_SCRIPT_CHARS}자 이하로 줄여 주세요.")
    if p.duration not in DURATIONS:
        raise UserError("영상 길이는 30초, 45초, 60초 중에서 골라 주세요.")
    if p.voice not in VOICES:
        raise UserError("목소리를 다시 선택해 주세요.")
    if p.bgm not in BGM_CHOICES:
        raise UserError("배경음악을 다시 선택해 주세요.")
    if p.bgm == "upload" and not p.bgm_path:
        raise UserError("배경음악 파일을 올려 주세요. (또는 다른 배경음악을 고르세요)")
    if p.transition not in TRANSITIONS:
        raise UserError("장면 전환 효과를 다시 선택해 주세요.")
    if text.count("*") % 2:
        raise UserError("강조 표시(*)의 짝이 맞지 않습니다. *강조할 말*처럼 앞뒤에 하나씩 넣어 주세요.")
    if len(p.title) > 40:
        raise UserError("상단 제목은 40자 이하로 써 주세요.")
    # 가장 빠른 속도로 읽어도 목표보다 훨씬 길면 미리 알려 줍니다.
    fastest = autoscene.estimate_seconds(text, rate_percent=50)
    if fastest > p.duration * 1.5:
        _, hi = recommended_chars(p.duration)
        raise UserError(f"{p.duration}초 영상에 비해 대본이 너무 깁니다 (현재 {chars}자). "
                        f"약 {hi}자 이내로 줄이거나 더 긴 영상 길이를 골라 주세요.")


def _assign_motions(n: int, seed: str) -> list[str]:
    rng = random.Random(seed)
    names = list(MOTIONS)
    out: list[str] = []
    for _ in range(n):
        choices = [m for m in names if not out or m != out[-1]]
        out.append(rng.choice(choices))
    return out


def build_short(p: JobParams, job_dir: Path, settings: Settings,
                progress: Callable[[int, str], None]) -> dict:
    """영상을 만들고 결과 파일 정보를 돌려줍니다."""
    validate(p)
    job_dir.mkdir(parents=True, exist_ok=True)

    progress(3, "대본을 장면으로 나누는 중")
    planned = autoscene.plan_scenes(p.script, p.duration)
    if not planned:
        raise UserError("대본에서 읽을 문장을 찾지 못했습니다.")
    n = len(planned)

    # ---- 이미지: 직접 올린 사진을 앞 장면부터, 나머지는 자동 검색 ----
    img_dir = job_dir / "images"
    finder = images.ImageFinder(enabled=settings.image_search)
    results: list[images.ImageResult | None] = [None] * n
    for i, path in enumerate(p.image_paths[:n]):
        results[i] = images.ImageResult(Path(path), "직접 올린 사진")
    todo = [i for i in range(n) if results[i] is None]
    done = 0

    def fetch(i: int) -> images.ImageResult:
        kws = planned[i].keywords
        extra = [p.topic] + ([autoscene.KO_EN[p.topic]] if p.topic in autoscene.KO_EN else [])
        return finder.find(kws, img_dir / f"scene{i + 1:02d}.jpg", autoscene.search_queries,
                           extra_queries=extra)

    if todo:
        progress(5, f"장면 {n}개 이미지 찾는 중")
        # 같은 이미지를 피하려고 순서대로 찾되, 서비스 응답을 기다리는 동안은 병렬로 진행
        with ThreadPoolExecutor(max_workers=3) as pool:
            for i, res in zip(todo, pool.map(fetch, todo)):
                results[i] = res
                done += 1
                progress(5 + int(25 * done / len(todo)), f"이미지 찾는 중 ({done}/{len(todo)})")
    fallback_count = sum(1 for r in results if r and r.is_fallback and r.keyword != "직접 올린 사진")

    motions = _assign_motions(n, job_dir.name)
    scenes = [Scene(text=ps.text, caption=ps.caption, media_type="image",
                    media=str(res.path), motion=motions[i],
                    title=p.title.strip() or None,
                    thumbnail=("" if i == 0 else None))
              for i, (ps, res) in enumerate(zip(planned, results))]

    # ---- 배경음악 ----
    bgm_file = None
    if p.bgm == "upload":
        bgm_file = p.bgm_path
    elif p.bgm != "none":
        progress(30, "배경음악 준비 중")
        cache = settings.bgm_cache or (job_dir / "bgm")
        bgm_file = str(bgm.make_bgm(p.bgm, Path(cache) / f"{p.bgm}.m4a"))

    fast = settings.quality != "high"
    o = Options(
        tts_engine=settings.tts_engine, voice=VOICES[p.voice][1],
        target_seconds=float(p.duration),
        active_color="#4DE8FF" if p.active_word else None,
        title_box=True,
        bgm=bgm_file, bgm_volume=max(0.0, min(0.5, p.bgm_volume)),
        transition=p.transition, transition_duration=0.5,
        motion_supersample=1.5 if fast else 2.0,
        preset_intermediate="ultrafast" if fast else "veryfast",
        preset_final="veryfast" if fast else "medium",
        crf_final=22 if fast else 20,
        threads=settings.threads,
    )

    tracker = _ProgressFromLog(n, progress)
    output = job_dir / "shorts.mp4"
    try:
        make_video(scenes, output, o, log=tracker)
    except ScriptError as exc:
        raise UserError(str(exc)) from exc

    credits = images.credits_text([r for r in results if r])
    if credits:
        (job_dir / "credits.txt").write_text(credits + "\n", encoding="utf-8")
    thumb = job_dir / "shorts_thumbnail.jpg"
    return {
        "video": output.name,
        "srt": "shorts.srt" if (job_dir / "shorts.srt").is_file() else None,
        "thumbnail": thumb.name if thumb.is_file() else None,
        "duration": round(ffmpeg.duration(str(output)), 1),
        "scenes": n,
        "fallback_images": fallback_count,
        "credits": credits,
        "notices": tracker.notices,
    }


class _ProgressFromLog:
    """렌더러의 진행 기록을 읽어 진행률(%)로 바꿉니다."""

    _STEP = re.compile(r"^\[(\d+)/(\d+)\] (음성 생성|장면 렌더링)")

    def __init__(self, n: int, progress: Callable[[int, str], None]):
        self.n = n
        self.progress = progress
        self.notices: list[str] = []

    def __call__(self, message: str) -> None:
        log.info(message)
        m = self._STEP.match(message)
        if m:
            i, n, kind = int(m.group(1)), int(m.group(2)), m.group(3)
            if kind == "음성 생성":
                self.progress(32 + int(23 * i / n), f"내레이션 음성 만드는 중 ({i}/{n})")
            else:
                self.progress(55 + int(30 * i / n), f"장면 영상 만드는 중 ({i}/{n})")
        elif message.startswith("영상 길이 맞추기"):
            self.progress(32, message)
        elif message.startswith("장면 잇는 중"):
            self.progress(86, "장면 전환 효과 넣는 중")
        elif message.startswith("자막 입히는 중"):
            self.progress(90, "자막과 배경음악 합치는 중")
        elif message.startswith("썸네일"):
            self.progress(97, "썸네일 만드는 중")
        elif message.startswith(("알림:", "주의:")):
            self.notices.append(message.split(":", 1)[1].strip())
