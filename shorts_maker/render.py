"""장면별 영상 생성 → 장면 전환 효과로 잇기 → 자막·배경음악 입혀 MP4 출력.

음성과 화면을 따로 처리합니다. 음성은 장면 순서대로 빈틈없이 이어 붙이고,
화면은 장면 경계를 중심으로 앞뒤 장면이 겹치도록 조금씩 길게 만든 뒤
ffmpeg의 xfade 필터로 전환 효과를 넣습니다. 그래서 전환 효과를 넣어도
대사가 잘리거나 겹치지 않고, 자막 시간도 그대로 맞습니다.
"""

from __future__ import annotations

import random
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import align, ffmpeg, subtitles, thumbnail, tts
from .script import Scene

FPS = 30
SHORTS_MAX_SECONDS = 180  # 유튜브 쇼츠 최대 길이 (2024년 10월부터 3분)

# 이름: (ffmpeg xfade 효과 이름, 화면에 보일 한국어 이름)
TRANSITIONS: dict[str, tuple[str, str]] = {
    "none": ("", "없음 (바로 넘김)"),
    "fade": ("fade", "부드럽게 겹치기"),
    "fadeblack": ("fadeblack", "검은 화면 거쳐 가기"),
    "fadewhite": ("fadewhite", "흰 화면 거쳐 가기"),
    "dissolve": ("dissolve", "점점이 바뀌기"),
    "slideleft": ("slideleft", "왼쪽으로 밀기"),
    "slideup": ("slideup", "위로 밀기"),
    "wipeleft": ("wipeleft", "왼쪽으로 닦아내기"),
    "smoothleft": ("smoothleft", "부드럽게 밀기"),
    "circleopen": ("circleopen", "원형으로 열기"),
    "zoomin": ("zoomin", "확대하며 바뀌기"),
    "radial": ("radial", "시계 방향 돌리기"),
    "random": ("", "무작위"),
}


@dataclass
class Options:
    width: int = 1080
    height: int = 1920
    tts_engine: str = "edge"
    voice: str = "sunhi"
    rate: str = "+0%"
    scene_padding: float = 0.35   # 장면 끝에 두는 여유(초)
    font: str = "Noto Sans CJK KR"
    font_size: int = 84
    fonts_dir: str | None = None
    max_caption_chars: int = 16
    text_color: str = "#FFFFFF"
    highlight_color: str = "#FFD400"     # *강조* 색
    active_color: str | None = None      # 말하는 단어 색 (None이면 사용 안 함)
    title_size: int = 100                # 상단 제목 크기 (제목 글은 대본/장면에서 정함)
    title_color: str = "#FFFFFF"
    title_box: bool = False              # 상단 제목 뒤 반투명 띠
    thumbnail: bool = True               # 영상과 함께 썸네일 JPG 만들기
    thumbnail_text: str | None = None    # 썸네일 문구 (없으면 [thumbnail:] → 제목 → 첫 문장)
    thumbnail_size: int = 140
    bgm: str | None = None
    bgm_volume: float = 0.12
    transition: str = "fade"
    transition_duration: float = 0.5
    keep_temp: bool = False
    # 영상 길이 맞추기: 정하면 말하기 속도와 장면 여유를 조절해 이 길이(초)에 가깝게 만듭니다.
    target_seconds: float | None = None
    min_rate: int = -20                  # 길이 맞추기에 쓸 가장 느린 속도(%)
    max_rate: int = 50                   # 길이 맞추기에 쓸 가장 빠른 속도(%)
    max_scene_padding: float = 1.2       # 대본이 짧을 때 늘릴 수 있는 장면 끝 여유(초)
    # 사진 움직임을 부드럽게 하려고 몇 배 해상도에서 확대·이동할지 (클수록 부드럽지만 느림)
    motion_supersample: float = 2.0
    preset_intermediate: str = "veryfast"  # 중간 파일 인코딩 속도
    preset_final: str = "medium"           # 최종 파일 인코딩 속도
    crf_final: int = 20                    # 최종 화질 (낮을수록 고화질·큰 파일)
    threads: int = 0                       # FFmpeg 인코딩 스레드 수 (0 = 자동, 메모리가 적으면 1~2)


