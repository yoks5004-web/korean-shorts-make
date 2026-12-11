"""썸네일 자동 생성 테스트."""

import shutil
import subprocess
from pathlib import Path

import pytest

from shorts_maker.render import Options, make_thumbnail
from shorts_maker.script import parse_script
from shorts_maker.thumbnail import MAX_AUTO_CHARS, pick_scene, pick_text, thumbnail_path

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def test_thumbnail_marker_goes_to_its_scene_or_the_next_one():
    scenes = parse_script("첫 장면\n\n[thumbnail: 문구]\n\n둘째 장면\n\n셋째 장면")
    assert [s.thumbnail for s in scenes] == [None, "문구", None]
    assert pick_scene(scenes).text == "둘째 장면"


def test_text_priority_custom_then_marker_then_title_then_first_sentence():
    marked = parse_script("[title: 제목]\n첫 장면\n\n[thumbnail: 썸네일 문구]\n둘째")
    assert pick_text(marked, "직접 쓴 문구") == "직접 쓴 문구"
    assert pick_text(marked) == "썸네일 문구"
    assert pick_text(parse_script("[title: 제목 | 둘째 줄]\n첫 장면. 다음 문장.")) == "제목|둘째 줄"
    assert pick_text(parse_script("[thumbnail:]\n*첫* 문장입니다. 다음 문장.")) == "*첫* 문장입니다."


def test_long_first_sentence_is_shortened_without_breaking_emphasis():
    text = pick_text(parse_script("오늘은 *물 마시기의 놀라운 효과를 아주 자세하고 친절하게 하나하나 알려드릴게요*."))
    assert text.endswith("…")
    assert len(text.replace("*", "").rstrip("…")) <= MAX_AUTO_CHARS
    assert text.count("*") % 2 == 0


def test_thumbnail_path_sits_next_to_video():
    assert thumbnail_path("out/영상.mp4") == Path("out/영상_thumbnail.jpg")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 필요")
@pytest.mark.parametrize("script", [
    "[image: assets/sample.jpg]\n[thumbnail: 사진 *배경*]\n대사",
    "[video: assets/sample.mp4]\n[thumbnail: 영상 배경]\n대사",
    "[color: #0f3d3e]\n색 배경 대사입니다.",
])
def test_makes_vertical_jpg_for_each_background(tmp_path, script):
    scenes = parse_script(script, EXAMPLES)
    out = make_thumbnail(scenes, tmp_path / "v.mp4", Options())
    assert out == tmp_path / "v_thumbnail.jpg"
    size = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height",
                           "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.strip()
    assert size == "1080,1920"


def test_unclosed_emphasis_in_custom_text_is_reported(tmp_path):
    with pytest.raises(ValueError):
        make_thumbnail(parse_script("대사"), tmp_path / "v.mp4", Options(thumbnail_text="*안 닫힘"))
