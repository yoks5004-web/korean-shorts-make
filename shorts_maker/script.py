"""대본 파일 파싱.

대본 형식 (빈 줄로 장면을 구분):

    # '#'으로 시작하는 줄은 주석
    [image: assets/cat.jpg]
    첫 번째 장면에서 읽을 대사입니다.

    [video: assets/street.mp4]
    두 번째 장면 대사입니다.

    세 번째 장면은 배경 지정이 없으면 단색 배경을 씁니다.

미디어 경로는 대본 파일이 있는 폴더 기준 상대 경로입니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_DIRECTIVE = re.compile(r"^\[(image|video|color)\s*:\s*(.+?)\s*\]$", re.IGNORECASE)


@dataclass
class Scene:
    text: str
    media_type: str = "color"  # image | video | color
    media: str = "#1e1e2e"  # 파일 경로 또는 색상


class ScriptError(ValueError):
    pass


def parse_script(source: str, base_dir: Path | None = None) -> list[Scene]:
    base_dir = base_dir or Path.cwd()
    scenes: list[Scene] = []
    blocks = re.split(r"\n\s*\n", source.replace("\r\n", "\n"))
    for block in blocks:
        media_type, media = "color", "#1e1e2e"
        lines: list[str] = []
        for raw in block.split("\n"):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            m = _DIRECTIVE.match(line)
            if m:
                media_type, media = m.group(1).lower(), m.group(2)
                if media_type in ("image", "video"):
                    path = (base_dir / media).resolve()
                    if not path.is_file():
                        raise ScriptError(f"미디어 파일을 찾을 수 없습니다: {media}")
                    media = str(path)
                continue
            lines.append(line)
        text = " ".join(lines).strip()
        if text:
            scenes.append(Scene(text=text, media_type=media_type, media=media))
        elif media_type != "color" or lines:
            raise ScriptError(f"대사가 없는 장면이 있습니다: [{media_type}: {media}]")
    if not scenes:
        raise ScriptError("대본에 장면이 없습니다.")
    return scenes


def load_script(path: str | Path) -> list[Scene]:
    path = Path(path)
    return parse_script(path.read_text(encoding="utf-8"), base_dir=path.parent)
