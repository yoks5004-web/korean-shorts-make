"""대본 파일 파싱.

대본 형식 (빈 줄로 장면을 구분):

    # '#'으로 시작하는 줄은 주석
    [image: assets/cat.jpg]
    첫 번째 장면에서 읽을 대사입니다.

    [video: assets/street.mp4]
    두 번째 장면 대사입니다. *별표*로 감싼 말은 자막에서 강조 색으로 보입니다.

    세 번째 장면은 배경 지정이 없으면 단색 배경을 씁니다.

[title: 위쪽 제목 | 두 줄도 됩니다] 줄은 그 장면부터 영상 위쪽에 고정할 제목을 정합니다.
[title:] 처럼 비워 두면 그 장면부터 제목을 숨깁니다.
[thumbnail: 썸네일 문구] 줄이 있는 장면의 배경으로 썸네일을 만듭니다. (문구는 비워도 됨)

미디어 경로는 대본 파일이 있는 폴더 기준 상대 경로입니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_DIRECTIVE = re.compile(r"^\[(image|video|color|title|thumbnail)\s*:\s*(.*?)\s*\]$", re.IGNORECASE)
TITLE_LINE_BREAK = "|"


@dataclass
class Scene:
    text: str                  # 읽을 대사 (강조 표시 * 제외)
    media_type: str = "color"  # image | video | color
    media: str = "#1e1e2e"     # 파일 경로 또는 색상
    caption: str = ""          # 자막용 대사 (*강조* 표시 포함)
    title: str | None = None   # 이 장면 동안 위쪽에 고정할 제목 (| 는 줄바꿈, *강조* 가능)
    thumbnail: str | None = None  # 썸네일로 쓸 장면이면 썸네일 문구 ("" = 문구는 자동)
    motion: str = "zoomin"     # 사진 움직임: zoomin | zoomout | panleft | panright | panup | pandown

    def __post_init__(self):
        if not self.caption:
            self.caption = self.text


class ScriptError(ValueError):
    pass


def _check_title(title: str) -> str | None:
    title = title.strip()
    if title.count("*") % 2:
        raise ScriptError(f"제목의 강조 표시(*)가 닫히지 않았습니다: {title}")
    lines = [ln.strip() for ln in title.split(TITLE_LINE_BREAK)]
    title = TITLE_LINE_BREAK.join(ln for ln in lines if ln)
    return title or None


def parse_script(source: str, base_dir: Path | None = None, title: str | None = None) -> list[Scene]:
    """대본을 장면 목록으로 바꿉니다.

    title은 처음부터 쓸 상단 제목입니다. 대본의 [title: ...] 줄이 나오면
    그 장면부터 제목이 바뀌고, [title:]처럼 비워 두면 그 장면부터 제목을 숨깁니다.
    """
    base_dir = base_dir or Path.cwd()
    current_title = _check_title(title or "")
    pending_thumbnail: str | None = None
    scenes: list[Scene] = []
    blocks = re.split(r"\n\s*\n", source.replace("\r\n", "\n"))
    for block in blocks:
        media_type, media = "color", "#1e1e2e"
        has_media = False
        lines: list[str] = []
        for raw in block.split("\n"):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            m = _DIRECTIVE.match(line)
            if m:
                kind, value = m.group(1).lower(), m.group(2)
                if kind == "title":
                    current_title = _check_title(value)
                    continue
                if kind == "thumbnail":
                    pending_thumbnail = _check_title(value) or ""
                    continue
                if not value:
                    raise ScriptError(f"[{kind}: ] 에 값이 없습니다.")
                media_type, media, has_media = kind, value, True
                if kind in ("image", "video"):
                    path = (base_dir / value).resolve()
                    if not path.is_file():
                        raise ScriptError(f"미디어 파일을 찾을 수 없습니다: {value}")
                    media = str(path)
                continue
            lines.append(line)
        caption = " ".join(lines).strip()
        if caption.count("*") % 2:
            raise ScriptError(f"강조 표시(*)가 닫히지 않았습니다: {caption[:40]}")
        text = " ".join(caption.replace("*", "").split())
        if text:
            scenes.append(Scene(text=text, media_type=media_type, media=media, caption=caption,
                                title=current_title, thumbnail=pending_thumbnail))
            pending_thumbnail = None
        elif caption:
            raise ScriptError(f"강조 표시만 있고 대사가 없는 장면이 있습니다: {caption[:40]}")
        elif has_media and media_type != "color":
            raise ScriptError(f"대사가 없는 장면이 있습니다: [{media_type}: {media}]")
    if not scenes:
        raise ScriptError("대본에 장면이 없습니다.")
    return scenes


def load_script(path: str | Path, title: str | None = None) -> list[Scene]:
    path = Path(path)
    return parse_script(path.read_text(encoding="utf-8"), base_dir=path.parent, title=title)
