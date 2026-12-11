"""대사 → 음성 파일(WAV).

- edge: Microsoft Edge 온라인 TTS (무료, 인터넷 필요). 기본값.
- silent: 무음. 대사 길이로 시간을 추정합니다. 음성 없이 화면/자막만 확인할 때 사용.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from . import ffmpeg

KOREAN_VOICES = {
    "sunhi": "ko-KR-SunHiNeural",    # 여성
    "injoon": "ko-KR-InJoonNeural",  # 남성
    "hyunsu": "ko-KR-HyunsuMultilingualNeural",  # 남성
}

SAMPLE_RATE = 44100
SECONDS_PER_CHAR = 0.17  # silent 모드에서 한 글자당 추정 시간


def _to_wav(src: Path, dst: Path) -> None:
    ffmpeg.run(["-i", str(src), "-ar", str(SAMPLE_RATE), "-ac", "2", str(dst)])


def _edge(text: str, out_wav: Path, voice: str, rate: str) -> None:
    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError("edge-tts가 없습니다. `pip install -r requirements.txt`를 실행하세요.") from exc

    mp3 = out_wav.with_suffix(".mp3")
    communicate = edge_tts.Communicate(text, KOREAN_VOICES.get(voice, voice), rate=rate)
    try:
        asyncio.run(communicate.save(str(mp3)))
    except Exception as exc:  # 네트워크 오류 등
        raise RuntimeError(
            f"edge TTS 음성 생성 실패: {exc}\n인터넷 연결을 확인하거나 --tts silent 로 실행해 보세요."
        ) from exc
    _to_wav(mp3, out_wav)
    mp3.unlink(missing_ok=True)


def _silent(text: str, out_wav: Path) -> None:
    chars = len(text.replace(" ", ""))
    seconds = max(1.5, chars * SECONDS_PER_CHAR)
    ffmpeg.run([
        "-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
        "-t", f"{seconds:.2f}", str(out_wav),
    ])


def synthesize(text: str, out_wav: Path, engine: str = "edge",
               voice: str = "sunhi", rate: str = "+0%") -> float:
    """음성을 만들고 길이(초)를 돌려줍니다."""
    if engine == "edge":
        _edge(text, out_wav, voice, rate)
    elif engine == "silent":
        _silent(text, out_wav)
    else:
        raise ValueError(f"알 수 없는 TTS 엔진: {engine}")
    return ffmpeg.duration(str(out_wav))
