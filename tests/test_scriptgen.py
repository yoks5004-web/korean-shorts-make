"""주제 → 대본 자동 생성 테스트 (실제 Gemini 대신 가짜 응답 사용)."""

import json

import pytest

from shorts_maker import scriptgen
from shorts_maker.autoscene import plan_scenes
from shorts_maker.script import parse_script
from shorts_maker.scriptgen import ScriptGenError, generate_script

GOOD = {
    "title": "하루 물 8잔 | *꼭* 마셔야 할까?",
    "script": "장면 1: 하루 물 여덟 잔, 꼭 마셔야 할까요?\n\n\n"
              "음식에도 *수분*이 들어 있어요. (화면: 물컵)\n\n"
              "#해시태그\n목마를 때 *물 한 잔*부터 시작해 보세요.",
    "image_topic": "water glass",
}


class FakeResp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body, ensure_ascii=False)

    def json(self):
        return self._body


def ok_body(payload, fenced=False):
    text = json.dumps(payload, ensure_ascii=False)
    if fenced:
        text = f"```json\n{text}\n```"
    return {"candidates": [{"content": {"parts": [{"text": text}]}}]}


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, json=None, timeout=None, headers=None):
        self.calls.append((url, json, headers))
        return self.responses.pop(0)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)


def test_generates_clean_script():
    s = FakeSession([FakeResp(200, ok_body(GOOD, fenced=True))])
    r = generate_script("하루 물 8잔", 45, session=s)
    assert r.model == scriptgen.DEFAULT_MODELS[0]
    assert r.title == GOOD["title"]
    assert r.image_topic == "water glass"
    assert "장면 1" not in r.script and "(화면" not in r.script and "#해시태그" not in r.script
    assert r.script.count("\n\n") == 2 and "\n\n\n" not in r.script
    # 키는 주소가 아니라 헤더로 보냄, 프롬프트에 길이 안내 포함
    url, body, headers = s.calls[0]
    assert "test-key" not in url and headers["x-goog-api-key"] == "test-key"
    lo, hi = scriptgen.target_chars(45)
    assert f"{lo}~{hi}자" in body["contents"][0]["parts"][0]["text"]
    # 웹(자동 장면 나누기)과 PC(대본 파일) 양쪽에서 그대로 쓸 수 있어야 함
    assert plan_scenes(r.script, 45)
    scenes = parse_script(r.to_file_text("하루 물 8잔"))
    assert len(scenes) == 3 and scenes[0].title == "하루 물 8잔|*꼭* 마셔야 할까?"
    assert scenes[0].thumbnail == ""


def test_unbalanced_emphasis_removed():
    bad = dict(GOOD, script="이건 *강조가 안 닫혔어요.\n\n두 번째 *장면*이에요.", title="제목 *하나")
    r = generate_script("주제", 30, session=FakeSession([FakeResp(200, ok_body(bad))]))
    assert r.script.split("\n\n")[0] == "이건 강조가 안 닫혔어요."
    assert "*장면*" in r.script and r.title == "제목 하나"


def test_falls_back_to_next_model_on_quota():
    s = FakeSession([FakeResp(429, {"error": {"status": "RESOURCE_EXHAUSTED"}}),
                     FakeResp(200, ok_body(GOOD))])
    r = generate_script("주제", 45, session=s)
    assert r.model == scriptgen.DEFAULT_MODELS[1]
    assert scriptgen.DEFAULT_MODELS[1] in s.calls[1][0]


def test_quota_message_when_all_models_exhausted():
    s = FakeSession([FakeResp(429, {}), FakeResp(429, {})])
    with pytest.raises(ScriptGenError, match="한도"):
        generate_script("주제", 45, session=s)


def test_bad_key_message():
    s = FakeSession([FakeResp(400, {"error": {"details": [{"reason": "API_KEY_INVALID"}]}})])
    with pytest.raises(ScriptGenError, match="키가 올바르지"):
        generate_script("주제", 45, session=s)


def test_missing_key_and_bad_topic(monkeypatch):
    with pytest.raises(ScriptGenError, match="두 글자"):
        generate_script(" ", 45, session=FakeSession([]))
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ScriptGenError, match="aistudio"):
        generate_script("주제", 45, session=FakeSession([]))


def test_non_json_answer():
    body = {"candidates": [{"content": {"parts": [{"text": "죄송하지만 형식을 모르겠어요"}]}}]}
    with pytest.raises(ScriptGenError, match="형식"):
        generate_script("주제", 45, session=FakeSession([FakeResp(200, body)]))


def test_blocked_answer():
    body = {"promptFeedback": {"blockReason": "SAFETY"}}
    with pytest.raises(ScriptGenError, match="다른 표현"):
        generate_script("주제", 45, session=FakeSession([FakeResp(200, body)]))


def test_custom_model_env(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "my-model")
    s = FakeSession([FakeResp(200, ok_body(GOOD))])
    assert generate_script("주제", 45, session=s).model == "my-model"


def test_cli_writes_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(scriptgen.requests, "Session", lambda: FakeSession([FakeResp(200, ok_body(GOOD))]))
    out = tmp_path / "대본.txt"
    assert scriptgen.main(["물 8잔", "-o", str(out), "--duration", "30"]) == 0
    assert "[title: 하루 물 8잔" in out.read_text(encoding="utf-8")
    assert "python -m shorts_maker" in capsys.readouterr().out
