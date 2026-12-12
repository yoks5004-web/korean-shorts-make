"""대사 → 음성 파일(WAV).

- edge: Microsoft Edge 온라인 TTS (무료, 인터넷 필요). 기본값.
  단어별 시간 정보도 함께 받아 자막 싱크에 씁니다.
- silent: 무음. 대사 길이로 시간을 추정합니다. 음성 없이 화면/자막만 확인할 때 사용.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from . import ffmpeg
from .align import WordTiming

KOREAN_VOICES = {
    "sunhi": "ko-KR-SunHiNeural",    # 여성
    "injoon": "ko-KR-InJoonNeural",  # 남성
    "hyunsu": "ko-KR-HyunsuMultilingualNeural",  # 남성
}

SAMPLE_RATE = 44100
SECONDS_PER_CHAR = 0.17  # silent 모드에서 한 글자당 추정 시간
TICKS_PER_SECOND = 10_000_000  # edge TTS 시간 단위(100나노초)


@dataclass
class Speech:
    duration: float                                       # 음성 길이(초)
    words: list[WordTiming] = field(default_factory=list)  # 단어별 시간 (없으면 빈 목록)


def _to_wav(src: Path, dst: Path) -> None:
    ffmpeg.run(["-i", str(src), "-ar", str(SAMPLE_RATE), "-ac", "2", str(dst)])


def _edge(text: str, out_wav: Path, voice: str, rate: str) -> list[WordTiming]:
    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError("edge-tts가 없습니다. `pip install -r requirements.txt`를 실행하세요.") from exc

    voice_name = KOREAN_VOICES.get(voice, voice)
    try:
        communicate = edge_tts.Communicate(text, voice_name, rate=rate, boundary="WordBoundary")
    except TypeError:  # 예전 버전(boundary 인자 없음)은 기본으로 단어 경계를 보냅니다
        communicate = edge_tts.Communicate(text, voice_name, rate=rate)

    mp3 = out_wav.with_suffix(".mp3")
    words: list[WordTiming] = []

    async def receive() -> None:
        with open(mp3, "wb") as audio:
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    start = chunk["offset"] / TICKS_PER_SECOND
                    words.append(WordTiming(start, start + chunk["duration"] / TICKS_PER_SECOND,
                                            chunk["text"]))

    try:
        asyncio.run(receive())
    except Exception as exc:  # 네트워크 오류 등
        raise RuntimeError(
            f"edge TTS 음성 생성 실패: {exc}\n인터넷 연결을 확인하거나 --tts silent 로 실행해 보세요."
        ) from exc
    _to_wav(mp3, out_wav)
    mp3.unlink(missing_ok=True)
    return words


def rate_percent(rate: str) -> int:
    """'+15%' 같은 속도 문자열을 정수(15)로 바꿉니다."""
    try:
        return int(str(rate).strip().rstrip("%"))
    except ValueError as exc:
        raise ValueError(f"말하기 속도 형식이 잘못되었습니다: {rate} (예: +10%)") from exc


def format_rate(percent: int) -> str:
    return f"{percent:+d}%"


def _silent(text: str, out_wav: Path, rate: str = "+0%") -> None:
    chars = len(text.replace(" ", ""))
    seconds = max(1.5, chars * SECONDS_PER_CHAR / (1 + rate_percent(rate) / 100))
    ffmpeg.run([
        "-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
        "-t", f"{seconds:.2f}", str(out_wav),
    ])


def synthesize(text: str, out_wav: Path, engine: str = "edge",
               voice: str = "sunhi", rate: str = "+0%") -> Speech:
    """음성을 만들고 길이와 단어별 시간을 돌려줍니다."""
    if engine == "edge":
        words = _edge(text, out_wav, voice, rate)
    elif engine == "silent":
        _silent(text, out_wav, rate)
        words = []
    else:
        raise ValueError(f"알 수 없는 TTS 엔진: {engine}")
    return Speech(ffmpeg.duration(str(out_wav)), words)
