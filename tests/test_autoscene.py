"""자동 장면 분할·검색어 추출 테스트."""

from shorts_maker.autoscene import (clean_script, extract_keywords, plan_scenes, scene_count,
                                    search_queries, split_sentences, strip_josa)


def test_split_sentences_keeps_emphasis_together():
    text = "첫 문장입니다. *강조. 안에서는* 나누지 않아요! 마지막?"
    assert split_sentences(text) == ["첫 문장입니다.", "*강조. 안에서는* 나누지 않아요!", "마지막?"]


def test_clean_script_removes_comments_and_directives():
    text = "# 메모\n[image: a.jpg]\n대사입니다.\n\n둘째 문단."
    assert clean_script(text) == "대사입니다.\n\n둘째 문단."


def test_scene_count_scales_with_duration():
    assert scene_count(30, 20) == 5
    assert scene_count(60, 20) == 10
    assert scene_count(60, 3) == 3       # 문장보다 많이 나누지 않음
    assert scene_count(30, 1) == 1


def test_plan_scenes_respects_paragraphs_and_target():
    script = "\n\n".join(f"{i}번째 문단의 첫 문장입니다. 두 번째 문장도 있어요." for i in range(1, 7))
    short = plan_scenes(script, 30)
    long = plan_scenes(script, 60)
    assert 3 <= len(short) <= len(long) <= 12
    # 문단을 섞지 않음: 각 장면은 한 문단 안의 문장만 가짐
    for scene in long:
        assert scene.caption.count("번째 문단") <= 1
    joined = " ".join(s.caption for s in long)
    assert joined.replace(" ", "") == script.replace("\n", "").replace(" ", "")


def test_long_sentence_is_split():
    script = "아주 긴 문장인데, " * 12 + "끝입니다."
    scenes = plan_scenes(script, 45)
    assert len(scenes) >= 3
    assert all(s.text for s in scenes)


def test_keywords_prefer_known_and_emphasized_nouns():
    assert strip_josa("바다에서") == "바다"
    assert strip_josa("음식에도") == "음식"
    kws = extract_keywords("오늘은 *스마트폰*을 오래 보면 생기는 거북목 이야기를 해볼게요.")
    assert kws[0] == "스마트폰"
    assert "거북목" in kws
    assert "오늘" not in kws


def test_search_queries_include_english():
    assert search_queries("바다") == ["ocean", "바다"]
    assert search_queries("없는낱말") == ["없는낱말"]


def test_every_scene_gets_keywords():
    script = open("examples/water_8cups.txt", encoding="utf-8").read()
    scenes = plan_scenes(script, 45)
    assert scenes and all(s.keywords for s in scenes)
    assert "[" not in " ".join(s.caption for s in scenes)  # 지시문은 빠짐
