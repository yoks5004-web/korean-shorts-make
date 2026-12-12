"""주제 한 줄로 쇼츠 대본을 만듭니다 (Google Gemini 무료 API).

무료 API 키 받기: https://aistudio.google.com/apikey (구글 계정만 있으면 카드 없이 발급)
키는 환경변수 GEMINI_API_KEY 에 넣습니다. 코드나 GitHub에 직접 적지 마세요.

명령줄로 대본 파일 만들기:
    python -m shorts_maker.scriptgen "하루 물 8잔, 꼭 마셔야 할까?" -o 대본.txt --duration 45

무료 한도(계정마다 다름, AI Studio의 rate limit 화면에서 확인)를 넘으면
다음 모델(가벼운 Flash-Lite)로 한 번 더 시도하고, 그래도 안 되면 잠시 뒤 다시 하라고 안내합니다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import requests

from .autoscene import CHARS_PER_SECOND

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# 앞 모델이 한도 초과·점검 중이면 다음 모델로 넘어갑니다. GEMINI_MODEL 로 바꿀 수 있습니다.
DEFAULT_MODELS = ("gemini-3.6-flash", "gemini-3.5-flash-lite")
MAX_TOPIC_CHARS = 100
TIMEOUT = 60

SYSTEM_PROMPT = """너는 한국어 유튜브 쇼츠 대본 작가다.
규칙:
- 시청자에게 말하듯 자연스러운 존댓말 구어체(~요, ~죠, ~습니다)로 쓴다.
- 첫 문장은 질문이나 놀라운 사실로 3초 안에 시선을 끈다.
- 문장은 짧게(한 문장 40자 이내). 숫자는 읽기 쉽게 한글로 쓴다(예: 여덟 잔, 이십 분).
- 장면은 4~7개, 장면 사이에는 빈 줄 하나. 한 장면은 1~2문장.
- 핵심 단어 2~4곳만 *별표*로 감싼다. 별표는 반드시 짝을 맞춘다.
- 마지막 장면은 짧은 행동 제안이나 구독 부탁으로 끝낸다.
- 확실하지 않은 사실, 의학적 단정, 특정 인물·상표 비방은 쓰지 않는다.
- 해시태그, 이모지, 장면 번호, 괄호 지시문, 영어 문장은 넣지 않는다.
반드시 아래 JSON 하나만 출력한다:
{"title": "화면 위쪽 제목 (20자 이내, 두 줄이면 | 로 나눔, *강조* 1곳 가능)",
 "script": "대본 본문 (장면 사이는 빈 줄)",
 "image_topic": "사진 검색용 짧은 영어 단어 1~2개"}"""


class ScriptGenError(RuntimeError):
    """사용자에게 그대로 보여 줄 한국어 오류."""


@dataclass
class GeneratedScript:
    title: str
    script: str
    image_topic: str
    model: str

    def to_file_text(self, topic: str) -> str:
        """PC 프로그램(GUI·명령줄)이 읽는 대본 파일 형식."""
        lines = [f"# 주제: {topic}", f"# 자동 생성: {self.model}", ""]
        if self.title:
            lines += [f"[title: {self.title}]", "[thumbnail:]"]
        lines.append(self.script)
        return "\n".join(lines).strip() + "\n"


def target_chars(duration: int) -> tuple[int, int]:
    """영상 길이에 맞는 대본 글자 수(띄어쓰기 제외) 범위."""
    mid = duration * CHARS_PER_SECOND
    return int(mid * 0.85), int(mid * 1.0)


def _chars(text: str) -> int:
    return len(re.sub(r"[\s*]", "", text))


def build_prompt(topic: str, duration: int) -> str:
    lo, hi = target_chars(duration)
    return (f"주제: {topic}\n"
            f"영상 길이: {duration}초\n"
            f"대본 본문은 띄어쓰기를 빼고 {lo}~{hi}자로 써라. 이 길이를 꼭 지켜라.")


def _parse_json(text: str) -> dict:
    text = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    if fence:
        text = fence.group(1)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise ScriptGenError("AI가 대본 형식을 지키지 않았습니다. 다시 눌러 주세요.") from None
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            raise ScriptGenError("AI가 대본 형식을 지키지 않았습니다. 다시 눌러 주세요.") from None
    if not isinstance(data, dict):
        raise ScriptGenError("AI가 대본 형식을 지키지 않았습니다. 다시 눌러 주세요.")
    return data


def _fix_emphasis(text: str) -> str:
    """짝이 안 맞는 *별표*는 모두 지워 영상 만들기가 실패하지 않게 합니다."""
    return text if text.count("*") % 2 == 0 else text.replace("*", "")


def clean_result(data: dict) -> tuple[str, str, str]:
    script = str(data.get("script") or "").replace("\r\n", "\n")
    # 장면 번호·괄호 지시문·해시태그 줄 정리, 빈 줄은 하나로
    out_lines = []
    for line in script.split("\n"):
        line = line.strip()
        line = re.sub(r"^(?:장면\s*\d+\s*[:.)]|\d+\s*[.)]|[-•])\s*", "", line)
        line = re.sub(r"\((?:[^()]*?(?:화면|장면|배경|효과음|음악|BGM)[^()]*?)\)", "", line).strip()
        if line.startswith("#"):
            continue
        out_lines.append(line)
    script = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()
    script = "\n\n".join(_fix_emphasis(p) for p in script.split("\n\n"))
    title = _fix_emphasis(" ".join(str(data.get("title") or "").split()))[:40].strip()
    image_topic = " ".join(str(data.get("image_topic") or "").split())[:40]
    if _chars(script) < 10:
        raise ScriptGenError("AI가 대본을 너무 짧게 만들었습니다. 주제를 조금 더 구체적으로 써서 다시 눌러 주세요.")
    return title, script, image_topic


def _models() -> list[str]:
    custom = os.environ.get("GEMINI_MODEL", "").strip()
    models = [m.strip() for m in custom.split(",") if m.strip()] if custom else list(DEFAULT_MODELS)
    return models


def _call(model: str, api_key: str, topic: str, duration: int, session) -> str:
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": build_prompt(topic, duration)}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.9},
    }
    resp = session.post(API_URL.format(model=model), json=body, timeout=TIMEOUT,
                        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"})
    if resp.status_code != 200:
        raise _HttpError(resp.status_code, resp.text[:300])
    data = resp.json()
    try:
        cand = data["candidates"][0]
        return "".join(p.get("text", "") for p in cand["content"]["parts"]
                       if not p.get("thought"))
    except (KeyError, IndexError, TypeError):
        reason = (data.get("promptFeedback") or {}).get("blockReason") or \
                 ((data.get("candidates") or [{}])[0].get("finishReason"))
        if reason:
            raise ScriptGenError("AI가 이 주제로는 대본을 쓰지 않았습니다. 다른 표현의 주제로 다시 시도해 주세요.") from None
        raise ScriptGenError("AI 응답을 읽지 못했습니다. 다시 눌러 주세요.") from None


class _HttpError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status


def generate_script(topic: str, duration: int = 45, api_key: str | None = None,
                    session=None) -> GeneratedScript:
    """주제로 대본을 만듭니다. 실패하면 한국어 설명이 담긴 ScriptGenError를 냅니다."""
    topic = " ".join((topic or "").split())
    if len(topic) < 2:
        raise ScriptGenError("주제를 두 글자 이상 입력해 주세요.")
    if len(topic) > MAX_TOPIC_CHARS:
        raise ScriptGenError(f"주제는 {MAX_TOPIC_CHARS}자 이내로 써 주세요.")
    api_key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
    if not api_key:
        raise ScriptGenError("Gemini API 키가 설정되지 않았습니다. "
                             "https://aistudio.google.com/apikey 에서 무료 키를 받아 "
                             "GEMINI_API_KEY 환경변수에 넣어 주세요.")
    session = session or requests.Session()
    last: Exception | None = None
    for model in _models():
        try:
            text = _call(model, api_key, topic, duration, session)
            title, script, image_topic = clean_result(_parse_json(text))
            return GeneratedScript(title=title, script=script, image_topic=image_topic, model=model)
        except _HttpError as exc:
            last = exc
            if exc.status in (401, 403) or (exc.status == 400 and "API_KEY" in str(exc).upper()):
                raise ScriptGenError("Gemini API 키가 올바르지 않습니다. 키를 다시 확인해 주세요.") from exc
            if exc.status in (404, 429, 500, 503, 504):
                continue  # 다음 모델로
            raise ScriptGenError(f"대본을 만들지 못했습니다 (오류 코드 {exc.status}). 잠시 뒤 다시 시도해 주세요.") from exc
        except requests.RequestException as exc:
            last = exc
            continue
    if isinstance(last, _HttpError) and last.status == 429:
        raise ScriptGenError("오늘(또는 지금 1분 동안) Gemini 무료 사용 한도를 다 썼습니다. "
                             "1분 뒤, 또는 하루 한도가 초기화되는 한국 시간 오후 5시(여름에는 4시) 이후에 다시 시도해 주세요.")
    if isinstance(last, requests.RequestException):
        raise ScriptGenError("Gemini 서버에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요.")
    raise ScriptGenError("Gemini가 지금 응답하지 않습니다. 잠시 뒤 다시 시도해 주세요.")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m shorts_maker.scriptgen",
                                description="주제 한 줄로 쇼츠 대본 파일을 만듭니다 (Gemini 무료 API).")
    p.add_argument("topic", help="영상 주제 (예: \"하루 물 8잔, 꼭 마셔야 할까?\")")
    p.add_argument("-o", "--output", help="저장할 대본 파일 (기본: 화면에만 출력)")
    p.add_argument("--duration", type=int, default=45, choices=[30, 45, 60], help="영상 길이(초)")
    a = p.parse_args(argv)
    try:
        result = generate_script(a.topic, a.duration)
    except ScriptGenError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    text = result.to_file_text(a.topic)
    if a.output:
        out = Path(a.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"대본 저장: {out}  (글자 수 {_chars(result.script)}자, 모델 {result.model})")
        print(f"영상 만들기: python -m shorts_maker {out} -o output/{out.stem}.mp4")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
