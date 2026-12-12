"""이미지 검색(가짜 서비스), 대체 이미지, 배경음악, 사진 움직임, 길이 맞추기 테스트."""

import io
import shutil

import pytest
from PIL import Image

from shorts_maker import bgm, images
from shorts_maker.render import MOTIONS, motion_filter, plan_rate

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 필요")


def _jpeg(w=800, h=1200) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (10, 120, 200)).save(buf, "JPEG")
    return buf.getvalue()


class FakeResponse:
    def __init__(self, data: bytes, ctype="image/jpeg"):
        self.data, self.headers = data, {"Content-Type": ctype}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        yield self.data


class FakeSession:
    def __init__(self, data):
        self.data, self.urls = data, []

    def get(self, url, **kw):
        self.urls.append(url)
        return FakeResponse(self.data)


def test_finder_downloads_first_good_candidate_and_avoids_reuse(tmp_path):
    calls = []

    def provider(session, query):
        calls.append(query)
        return [images.Candidate("http://x/a.jpg", "openverse", "작가", "CC BY 4.0", "http://p", 800, 1200),
                images.Candidate("http://x/b.jpg", "openverse", "작가2", "CC0", "http://p2", 1000, 1000)]

    finder = images.ImageFinder(session=FakeSession(_jpeg()), providers=[("fake", provider)])
    r1 = finder.find(["바다"], tmp_path / "1.jpg", lambda k: ["ocean", k])
    r2 = finder.find(["바다"], tmp_path / "2.jpg", lambda k: ["ocean", k])
    assert not r1.is_fallback and r1.candidate.url == "http://x/a.jpg"
    assert r2.candidate.url == "http://x/b.jpg"          # 같은 사진은 다시 쓰지 않음
    assert calls == ["ocean"]                             # 같은 검색은 한 번만
    assert "작가" in images.credits_text([r1, r2])
    with Image.open(r1.path) as im:
        assert im.format == "JPEG"


def test_finder_falls_back_when_search_fails(tmp_path):
    def broken(session, query):
        raise ConnectionError("network down")

    finder = images.ImageFinder(session=FakeSession(b""), providers=[("broken", broken)])
    r = finder.find(["바다"], tmp_path / "x.jpg", lambda k: [k])
    assert r.is_fallback and r.path.is_file()
    with Image.open(r.path) as im:
        assert im.size == (1080, 1920)


def test_finder_rejects_non_images(tmp_path):
    def provider(session, query):
        return [images.Candidate("http://x/bad", "fake", width=900, height=1600)]

    finder = images.ImageFinder(session=FakeSession(b"<html>not image</html>"), providers=[("f", provider)])
    assert finder.find(["고양이"], tmp_path / "c.jpg", lambda k: [k]).is_fallback


def test_disabled_finder_makes_fallback(tmp_path):
    r = images.ImageFinder(enabled=False, providers=[]).find([], tmp_path / "d.jpg", lambda k: [k])
    assert r.is_fallback and r.path.is_file()


def test_save_image_bytes_validates(tmp_path):
    with pytest.raises(ValueError):
        images.save_image_bytes(b"nope", tmp_path / "a.jpg")
    assert images.save_image_bytes(_jpeg(4000, 3000), tmp_path / "b.jpg").is_file()
    with Image.open(tmp_path / "b.jpg") as im:
        assert max(im.size) <= images.MAX_SIDE


def test_note_freq():
    assert bgm.note_freq("A4") == pytest.approx(440.0)
    assert bgm.note_freq("C4") == pytest.approx(261.63, abs=0.01)
    assert bgm.note_freq("G#3") == pytest.approx(207.65, abs=0.01)


@needs_ffmpeg
def test_make_bgm(tmp_path):
    from shorts_maker import ffmpeg
    out = bgm.make_bgm("bright", tmp_path / "b.m4a")
    assert ffmpeg.duration(str(out)) > 10
    with pytest.raises(ValueError):
        bgm.make_bgm("unknown", tmp_path / "u.m4a")


def test_motion_filters():
    for m in MOTIONS:
        f = motion_filter(m, 90, 1080, 1920)
        assert f.startswith("zoompan=") and "d=90" in f
    with pytest.raises(ValueError):
        motion_filter("spin", 90, 1080, 1920)


def test_plan_rate():
    assert plan_rate(0, 60, 40) == 50             # 너무 길면 최대 속도
    assert plan_rate(0, 44, 40) == 10
    assert plan_rate(10, 40, 44) == 0
    assert plan_rate(0, 20, 40) == -20            # 너무 짧으면 최저 속도
