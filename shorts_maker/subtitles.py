"""자동 자막: 대사를 짧은 조각으로 나누고 시간을 정합니다.

- 음성의 단어별 시간 정보가 있으면(edge TTS) 각 조각이 실제로 소리 나는 시각에 맞춥니다.
- 없으면(silent 등) 음성 길이를 글자 수 비율로 나눠 추정합니다.

결과는 영상에 입히는 ASS 파일과, 유튜브 업로드용 SRT 파일 두 가지입니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .align import WordTiming, char_times, normalize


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


def make_cues(text: str, start: float, speech_seconds: float, max_chars: int = 16,
              words: list[WordTiming] | None = None) -> list[Cue]:
    """장면 하나의 자막 조각들. start는 장면 시작 시각, words는 장면 안에서의 단어 시간."""
    chunks = split_text(text, max_chars)
    if not chunks:
        return []
    if words:
        starts = _timed_starts(text, chunks, speech_seconds, words)
    else:
        starts = _estimated_starts(chunks, speech_seconds)
    ends = starts[1:] + [speech_seconds]
    return [Cue(start + a, start + b, chunk) for chunk, a, b in zip(chunks, starts, ends)]


def _estimated_starts(chunks: list[str], speech_seconds: float) -> list[float]:
    total = sum(_weight(c) for c in chunks)
    starts, t = [], 0.0
    for chunk in chunks:
        starts.append(t)
        t += speech_seconds * _weight(chunk) / total
    return starts


def _timed_starts(text: str, chunks: list[str], speech_seconds: float,
                  words: list[WordTiming]) -> list[float]:
    times = char_times(text, words, speech_seconds)
    starts, idx = [], 0
    for i, chunk in enumerate(chunks):
        if i == 0:
            starts.append(0.0)  # 장면이 시작되면 첫 자막을 바로 보여 줍니다
        else:
            starts.append(times[idx] if idx < len(times) else speech_seconds)
        idx += len(normalize(chunk))
    for i in range(1, len(starts)):
        starts[i] = min(max(starts[i], starts[i - 1]), speech_seconds)
    return starts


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
