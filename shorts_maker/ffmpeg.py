"""ffmpeg / ffprobe 호출 도우미."""

from __future__ import annotations

import shutil
import subprocess


class FFmpegError(RuntimeError):
    pass


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise FFmpegError(f"{tool}이(가) 설치되어 있지 않습니다. https://ffmpeg.org 에서 설치하세요.")


def run(args: list[str], cwd: str | None = None) -> None:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if proc.returncode != 0:
        raise FFmpegError(f"ffmpeg 실패:\n{' '.join(cmd)}\n{proc.stderr.strip()}")


def duration(path: str) -> float:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True,
    )
    try:
        return float(proc.stdout.strip())
    except ValueError as exc:
        raise FFmpegError(f"길이를 읽을 수 없습니다: {path}\n{proc.stderr}") from exc


def escape_filter_value(value: str) -> str:
    """필터 옵션 값(경로 등)에 들어가는 특수문자를 이스케이프합니다."""
    for ch in ("\\", ":", "'", ",", "[", "]", ";"):
        value = value.replace(ch, "\\" + ch)
    return value