@dataclass
class Timeline:
    scene_frames: list[int]    # 장면별 음성 구간 길이(프레임)
    clip_frames: list[int]     # 장면별 화면 클립 길이(프레임, 전환 겹침 포함)
    offsets: list[float]       # 전환 시작 시각(초), 장면 경계 수만큼
    transition_frames: int     # 실제 적용된 전환 길이(프레임, 0이면 전환 없음)

    @property
    def total_seconds(self) -> float:
        return sum(self.scene_frames) / FPS


def plan_timeline(scene_seconds: list[float], transition_seconds: float) -> Timeline:
    """장면 길이와 전환 길이로 화면 클립 길이와 전환 시작 시각을 계산합니다.

    전환은 장면 경계를 가운데에 두고 앞뒤로 절반씩 걸칩니다. 그래서 장면 i의 클립은
    앞쪽 경계에서 절반, 뒤쪽 경계에서 절반만큼 길어집니다. 전체 길이는 음성 길이와 같습니다.
    """
    frames = [max(1, round(s * FPS)) for s in scene_seconds]
    n = len(frames)
    # 전환 길이는 짝수 프레임으로 맞추고, 가장 짧은 장면의 절반을 넘지 않게 합니다.
    d = 2 * round(transition_seconds * FPS / 2) if n > 1 else 0
    if n > 1:
        d = max(0, min(d, (min(frames) // 2) // 2 * 2))
    half = d // 2

    clips = []
    for i, f in enumerate(frames):
        extra = (half if i > 0 else 0) + (half if i < n - 1 else 0)
        clips.append(f + extra)

    offsets, boundary = [], 0
    for f in frames[:-1]:
        boundary += f
        offsets.append((boundary - half) / FPS)
    return Timeline(frames, clips, offsets, d)


def length_warning(seconds: float) -> str | None:
    """쇼츠 최대 길이를 넘으면 경고 문구를 돌려줍니다."""
    if seconds > SHORTS_MAX_SECONDS:
        return (f"주의: 영상이 {seconds:.0f}초로, 쇼츠 최대 길이({SHORTS_MAX_SECONDS // 60}분)를 넘습니다. "
                "일반 영상으로 올라갈 수 있습니다.")
    return None


def caption_style(o: Options) -> subtitles.CaptionStyle:
    return subtitles.CaptionStyle(o.font, o.font_size, o.text_color, o.highlight_color,
                                  o.active_color, o.title_size, o.title_color, o.title_box)


def check_options(o: Options) -> None:
    for color in (o.text_color, o.highlight_color, o.active_color, o.title_color):
        if color:
            subtitles.check_color(color)


def make_thumbnail(scenes: list[Scene], video_output: str | Path, o: Options | None = None) -> Path:
    """영상 없이 썸네일만 만듭니다. 영상 파일 이름 옆에 _thumbnail.jpg로 저장합니다."""
    o = o or Options()
    check_options(o)
    ffmpeg.require_ffmpeg()
    return thumbnail.make_thumbnail(
        scenes, thumbnail.thumbnail_path(Path(video_output).resolve()), caption_style(o),
        o.width, o.height, o.thumbnail_text, o.thumbnail_size, o.fonts_dir)


def _video_args(preset: str = "veryfast") -> list[str]:
    return ["-c:v", "libx264", "-preset", preset, "-crf", "18", "-pix_fmt", "yuv420p",
            "-r", str(FPS)]


# 사진 움직임 (켄 번즈 효과). 이름: 화면에 보일 한국어 이름
MOTIONS: dict[str, str] = {
    "zoomin": "천천히 확대",
    "zoomout": "천천히 축소",
    "panleft": "왼쪽으로 이동",
    "panright": "오른쪽으로 이동",
    "panup": "위로 이동",
    "pandown": "아래로 이동",
}
MOTION_ZOOM = 1.15  # 이동 효과에서 쓰는 확대 배율 (이동할 여유)


def motion_filter(motion: str, frames: int, w: int, h: int) -> str:
    """zoompan 필터 식. 시작과 끝을 부드럽게(ease-in-out) 움직입니다."""
    if motion not in MOTIONS:
        raise ValueError(f"알 수 없는 사진 움직임: {motion}")
    last = max(1, frames - 1)
    p = f"(0.5-0.5*cos(PI*on/{last}))"   # 0 → 1, 부드럽게
    zx = MOTION_ZOOM - 1
    z, x, y = str(MOTION_ZOOM), "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if motion == "zoomin":
        z = f"1+{zx:.3f}*{p}"
    elif motion == "zoomout":
        z = f"{MOTION_ZOOM}-{zx:.3f}*{p}"
    elif motion == "panleft":    # 화면이 왼쪽으로 흘러감 (보는 위치가 오른쪽 → 왼쪽)
        x = f"(iw-iw/zoom)*(1-{p})"
    elif motion == "panright":
        x = f"(iw-iw/zoom)*{p}"
    elif motion == "panup":
        y = f"(ih-ih/zoom)*(1-{p})"
    elif motion == "pandown":
        y = f"(ih-ih/zoom)*{p}"
    return f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={w}x{h}:fps={FPS}"


def _even(v: float) -> int:
    return max(2, int(round(v / 2)) * 2)


def _render_scene_video(scene: Scene, frames: int, out: Path, o: Options) -> None:
    w, h = o.width, o.height
    fit = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"

    if scene.media_type == "image":
        # 확대·이동 효과(켄 번즈). 떨림을 줄이려고 더 큰 해상도에서 움직인 뒤 줄입니다.
        sw, sh = _even(w * o.motion_supersample), _even(h * o.motion_supersample)
        vf = (
            f"scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},"
            f"{motion_filter(scene.motion, frames, w, h)},setsar=1"
        )
        inputs = ["-i", scene.media]  # 사진 한 장에서 zoompan이 모든 프레임을 만듭니다
    elif scene.media_type == "video":
        vf = f"{fit},fps={FPS}"
        inputs = ["-stream_loop", "-1", "-i", scene.media]
    else:
        vf = "setsar=1"
        inputs = ["-f", "lavfi", "-i", f"color=c={scene.media}:s={w}x{h}:r={FPS}"]

    ffmpeg.run([*inputs, "-map", "0:v", "-vf", vf, "-frames:v", str(frames), "-an",
                *_video_args(o.preset_intermediate), *_thread_args(o.threads), str(out)])


def _pad_audio(src: Path, frames: int, out: Path) -> None:
    ffmpeg.run(["-i", str(src), "-af", "apad", "-t", f"{frames / FPS:.6f}",
                "-ar", str(tts.SAMPLE_RATE), "-ac", "2", "-c:a", "pcm_s16le", str(out)])


def _pick_effects(name: str, count: int) -> list[str]:
    if name == "random":
        pool = [fx for key, (fx, _) in TRANSITIONS.items() if fx]
        return [random.choice(pool) for _ in range(count)]
    if name not in TRANSITIONS:
        raise ValueError(f"알 수 없는 전환 효과: {name}")
    return [TRANSITIONS[name][0]] * count


JOIN_GROUP = 4  # 전환 효과를 넣을 때 한 번에 여는 클립 수 (많이 열면 메모리를 많이 씀)


def _xfade_offsets(frames: list[int], d: int) -> list[float]:
    """이어 붙일 클립 길이(프레임)와 전환 길이로 각 전환의 시작 시각(초)을 계산합니다."""
    offsets, total = [], 0
    for k in range(1, len(frames)):
        total += frames[k - 1]
        offsets.append((total - k * d) / FPS)
    return offsets


def _join_video(clips: list[Path], timeline: Timeline, transition: str, work: Path,
                preset: str = "veryfast", threads: int = 0) -> Path:
    out = work / "video.mp4"
    if transition == "none" or timeline.transition_frames == 0:
        (work / "video_list.txt").write_text(
            "".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
        ffmpeg.run(["-f", "concat", "-safe", "0", "-i", "video_list.txt", "-c", "copy", out.name],
                   cwd=str(work))
        return out

    # 클립을 JOIN_GROUP개씩 묶어 전환을 넣고, 묶음끼리 다시 잇습니다 (메모리 절약).
    # 각 클립은 앞뒤로 전환 길이의 절반만큼 여유가 있으므로, 묶음 끝에도 그 여유가 남아
    # 다음 단계에서 같은 방식으로 이을 수 있습니다.
    d = timeline.transition_frames
    effects = _pick_effects(transition, len(clips) - 1)
    items = list(zip(clips, timeline.clip_frames))
    level = 0
    while len(items) > 1:
        next_items, next_effects = [], []
        for g in range(0, len(items), JOIN_GROUP):
            group = items[g:g + JOIN_GROUP]
            if g + len(group) < len(items):
                next_effects.append(effects[g + len(group) - 1])
            if len(group) == 1:
                next_items.append(group[0])
                continue
            frames = [f for _, f in group]
            target = out if len(items) <= JOIN_GROUP else work / f"join{level}_{g:03d}.mp4"
            parts = [f"[{i}:v]settb=AVTB,fps={FPS},format=yuv420p[v{i}]" for i in range(len(group))]
            prev = "v0"
            for i, (fx, offset) in enumerate(zip(effects[g:], _xfade_offsets(frames, d)), 1):
                parts.append(f"[{prev}][v{i}]xfade=transition={fx}:duration={d / FPS:.6f}"
                             f":offset={offset:.6f}[x{i}]")
                prev = f"x{i}"
            inputs = [arg for c, _ in group for arg in ("-threads", "1", "-i", c.name)]
            ffmpeg.run([*inputs, "-filter_complex", ";".join(parts), "-map", f"[{prev}]",
                        *_video_args(preset), *_thread_args(threads), target.name], cwd=str(work))
            next_items.append((target, sum(frames) - (len(group) - 1) * d))
        items, effects = next_items, next_effects
        level += 1
    return out


def _thread_args(threads: int) -> list[str]:
    return ["-threads", str(threads)] if threads else []


def _synthesize_all(scenes: list[Scene], work: Path, o: Options, rate: str, log) -> list[tts.Speech]:
    n = len(scenes)
    speech: list[tts.Speech] = []
    for i, scene in enumerate(scenes, 1):
        log(f"[{i}/{n}] 음성 생성: {scene.text[:30]}")
        speech.append(tts.synthesize(scene.text, work / f"voice{i:03d}.wav",
                                     o.tts_engine, o.voice, rate))
    return speech


MIN_SCENE_PADDING = 0.15  # 길이 맞추기에서 줄일 수 있는 장면 끝 여유의 최솟값(초)


def plan_rate(current_rate: int, speech_seconds: float, target_speech_seconds: float,
              min_rate: int = -20, max_rate: int = 50) -> int:
    """음성 길이가 목표에 맞도록 새 말하기 속도(%)를 계산합니다.

    음성 길이는 (1 + 속도/100)에 반비례한다고 보고 계산합니다.
    """
    if target_speech_seconds <= 0:
        return max_rate
    factor = (1 + current_rate / 100) * speech_seconds / target_speech_seconds
    return int(max(min_rate, min(max_rate, round((factor - 1) * 100))))


def _fit_to_target(scenes: list[Scene], speech: list[tts.Speech], work: Path, o: Options,
                   log) -> tuple[list[tts.Speech], float]:
    """말하기 속도를 바꿔 다시 만들고, 그래도 짧으면 장면 끝 여유를 늘려 목표 길이에 맞춥니다."""
    target = float(o.target_seconds)
    n = len(scenes)
    padding = o.scene_padding
    rate = tts.rate_percent(o.rate)
    for _ in range(2):  # 속도 조절은 최대 두 번
        total = sum(s.duration for s in speech)
        target_speech = max(1.0, target - n * padding)
        if abs(total - target_speech) / target_speech <= 0.03:
            break
        new_rate = plan_rate(rate, total, target_speech, o.min_rate, o.max_rate)
        if new_rate == rate:
            break
        log(f"영상 길이 맞추기: 말하기 속도 {tts.format_rate(rate)} → {tts.format_rate(new_rate)}")
        rate = new_rate
        speech = _synthesize_all(scenes, work, o, tts.format_rate(rate), log)

    total = sum(s.duration for s in speech)
    if total + n * padding < target:
        padding = min(o.max_scene_padding, max(padding, (target - total) / n))
    else:  # 조금 길면 장면 끝 여유를 줄여 맞춥니다
        padding = max(MIN_SCENE_PADDING, min(padding, (target - total) / n))
    final = total + n * padding
    if final > target * 1.1:
        log(f"알림: 대본이 길어서 목표({target:.0f}초)보다 긴 약 {final:.0f}초 영상이 됩니다.")
    elif final < target * 0.9:
        log(f"알림: 대본이 짧아서 목표({target:.0f}초)보다 짧은 약 {final:.0f}초 영상이 됩니다.")
    return speech, padding


def make_video(scenes: list[Scene], output: str | Path, o: Options | None = None,
               log=print) -> Path:
    o = o or Options()
    check_options(o)
    ffmpeg.require_ffmpeg()
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    work = Path(tempfile.mkdtemp(prefix="shorts_"))
    try:
        n = len(scenes)
        speech = _synthesize_all(scenes, work, o, o.rate, log)
        padding = o.scene_padding
        if o.target_seconds:
            speech, padding = _fit_to_target(scenes, speech, work, o, log)

        timed = [align.coverage(sc.text, sp.words) for sc, sp in zip(scenes, speech) if sp.words]
        if timed:
            log(f"자막 싱크: 음성의 단어 시간 사용 (대본과 일치한 글자: 최소 {min(timed) * 100:.0f}%)")
        else:
            log("자막 싱크: 단어 시간 정보가 없어 글자 수로 추정")

        duration = o.transition_duration if o.transition != "none" else 0.0
        timeline = plan_timeline([s.duration + padding for s in speech], duration)

        cues: list[subtitles.Cue] = []
        audio_parts: list[Path] = []
        clips: list[Path] = []
        start = 0.0
        for i, scene in enumerate(scenes, 1):
            frames = timeline.scene_frames[i - 1]
            log(f"[{i}/{n}] 장면 렌더링 ({scene.media_type}, {frames / FPS:.1f}초)")
            clip = work / f"scene{i:03d}.mp4"
            _render_scene_video(scene, timeline.clip_frames[i - 1], clip, o)
            clips.append(clip)

            padded = work / f"audio{i:03d}.wav"
            _pad_audio(work / f"voice{i:03d}.wav", frames, padded)
            audio_parts.append(padded)

            cues += subtitles.make_cues(scene.caption, start, speech[i - 1].duration,
                                        o.max_caption_chars, speech[i - 1].words)
            start += frames / FPS

        label = TRANSITIONS.get(o.transition, ("", o.transition))[1]
        log(f"장면 잇는 중 (전환: {label})")
        video = _join_video(clips, timeline, o.transition, work, o.preset_intermediate, o.threads)
        (work / "audio_list.txt").write_text(
            "".join(f"file '{a.name}'\n" for a in audio_parts), encoding="utf-8")
        ffmpeg.run(["-f", "concat", "-safe", "0", "-i", "audio_list.txt", "-c", "copy", "audio.wav"],
                   cwd=str(work))

        log("자막 입히는 중")
        style = caption_style(o)
        scene_starts = [sum(timeline.scene_frames[:i]) / FPS for i in range(n)]
        titles = subtitles.title_spans([sc.title for sc in scenes], scene_starts,
                                       timeline.total_seconds)
        subtitles.write_ass(cues, work / "subs.ass", o.width, o.height, style, titles)
        srt = output.with_suffix(".srt")
        subtitles.write_srt(cues, srt)

        sub_filter = "subtitles=subs.ass"
        if o.fonts_dir:
            sub_filter += f":fontsdir={ffmpeg.escape_filter_value(str(Path(o.fonts_dir).resolve()))}"

        args = [*_thread_args(o.threads), "-i", video.name, "-i", "audio.wav"]
        if o.bgm:
            args += ["-stream_loop", "-1", "-i", str(Path(o.bgm).resolve())]
            graph = (
                f"[0:v]{sub_filter}[v];"
                f"[2:a]volume={o.bgm_volume}[b];"
                "[1:a][b]amix=inputs=2:duration=first:normalize=0[a]"
            )
            args += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]"]
        else:
            args += ["-vf", sub_filter, "-map", "0:v", "-map", "1:a"]
        args += [
            "-c:v", "libx264", "-preset", o.preset_final, "-crf", str(o.crf_final),
            "-pix_fmt", "yuv420p",
            *_thread_args(o.threads),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            "-t", f"{timeline.total_seconds:.3f}", str(output),
        ]
        ffmpeg.run(args, cwd=str(work))

        thumb_note = ""
        if o.thumbnail:
            log("썸네일 만드는 중")
            thumb = make_thumbnail(scenes, output, o)
            thumb_note = f", 썸네일: {thumb.name}"

        total = ffmpeg.duration(str(output))
        log(f"완료: {output} ({total:.1f}초), 자막 파일: {srt.name}{thumb_note}")
        warning = length_warning(total)
        if warning:
            log(warning)
        return output
    finally:
        if o.keep_temp:
            log(f"임시 파일 보존: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
