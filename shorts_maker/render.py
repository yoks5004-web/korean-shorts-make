"""장면별 영상 생성 → 이어 붙이기 → 자막·배경음악 입혀 MP4 출력."""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import ffmpeg, subtitles, tts
from .script import Scene

FPS = 30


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
    bgm: str | None = None
    bgm_volume: float = 0.12
    keep_temp: bool = False


def _encode_args() -> list[str]:
    return [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-ar", str(tts.SAMPLE_RATE), "-ac", "2",
    ]


def _render_scene(scene: Scene, audio: Path, seconds: float, out: Path, o: Options) -> None:
    w, h = o.width, o.height
    frames = max(1, round(seconds * FPS))
    fit = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"

    if scene.media_type == "image":
        # 천천히 확대되는 효과(켄 번즈). 떨림을 줄이려고 2배 해상도에서 확대합니다.
        vf = (
            f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
            f"zoompan=z='min(zoom+0.0006,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d={frames}:s={w}x{h}:fps={FPS},setsar=1"
        )
        inputs = ["-i", scene.media]
    elif scene.media_type == "video":
        vf = f"{fit},fps={FPS}"
        inputs = ["-stream_loop", "-1", "-i", scene.media]
    else:
        vf = "setsar=1"
        inputs = ["-f", "lavfi", "-i", f"color=c={scene.media}:s={w}x{h}:r={FPS}"]

    ffmpeg.run([
        *inputs, "-i", str(audio),
        "-map", "0:v", "-map", "1:a",
        "-vf", vf, "-af", "apad",
        "-frames:v", str(frames), "-t", f"{seconds:.3f}",
        *_encode_args(), str(out),
    ])


def make_video(scenes: list[Scene], output: str | Path, o: Options | None = None,
               log=print) -> Path:
    o = o or Options()
    ffmpeg.require_ffmpeg()
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    work = Path(tempfile.mkdtemp(prefix="shorts_"))
    try:
        cues: list[subtitles.Cue] = []
        clips: list[Path] = []
        t = 0.0
        for i, scene in enumerate(scenes, 1):
            log(f"[{i}/{len(scenes)}] 음성 생성: {scene.text[:30]}")
            wav = work / f"scene{i:03d}.wav"
            speech = tts.synthesize(scene.text, wav, o.tts_engine, o.voice, o.rate)
            seconds = speech + o.scene_padding

            log(f"[{i}/{len(scenes)}] 장면 렌더링 ({scene.media_type}, {seconds:.1f}초)")
            clip = work / f"scene{i:03d}.mp4"
            _render_scene(scene, wav, seconds, clip, o)
            clips.append(clip)

            cues += subtitles.make_cues(scene.text, t, speech, o.max_caption_chars)
            t += ffmpeg.duration(str(clip))

        log("장면 합치는 중")
        (work / "list.txt").write_text(
            "".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
        ffmpeg.run(["-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", "joined.mp4"],
                   cwd=str(work))

        log("자막 입히는 중")
        subtitles.write_ass(cues, work / "subs.ass", o.width, o.height, o.font, o.font_size)
        srt = output.with_suffix(".srt")
        subtitles.write_srt(cues, srt)

        sub_filter = "subtitles=subs.ass"
        if o.fonts_dir:
            sub_filter += f":fontsdir={ffmpeg.escape_filter_value(str(Path(o.fonts_dir).resolve()))}"

        args = ["-i", "joined.mp4"]
        if o.bgm:
            args += ["-stream_loop", "-1", "-i", str(Path(o.bgm).resolve())]
            graph = (
                f"[0:v]{sub_filter}[v];"
                f"[1:a]volume={o.bgm_volume}[b];"
                "[0:a][b]amix=inputs=2:duration=first:normalize=0[a]"
            )
            args += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]"]
        else:
            args += ["-vf", sub_filter, "-map", "0:v", "-map", "0:a"]
        args += [
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(output),
        ]
        ffmpeg.run(args, cwd=str(work))

        log(f"완료: {output} ({ffmpeg.duration(str(output)):.1f}초), 자막 파일: {srt}")
        if ffmpeg.duration(str(output)) > 60:
            log("주의: 60초를 넘으면 쇼츠로 분류되지 않을 수 있습니다.")
        return output
    finally:
        if o.keep_temp:
            log(f"임시 파일 보존: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
