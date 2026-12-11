"""자동 자막: 대사를 짧은 조각으로 나누고 시간을 정한 뒤, 색을 입혀 ASS/SRT로 씁니다.

시간
- 음성의 단어별 시간 정보가 있으면(edge TTS) 각 조각과 단어가 실제로 소리 나는 시각에 맞춥니다.
- 없으면(silent 등) 음성 길이를 글자 수 비율로 나눠 추정합니다.

색
- 대본에서 *별표*로 감싼 부분은 강조 색으로 표시합니다. (별표는 음성과 SRT에서 빠집니다)
- active_color를 정하면 지금 말하고 있는 단어를 그 색으로 표시합니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .align import WordTiming, char_times, normalize

EMPHASIS_MARK = "*"
_HEX_COLOR = re.compile(r"^#?([0-9a-fA-F]{6})$")


@dataclass
class CueWord:
    start: float                       # 이 단어가 소리 나기 시작하는 시각(초, 영상 기준)
    segments: list[tuple[str, bool]]   # (글자들, 강조 여부)

    @property
    def text(self) -> str:
        return "".join(s for s, _ in self.segments)


@dataclass
class Cue:
    start: float
    end: float
    text: str                                         # 별표를 뺀 자막 글
    words: list[CueWord] = field(default_factory=list)


@dataclass
class CaptionStyle:
    font: str = "Noto Sans CJK KR"
    font_size: int = 84
    text_color: str = "#FFFFFF"        # 기본 글자 색
    highlight_color: str = "#FFD400"   # *강조* 색
    active_color: str | None = None    # 말하는 단어 색 (None이면 사용 안 함)


# ---------- 대본 글 다루기 ----------

def strip_emphasis(text: str) -> str:
    return text.replace(EMPHASIS_MARK, "")


def parse_emphasis(text: str) -> list[list[tuple[str, bool]]]:
    """띄어쓰기 단위 단어마다 (글자들, 강조 여부) 조각 목록을 돌려줍니다."""
    words: list[list[tuple[str, bool]]] = []
    current: list[tuple[str, bool]] = []
    buf, emph = "", False

    def flush_segment():
        nonlocal buf
        if buf:
            current.append((buf, emph))
            buf = ""

    for ch in text:
        if ch == EMPHASIS_MARK:
            flush_segment()
            emph = not emph
        elif ch.isspace():
            flush_segment()
            if current:
                words.append(current)
                current = []
        else:
            buf += ch
    flush_segment()
    if current:
        words.append(current)
    return words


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


# ---------- 시간 정하기 ----------

def make_cues(text: str, start: float, speech_seconds: float, max_chars: int = 16,
              words: list[WordTiming] | None = None) -> list[Cue]:
    """장면 하나의 자막 조각들.

    text: 대본 대사 (*강조* 표시 포함 가능), start: 장면 시작 시각,
    words: 장면 안에서의 단어 시간 (없으면 글자 수로 추정)
    """
    tokens = parse_emphasis(text)
    plain_words = ["".join(s for s, _ in t) for t in tokens]
    plain = " ".join(plain_words)
    chunks = split_text(plain, max_chars)
    if not chunks:
        return []

    # 단어마다 소리 나기 시작하는 시각
    times = char_times(plain, words or [], speech_seconds)
    word_starts, idx = [], 0
    for w in plain_words:
        word_starts.append(times[idx] if idx < len(times) else speech_seconds)
        idx += len(normalize(w))
    word_starts[0] = 0.0  # 장면이 시작되면 첫 자막을 바로 보여 줍니다
    for i in range(1, len(word_starts)):
        word_starts[i] = min(max(word_starts[i], word_starts[i - 1]), speech_seconds)

    cues: list[Cue] = []
    k = 0
    for chunk in chunks:
        n = len(chunk.split())
        cue_words = [CueWord(start + word_starts[j], tokens[j]) for j in range(k, k + n)]
        cues.append(Cue(cue_words[0].start, 0.0, chunk, cue_words))
        k += n
    for a, b in zip(cues, cues[1:]):
        a.end = b.start
    cues[-1].end = start + speech_seconds
    return cues


# ---------- 파일 쓰기 ----------

def check_color(value: str) -> str:
    """'#RRGGBB' 형식인지 확인하고 대문자로 맞춰 돌려줍니다."""
    m = _HEX_COLOR.match(value.strip())
    if not m:
        raise ValueError(f"색은 #RRGGBB 형식으로 써 주세요: {value}")
    return "#" + m.group(1).upper()


def _bgr(value: str) -> str:
    rgb = check_color(value)[1:]
    return rgb[4:6] + rgb[2:4] + rgb[0:2]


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


def _escape(text: str) -> str:
    return text.replace("\\", "＼").replace("{", "(").replace("}", ")")


def _ass_text(cue: Cue, style: CaptionStyle, active: int | None = None) -> str:
    if not cue.words:
        return _escape(cue.text)
    out = []
    for j, word in enumerate(cue.words):
        parts = []
        for seg, emph in word.segments:
            color = style.active_color if j == active else (style.highlight_color if emph else None)
            seg = _escape(seg)
            parts.append(f"{{\\c&H{_bgr(color)}&}}{seg}{{\\r}}" if color else seg)
        out.append("".join(parts))
    return " ".join(out)


def ass_events(cue: Cue, style: CaptionStyle) -> list[tuple[float, float, str]]:
    """자막 조각 하나를 (시작, 끝, ASS 글) 이벤트들로 바꿉니다.

    말하는 단어 색을 쓰면 단어가 바뀔 때마다 이벤트를 나눠, 그 단어만 색을 바꿉니다.
    """
    if not (style.active_color and cue.words):
        return [(cue.start, cue.end, _ass_text(cue, style))]
    events = []
    if cue.words[0].start > cue.start:
        events.append((cue.start, cue.words[0].start, _ass_text(cue, style)))
    for j, word in enumerate(cue.words):
        end = cue.words[j + 1].start if j + 1 < len(cue.words) else cue.end
        if end > word.start:
            events.append((word.start, end, _ass_text(cue, style, active=j)))
    return events


def write_ass(cues: list[Cue], path: Path, width: int, height: int,
              style: CaptionStyle | None = None) -> None:
    style = style or CaptionStyle()
    margin_v = int(height * 0.25)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{style.font},{style.font_size},&H00{_bgr(style.text_color)},&H00{_bgr(style.text_color)},&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,6,2,2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [
        f"Dialogue: 0,{_ass_time(a)},{_ass_time(b)},Default,,0,0,0,,{text}"
        for cue in cues for a, b, text in ass_events(cue, style)
    ]
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def write_srt(cues: list[Cue], path: Path) -> None:
    blocks = [
        f"{i}\n{_srt_time(c.start)} --> {_srt_time(c.end)}\n{c.text}\n"
        for i, c in enumerate(cues, 1)
    ]
    path.write_text("\n".join(blocks), encoding="utf-8")
