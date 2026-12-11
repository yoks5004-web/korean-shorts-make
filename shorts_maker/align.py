"""음성의 단어별 시간 정보를 대본 글자에 맞춰 붙입니다.

TTS가 알려 주는 단어 경계는 대본의 띄어쓰기와 다르게 나뉘거나(문장부호 분리 등),
일부가 빠질 수 있습니다. 그래서 공백·문장부호를 뺀 '글자' 단위로 맞춘 뒤,
맞추지 못한 글자는 앞뒤 시간 사이에서 보간합니다.
"""

from __future__ import annotations

from dataclasses import dataclass

SEARCH_WINDOW = 12  # 단어를 찾을 때 현재 위치에서 앞으로 더 살펴볼 글자 수


@dataclass
class WordTiming:
    start: float  # 초
    end: float
    text: str


def normalize(text: str) -> str:
    """공백·문장부호를 빼고 글자(한글·영문·숫자)만 남깁니다."""
    return "".join(ch.lower() for ch in text if ch.isalnum())


def char_times(text: str, words: list[WordTiming], total: float) -> list[float]:
    """대본(정규화된 글자)의 각 글자가 소리 나기 시작하는 시각을 돌려줍니다."""
    target = normalize(text)
    times: list[float | None] = [None] * len(target)
    pos = 0
    for word in words:
        w = normalize(word.text)
        if not w:
            continue
        idx = target.find(w, pos, pos + len(w) + SEARCH_WINDOW)
        if idx < 0:
            continue
        span = max(0.0, word.end - word.start)
        for k in range(len(w)):
            times[idx + k] = word.start + span * k / len(w)
        pos = idx + len(w)

    # 맞추지 못한 글자는 앞뒤로 알려진 시각 사이를 글자 수 비율로 채웁니다.
    anchors = [(-1, 0.0)] + [(i, t) for i, t in enumerate(times) if t is not None] + [(len(target), total)]
    filled = [0.0] * len(target)
    for (i0, t0), (i1, t1) in zip(anchors, anchors[1:]):
        for i in range(i0 + 1, i1):
            filled[i] = t0 + (t1 - t0) * (i - i0) / (i1 - i0)
        if 0 <= i1 < len(target):
            filled[i1] = t1
    # 시간은 뒤로 가지 않아야 합니다.
    for i in range(1, len(filled)):
        filled[i] = max(filled[i], filled[i - 1])
    return filled


def coverage(text: str, words: list[WordTiming]) -> float:
    """대본 글자 중 음성 단어와 맞춘 비율 (0~1). 진단용."""
    target = normalize(text)
    if not target:
        return 0.0
    matched, pos = 0, 0
    for word in words:
        w = normalize(word.text)
        idx = target.find(w, pos, pos + len(w) + SEARCH_WINDOW) if w else -1
        if idx >= 0:
            matched += len(w)
            pos = idx + len(w)
    return matched / len(target)
