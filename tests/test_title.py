"""상단 제목 고정 문구 테스트."""

import pytest

from shorts_maker.script import ScriptError, parse_script
from shorts_maker.subtitles import CaptionStyle, title_ass_text, title_spans, write_ass


def test_title_directive_applies_from_its_scene_until_changed():
    scenes = parse_script(
        "[title: 물 마시기 | 효과 3가지]\n\n"
        "첫 장면\n\n"
        "둘째 장면\n\n"
        "[title: 두 번째 제목]\n셋째 장면\n\n"
        "[title:]\n넷째 장면"
    )
    assert [s.title for s in scenes] == ["물 마시기|효과 3가지", "물 마시기|효과 3가지", "두 번째 제목", None]


def test_initial_title_is_used_until_script_overrides_it():
    scenes = parse_script("첫 장면\n\n[title: 바뀐 제목]\n둘째 장면", title="처음 제목")
    assert [s.title for s in scenes] == ["처음 제목", "바뀐 제목"]


def test_unclosed_title_emphasis_is_reported():
    with pytest.raises(ScriptError, match="제목"):
        parse_script("[title: *강조 안 닫힘]\n대사")


def test_media_directive_without_value_is_reported():
    with pytest.raises(ScriptError):
        parse_script("[image: ]\n대사")


def test_title_text_breaks_lines_and_colors_emphasis():
    text = title_ass_text("하루 물 *2L*의|놀라운 효과", CaptionStyle(highlight_color="#FF0000"))
    assert text == "하루 물 {\\c&H0000FF&}2L{\\r}의\\N놀라운 효과"


def test_title_text_escapes_ass_braces():
    assert title_ass_text("{위험}", CaptionStyle()) == "(위험)"


def test_title_spans_merge_same_title_and_skip_hidden():
    spans = title_spans(["A", "A", None, "B", "B"], [0.0, 2.0, 4.0, 6.0, 8.0], 10.0)
    assert spans == [(0.0, 4.0, "A"), (6.0, 10.0, "B")]


def test_title_events_and_band_written(tmp_path):
    path = tmp_path / "s.ass"
    write_ass([], path, 1080, 1920, CaptionStyle(title_box=True, title_size=110),
              [(0.0, 5.0, "제목|둘째 줄")])
    body = path.read_text(encoding="utf-8")
    fields = next(line for line in body.splitlines() if line.startswith("Style: Title")).split(",")
    assert fields[2] == "110"
    assert fields[18] == "8"            # 위쪽 가운데
    assert "Dialogue: 1,0:00:00.00,0:00:05.00,Title,,0,0,0,,제목\\N둘째 줄" in body
    band = next(line for line in body.splitlines() if ",Band," in line)
    # 화면 너비 전체, 두 줄 높이만큼의 사각형 (위 여백 172 - 50 ~ 172 + 2*110*1.25 + 50)
    assert band.endswith("m 0 122 l 1080 122 l 1080 497 l 0 497{\\p0}")


def test_no_band_without_title_box(tmp_path):
    path = tmp_path / "s.ass"
    write_ass([], path, 1080, 1920, CaptionStyle(), [(0.0, 5.0, "제목")])
    assert ",Band,,0" not in path.read_text(encoding="utf-8")
