"""자막 싱크(단어 시간 맞추기) 테스트."""

import shutil
import subprocess
import sys
import types

import pytest

from shorts_maker.align import WordTiming, char_times, coverage
from shorts_maker.subtitles import make_cues


def words(*items):
    return [WordTiming(s, e, t) for s, e, t in items]


def test_cues_start_when_their_first_word_is_spoken():
    text = "여러분, 하루에 물을 얼마나 드시나요? 오늘은 물 마시기의 효과를 알려드릴게요."
    w = words(
        (0.10, 0.50, "여러분"), (0.70, 1.00, "하루에"), (1.05, 1.30, "물을"),
        (1.35, 1.70, "얼마나"), (1.75, 2.40, "드시나요"),
        (3.10, 3.40, "오늘은"), (3.45, 3.60, "물"), (3.65, 4.20, "마시기의"),
        (4.25, 4.70, "효과를"), (4.75, 5.60, "알려드릴게요"),
    )
    cues = make_cues(text, start=10.0, speech_seconds=6.0, max_chars=16, words=w)
    assert [c.text for c in cues] == ["여러분, 하루에 물을 얼마나", "드시나요?", "오늘은 물 마시기의 효과를", "알려드릴게요."]
    assert [round(c.start - 10.0, 2) for c in cues] == [0.0, 1.75, 3.10, 4.75]
    assert cues[-1].end == pytest.approx(16.0)
    assert all(a.end == pytest.approx(b.start) for a, b in zip(cues, cues[1:]))


def test_differs_from_simple_estimate_when_speech_has_a_long_pause():
    text = "첫 문장입니다. 긴 쉼 뒤의 두 번째 문장."
    w = words((0.0, 0.8, "첫"), (0.8, 1.2, "문장입니다"), (4.0, 4.2, "긴"), (4.2, 4.4, "쉼"),
              (4.4, 4.6, "뒤의"), (4.6, 4.8, "두"), (4.8, 5.0, "번째"), (5.0, 5.5, "문장"))
    timed = make_cues(text, 0.0, 6.0, 16, w)
    estimated = make_cues(text, 0.0, 6.0, 16)
    assert timed[1].start == pytest.approx(4.0)
    assert estimated[1].start < 3.0  # 글자 수 추정은 쉼을 모릅니다


def test_alignment_survives_mismatched_and_missing_words():
    # TTS가 숫자를 다르게 표기하거나 단어를 빠뜨려도 뒤쪽 단어는 다시 맞춥니다.
    text = "사과 3개를 사고 바나나도 샀어요"
    w = words((0.0, 0.4, "사과"), (0.5, 0.9, "세개를"), (1.0, 1.3, "사고"), (2.0, 2.6, "샀어요"))
    times = char_times(text, w, total=3.0)
    assert len(times) == len("사과3개를사고바나나도샀어요")
    assert times[0] == pytest.approx(0.0)
    assert times[5] == pytest.approx(1.0)              # '사고'
    assert times[-3] == pytest.approx(2.0)             # '샀어요'
    assert times == sorted(times)                       # 시간은 뒤로 가지 않음
    assert coverage(text, w) == pytest.approx(7 / 14)  # 사과·사고·샀어요만 일치


def test_punctuation_split_by_tts_is_ignored():
    text = "정말요? 네, 맞아요!"
    w = words((0.0, 0.5, "정말요"), (0.5, 0.5, "?"), (1.0, 1.2, "네"), (1.2, 1.2, ","), (1.3, 1.8, "맞아요"))
    assert coverage(text, w) == 1.0
    cues = make_cues(text, 0.0, 2.0, 4, w)
    assert [c.text for c in cues] == ["정말요?", "네,", "맞아요!"]
    assert [c.start for c in cues] == [0.0, 1.0, 1.3]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 필요")
def test_edge_engine_collects_word_timings(tmp_path, monkeypatch):
    """edge-tts 대신 가짜 모듈을 넣어, 오디오 저장과 단어 시간 변환을 확인합니다."""
    mp3 = tmp_path / "tone.mp3"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=d=1.5",
                    "-c:a", "libmp3lame", str(mp3)], check=True)
    audio = mp3.read_bytes()
    seen = {}

    class FakeCommunicate:
        def __init__(self, text, voice, rate="+0%", boundary="SentenceBoundary"):
            seen.update(voice=voice, rate=rate, boundary=boundary)

        async def stream(self):
            yield {"type": "WordBoundary", "offset": 1_000_000, "duration": 4_000_000, "text": "안녕하세요"}
            yield {"type": "audio", "data": audio[: len(audio) // 2]}
            yield {"type": "WordBoundary", "offset": 6_000_000, "duration": 5_000_000, "text": "여러분"}
            yield {"type": "audio", "data": audio[len(audio) // 2:]}

    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=FakeCommunicate))
    from shorts_maker import tts

    speech = tts.synthesize("안녕하세요 여러분", tmp_path / "v.wav", "edge", "injoon", "+10%")
    assert seen == {"voice": "ko-KR-InJoonNeural", "rate": "+10%", "boundary": "WordBoundary"}
    assert speech.duration == pytest.approx(1.5, abs=0.1)
    assert [(w.text, w.start, w.end) for w in speech.words] == [
        ("안녕하세요", pytest.approx(0.1), pytest.approx(0.5)),
        ("여러분", pytest.approx(0.6), pytest.approx(1.1)),
    ]
    assert not (tmp_path / "v.mp3").exists()
