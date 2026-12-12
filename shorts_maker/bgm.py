"""무료 배경음악: 저작권 걱정 없이 FFmpeg로 직접 합성하는 짧은 반복 음악.

외부에서 내려받지 않으므로 인터넷이 없어도 되고, 라이선스 문제도 없습니다.
영상 길이에 맞춰 렌더링 단계에서 반복 재생됩니다.
"""

from __future__ import annotations

from pathlib import Path

from . import ffmpeg

# 이름: (화면에 보일 한국어 이름, 코드 진행(음 이름 목록), 코드 하나 길이(초), 스타일)
MOODS: dict[str, tuple[str, list[list[str]], float, str]] = {
    "calm": ("잔잔한", [["C3", "E4", "G4", "B4"], ["A2", "C4", "E4", "G4"],
                       ["F2", "A3", "C4", "E4"], ["G2", "B3", "D4", "E4"]], 4.0, "pad"),
    "bright": ("밝은", [["C3", "C4", "E4", "G4"], ["G2", "B3", "D4", "G4"],
                       ["A2", "A3", "C4", "E4"], ["F2", "A3", "C4", "F4"]], 2.0, "pluck"),
    "tension": ("긴장감", [["A2", "A3", "C4", "E4"], ["F2", "F3", "A3", "C4"],
                          ["D2", "D3", "F3", "A3"], ["E2", "E3", "G#3", "B3"]], 3.0, "pulse"),
    "hopeful": ("희망찬", [["F2", "A3", "C4", "F4"], ["G2", "B3", "D4", "G4"],
                          ["E2", "G3", "B3", "E4"], ["A2", "C4", "E4", "A4"]], 3.0, "pad"),
}
LOOP_REPEATS = 2  # 코드 진행을 몇 번 반복한 길이로 만들지
SAMPLE_RATE = 44100

_NOTE_INDEX = {"C": -9, "D": -7, "E": -5, "F": -4, "G": -2, "A": 0, "B": 2}


def note_freq(note: str) -> float:
    """'A4' → 440.0, 'G#3' → 207.65"""
    name, octave = note[:-1], int(note[-1])
    semis = _NOTE_INDEX[name[0]] + (1 if name.endswith("#") else -1 if name.endswith("b") else 0)
    return 440.0 * 2 ** ((semis + (octave - 4) * 12) / 12)


def _select(values: list[str], index_expr: str) -> str:
    """index_expr 값에 따라 values 중 하나를 고르는 ffmpeg 식."""
    expr = values[-1]
    for i in range(len(values) - 2, -1, -1):
        expr = f"if(eq({index_expr},{i}),{values[i]},{expr})"
    return expr


def build_expression(mood: str) -> tuple[str, float]:
    """aevalsrc 식과 반복 길이(초)를 돌려줍니다."""
    if mood not in MOODS:
        raise ValueError(f"알 수 없는 배경음악 분위기: {mood}")
    _, chords, length, style = MOODS[mood]
    n = len(chords)
    k = f"mod(floor(t/{length}),{n})"          # 지금 코드 번호
    m = f"mod(t,{length})"                    # 코드 안에서 지난 시간
    freqs = [[f"{note_freq(note):.3f}" for note in chord] for chord in chords]
    f = [_select([c[j] for c in freqs], k) for j in range(4)]

    fade = 0.6 if style != "pluck" else 0.05
    env = f"min(1,{m}/{fade})*min(1,({length}-{m})/{fade})"
    bass = f"0.30*sin(2*PI*{f[0]}*t)"
    if style == "pad":
        pad = "+".join(f"0.16*(sin(2*PI*{f[j]}*t)+0.6*sin(2*PI*{f[j]}*1.003*t))" for j in (1, 2, 3))
        expr = f"({bass}+{pad})*{env}*0.55"
    elif style == "pluck":
        step = length / 8                                   # 8분음표 아르페지오
        idx = f"mod(floor({m}/{step}),3)+1"
        note = _select([f[1], f[2], f[3]], f"({idx})-1")
        pluck = f"0.45*sin(2*PI*{note}*t)*exp(-7*mod(t,{step}))"
        pad = "+".join(f"0.07*sin(2*PI*{f[j]}*t)" for j in (1, 2, 3))
        expr = f"({bass}*{env}+{pluck}+{pad})*0.6"
    else:  # pulse: 낮게 고동치는 긴장감
        beat = f"(0.55+0.45*cos(2*PI*2*t))"
        pad = "+".join(f"0.13*sin(2*PI*{f[j]}*t)" for j in (1, 2, 3))
        expr = f"({bass}*{beat}+{pad})*{env}*0.6"
    return expr, length * n * LOOP_REPEATS


def make_bgm(mood: str, dest: Path) -> Path:
    """분위기에 맞는 배경음악 파일(m4a)을 만듭니다. 이미 있으면 그대로 씁니다."""
    dest = Path(dest)
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    expr, seconds = build_expression(mood)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".tmp" + dest.suffix)
    ffmpeg.run([
        "-f", "lavfi", "-i", f"aevalsrc=exprs='{expr}':s={SAMPLE_RATE}:d={seconds}",
        "-af", "lowpass=f=3500,aecho=0.8:0.6:120:0.25,pan=stereo|c0=c0|c1=c0,"
               "alimiter=limit=0.8",
        "-c:a", "aac", "-b:a", "128k", str(tmp),
    ])
    tmp.replace(dest)
    return dest
