"""자동 자막: 대사를 짧은 조각으로 나누고, 음성 길이에 비례해 시간을 배분합니다.

결과는 영상에 입히는 ASS 파일과, 유튜브 업로드용 SRT 파일 두 가지입니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Cue:
    start: float
    end: float
    text: str


def split_text(text: str, max_chars: int = 16) -> list[str]:
    """문장 단위로 나눈 뒤, 긴 문장은 띄어쓰기 기준으로 max_chars 이하로 자릅니다."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?。…~])\s+", text.strip()) if s.strip()]
    chunks: list[str] = []
    for sentence in sentences:
        current = ""
        for word in sentence.split():
            candidate = f"{current} {word}".strip()
            if current and len(candidate) > max_chars:
                chunks.append(current)
                current = word
            else:
                current = candidate
        if current:
            chunks.append(current)
    return chunks


def _weight(chunk: str) -> int:
    return max(1, len(re.sub(r"\s", "", chunk)))


def make_cues(text: str, start: float, speech_seconds: float, max_chars: int = 16) -> list[Cue]:
    chunks = split_text(text, max_chars)
    total = sum(_weight(c) for c in chunks)
    cues, t = [], start
    for chunk in chunks:
        length = speech_seconds * _weight(chunk) / total
        cues.append(Cue(t, t + length, chunk))
        t += length
    return cues


def _ass_time(t: float) -> str:
    cs = round(t * 100)
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _srt_time(t: float) -> str:
    ms = round(t * 1000)
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_ass(cues: list[Cue], path: Path, width: int, height: int,
              font: str = "Noto Sans CJK KR", font_size: int = 84) -> None:
    margin_v = int(height * 0.25)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,2,2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [
        f"Dialogue: 0,{_ass_time(c.start)},{_ass_time(c.end)},Default,,0,0,0,,"
        + c.text.replace("{", "(").replace("}", ")")
        for c in cues
    ]
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def write_srt(cues: list[Cue], path: Path) -> None:
    blocks = [
        f"{i}\n{_srt_time(c.start)} --> {_srt_time(c.end)}\n{c.text}\n"
        for i, c in enumerate(cues, 1)
    ]
    path.write_text("\n".join(blocks), encoding="utf-8")
