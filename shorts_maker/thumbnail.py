"""썸네일 이미지 자동 생성.

배경: [thumbnail:]이 있는 장면(없으면 첫 장면)의 사진·영상 한 장면·배경색을 세로 화면에 맞춰
자르고, 글자가 잘 보이도록 살짝 어둡게 합니다.
문구: 직접 정한 문구 → [thumbnail: 문구] → 상단 제목 → 첫 문장 순서로 고릅니다.
'|'는 줄바꿈, *별표*는 강조 색입니다.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from . import ffmpeg, subtitles
from .script import Scene

MAX_AUTO_CHARS = 36  # 첫 문장을 문구로 쓸 때 최대 글자 수


def thumbnail_path(video_output: str | Path) -> Path:
    video_output = Path(video_output)
    return video_output.with_name(f"{video_output.stem}_thumbnail.jpg")


def pick_scene(scenes: list[Scene]) -> Scene:
    return next((s for s in scenes if s.thumbnail is not None), scenes[0])


def pick_text(scenes: list[Scene], text: str | None = None) -> str:
    """썸네일 문구를 고릅니다."""
    if text and text.strip():
        return text.strip()
    marked = pick_scene(scenes)
    if marked.thumbnail:
        return marked.thumbnail
    if marked.title:
        return marked.title
    first = re.split(r"(?<=[.!?。…~])\s+", marked.caption.strip())[0]
    if first.count("*") % 2:
        first = first.replace("*", "")
    if len(first.replace("*", "")) > MAX_AUTO_CHARS:
        words, cut = first.split(), ""
        for w in words:
            if len((cut + " " + w).replace("*", "").strip()) > MAX_AUTO_CHARS:
                break
            cut = f"{cut} {w}".strip()
        if cut.count("*") % 2:
            cut = cut.replace("*", "")
        first = (cut or first[:MAX_AUTO_CHARS]) + "…"
    return first


def _background(scene: Scene, out: Path, width: int, height: int) -> None:
    fit = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1"
    if scene.media_type == "image":
        ffmpeg.run(["-i", scene.media, "-vf", fit, "-frames:v", "1", str(out)])
    elif scene.media_type == "video":
        at = min(1.0, ffmpeg.duration(scene.media) / 2)
        ffmpeg.run(["-ss", f"{at:.2f}", "-i", scene.media, "-vf", fit, "-frames:v", "1", str(out)])
    else:
        ffmpeg.run(["-f", "lavfi", "-i", f"color=c={scene.media}:s={width}x{height}",
                    "-frames:v", "1", str(out)])


def _write_ass(text: str, path: Path, width: int, height: int,
               style: subtitles.CaptionStyle, size: int) -> None:
    color = f"&H00{subtitles._bgr(style.title_color)}"
    outline = max(6, size // 12)
    path.write_text(f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Thumb,{style.font},{size},{color},{color},&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,{outline},{outline // 2},5,80,80,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:10.00,Thumb,,0,0,0,,{subtitles.title_ass_text(text, style)}
""", encoding="utf-8")


def make_thumbnail(scenes: list[Scene], output: str | Path, style: subtitles.CaptionStyle,
                   width: int = 1080, height: int = 1920, text: str | None = None,
                   size: int = 140, fonts_dir: str | None = None) -> Path:
    """썸네일 JPG를 만들고 경로를 돌려줍니다."""
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    words = pick_text(scenes, text)
    if words.count("*") % 2:
        raise ValueError(f"썸네일 문구의 강조 표시(*)가 닫히지 않았습니다: {words}")
    work = Path(tempfile.mkdtemp(prefix="thumb_"))
    try:
        _background(pick_scene(scenes), work / "bg.png", width, height)
        _write_ass(words, work / "thumb.ass", width, height, style, size)
        sub = "subtitles=thumb.ass"
        if fonts_dir:
            sub += f":fontsdir={ffmpeg.escape_filter_value(str(Path(fonts_dir).resolve()))}"
        ffmpeg.run(["-i", "bg.png", "-vf", f"eq=brightness=-0.10:saturation=1.15,vignette=angle=PI/4,{sub}",
                    "-frames:v", "1", "-q:v", "2", str(output)], cwd=str(work))
        return output
    finally:
        shutil.rmtree(work, ignore_errors=True)
