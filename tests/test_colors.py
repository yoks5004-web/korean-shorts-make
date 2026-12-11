"""자막 강조 색 테스트."""

from pathlib import Path

import pytest

from shorts_maker.align import WordTiming
from shorts_maker.script import ScriptError, parse_script
from shorts_maker.subtitles import (
    CaptionStyle, ass_events, check_color, make_cues, parse_emphasis, write_ass, write_srt,
)

YELLOW = "{\\c&H00D4FF&}"  # #FFD400 → ASS는 BGR 순서


def test_script_keeps_emphasis_for_captions_but_not_for_voice():
    scenes = parse_script("오늘은 *물 마시기*의 효과를 알려드릴게요.")
    assert scenes[0].text == "오늘은 물 마시기의 효과를 알려드릴게요."
    assert scenes[0].caption == "오늘은 *물 마시기*의 효과를 알려드릴게요."


def test_unclosed_emphasis_is_reported():
    with pytest.raises(ScriptError, match="닫히지"):
        parse_script("오늘은 *물 마시기의 효과")


def test_parse_emphasis_handles_partial_words_and_multiple_words():
    assert parse_emphasis("*물 마시기*의 효과") == [
        [("물", True)], [("마시기", True), ("의", False)], [("효과", False)],
    ]


def test_emphasis_colors_only_marked_part_and_srt_is_plain(tmp_path):
    cues = make_cues("오늘은 *물 마시기*의 효과", 0.0, 2.0, max_chars=30)
    assert [c.text for c in cues] == ["오늘은 물 마시기의 효과"]
    (_, _, text), = ass_events(cues[0], CaptionStyle())
    assert text == f"오늘은 {YELLOW}물{{\\r}} {YELLOW}마시기{{\\r}}의 효과"

    srt = tmp_path / "a.srt"
    write_srt(cues, srt)
    assert "*" not in srt.read_text(encoding="utf-8")
    assert "\\c" not in srt.read_text(encoding="utf-8")


def test_emphasis_continues_across_caption_chunks():
    cues = make_cues("*아주 긴 강조 문장이 다음 자막까지 이어집니다* 끝", 0.0, 4.0, max_chars=10)
    assert len(cues) > 1
    assert all(seg[1] for seg in cues[1].words[0].segments)
    assert cues[-1].words[-1].segments == [("끝", False)]


def test_active_word_events_follow_word_timings():
    w = [WordTiming(0.2, 0.5, "하나"), WordTiming(0.6, 0.9, "둘"), WordTiming(1.0, 1.4, "셋")]
    cue, = make_cues("하나 *둘* 셋", 0.0, 2.0, max_chars=30, words=w)
    style = CaptionStyle(highlight_color="#FF0000", active_color="#00FF00")
    events = ass_events(cue, style)
    green, red = "{\\c&H00FF00&}", "{\\c&H0000FF&}"
    assert [(a, b) for a, b, _ in events] == [(0.0, 0.6), (0.6, 1.0), (1.0, 2.0)]
    assert events[0][2] == f"{green}하나{{\\r}} {red}둘{{\\r}} 셋"      # 첫 단어는 장면 시작부터
    assert events[1][2] == f"하나 {green}둘{{\\r}} 셋"                   # 말하는 단어가 강조보다 우선
    assert events[2][2] == f"하나 {red}둘{{\\r}} {green}셋{{\\r}}"


def test_without_active_color_one_event_per_cue(tmp_path):
    cues = make_cues("하나 둘 셋. 넷 다섯", 1.0, 3.0, max_chars=30)
    path = tmp_path / "s.ass"
    write_ass(cues, path, 1080, 1920, CaptionStyle(text_color="#112233"))
    body = path.read_text(encoding="utf-8")
    assert body.count("Dialogue:") == len(cues) == 2
    assert "&H00332211" in body  # 기본 글자 색도 BGR로


@pytest.mark.parametrize("value, ok", [("#ffd400", "#FFD400"), ("FFD400", "#FFD400")])
def test_check_color_accepts_hex(value, ok):
    assert check_color(value) == ok


@pytest.mark.parametrize("value", ["yellow", "#FFF", "#GGGGGG"])
def test_check_color_rejects_other_formats(value):
    with pytest.raises(ValueError):
        check_color(value)
