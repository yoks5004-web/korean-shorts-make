from pathlib import Path

import pytest

from shorts_maker.script import ScriptError, parse_script
from shorts_maker.subtitles import make_cues, split_text

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def test_parse_scenes_and_directives():
    src = "# 주석\n[image: assets/sample.jpg]\n첫 장면\n둘째 줄\n\n[color: red]\n두 번째\n\n세 번째"
    scenes = parse_script(src, EXAMPLES)
    assert [s.text for s in scenes] == ["첫 장면 둘째 줄", "두 번째", "세 번째"]
    assert scenes[0].media_type == "image" and scenes[0].media.endswith("sample.jpg")
    assert (scenes[1].media_type, scenes[1].media) == ("color", "red")
    assert scenes[2].media_type == "color"


def test_missing_media_raises():
    with pytest.raises(ScriptError):
        parse_script("[image: nope.jpg]\n대사", EXAMPLES)


def test_empty_script_raises():
    with pytest.raises(ScriptError):
        parse_script("# 주석만\n\n", EXAMPLES)


def test_split_text_respects_length_and_sentences():
    chunks = split_text("안녕하세요. 오늘은 물 마시기의 놀라운 효과를 알려드릴게요.", max_chars=12)
    assert chunks[0] == "안녕하세요."
    assert all(len(c) <= 12 for c in chunks)
    assert " ".join(chunks).replace(" ", "") == "안녕하세요.오늘은물마시기의놀라운효과를알려드릴게요."


def test_cues_cover_speech_time():
    cues = make_cues("하나 둘 셋. 넷 다섯 여섯 일곱 여덟 아홉 열.", start=2.0, speech_seconds=4.0, max_chars=8)
    assert cues[0].start == 2.0
    assert cues[-1].end == pytest.approx(6.0)
    assert all(a.end == pytest.approx(b.start) for a, b in zip(cues, cues[1:]))


def test_timeline_centers_transitions_on_scene_boundaries():
    from shorts_maker.render import FPS, plan_timeline

    tl = plan_timeline([2.0, 3.0, 1.5], 0.5)
    assert tl.scene_frames == [60, 90, 45]
    assert tl.transition_frames == 16  # 0.5초 → 짝수 프레임으로 맞춤
    assert tl.clip_frames == [68, 106, 53]
    assert tl.offsets == [52 / FPS, 142 / FPS]
    # xfade 결과 길이 = 클립 합 - 겹침 합 = 음성 전체 길이
    assert sum(tl.clip_frames) - tl.transition_frames * 2 == sum(tl.scene_frames)
    assert tl.total_seconds == 6.5


def test_timeline_limits_transition_for_short_scenes_and_single_scene():
    from shorts_maker.render import plan_timeline

    assert plan_timeline([0.4, 3.0], 1.0).transition_frames == 6  # 가장 짧은 장면 12프레임의 절반
    single = plan_timeline([2.0], 0.5)
    assert (single.transition_frames, single.clip_frames, single.offsets) == (0, [60], [])


def test_length_warning_uses_three_minute_shorts_limit():
    from shorts_maker.render import SHORTS_MAX_SECONDS, length_warning

    assert SHORTS_MAX_SECONDS == 180
    assert length_warning(60.4) is None      # 1분 넘어도 3분 안이면 경고 없음
    assert length_warning(180.0) is None
    assert "3분" in length_warning(181.0)
