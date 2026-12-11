"""명령줄 실행: python -m shorts_maker 대본.txt -o output/결과.mp4"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .batch import collect_scripts, run_batch
from .ffmpeg import FFmpegError
from .render import TRANSITIONS, Options, make_thumbnail, make_video
from .script import ScriptError, load_script
from .tts import KOREAN_VOICES


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="shorts_maker",
        description="대본 파일로 한국어 유튜브 쇼츠(세로 MP4)를 만듭니다. "
                    "대본 여러 개나 폴더를 주면 한 번에 차례대로 만듭니다.",
    )
    p.add_argument("scripts", nargs="+", metavar="대본",
                   help="대본 파일(UTF-8 .txt) 또는 대본이 든 폴더. 여러 개 가능")
    p.add_argument("-o", "--output", help="출력 MP4 경로 (대본 하나일 때, 기본 output/shorts.mp4)")
    p.add_argument("--output-dir", help="여러 대본일 때 영상을 저장할 폴더 (기본 output). "
                                        "영상 이름은 대본 이름을 따름")
    p.add_argument("--skip-existing", action="store_true",
                   help="여러 대본일 때 이미 만들어진 영상은 건너뜀 (중간에 멈춘 뒤 이어서 만들 때)")
    p.add_argument("--tts", choices=["edge", "silent"], default="edge",
                   help="음성 엔진 (edge: 무료 온라인 AI 음성, silent: 무음 테스트)")
    p.add_argument("--voice", default="sunhi",
                   help=f"목소리: {', '.join(KOREAN_VOICES)} 또는 edge 음성 이름")
    p.add_argument("--rate", default="+0%", help="말하기 속도 (예: +10%%, -5%%)")
    p.add_argument("--font", default="Noto Sans CJK KR", help="자막 글꼴 이름")
    p.add_argument("--font-size", type=int, default=84, help="자막 글자 크기")
    p.add_argument("--fonts-dir", help="글꼴 파일(.ttf/.otf)이 있는 폴더")
    p.add_argument("--caption-chars", type=int, default=16, help="자막 한 줄 최대 글자 수")
    p.add_argument("--text-color", default="#FFFFFF", help="자막 글자 색 (#RRGGBB)")
    p.add_argument("--highlight-color", default="#FFD400",
                   help="대본에서 *별표*로 감싼 말의 강조 색 (#RRGGBB)")
    p.add_argument("--active-color", nargs="?", const="#4DE8FF", default=None,
                   help="지금 말하는 단어를 이 색으로 표시 (색 생략 시 하늘색 #4DE8FF)")
    p.add_argument("--title", help="영상 위쪽에 고정할 제목 ('|'는 줄바꿈, *강조*). 대본의 [title:]이 나오면 그 장면부터 바뀜")
    p.add_argument("--title-size", type=int, default=100, help="상단 제목 글자 크기")
    p.add_argument("--title-color", default="#FFFFFF", help="상단 제목 글자 색 (#RRGGBB)")
    p.add_argument("--title-box", action="store_true", help="상단 제목 뒤에 반투명 검은 띠")
    p.add_argument("--thumbnail-text",
                   help="썸네일 문구 ('|' 줄바꿈, *강조*). 없으면 [thumbnail:] → 상단 제목 → 첫 문장")
    p.add_argument("--thumbnail-size", type=int, default=140, help="썸네일 글자 크기")
    p.add_argument("--no-thumbnail", action="store_true", help="썸네일을 만들지 않음")
    p.add_argument("--thumbnail-only", action="store_true",
                   help="영상은 만들지 않고 썸네일만 빠르게 만듦 (미리 보기용)")
    p.add_argument("--bgm", help="배경음악 파일 (mp3/wav 등)")
    p.add_argument("--bgm-volume", type=float, default=0.12, help="배경음악 음량 (0~1)")
    p.add_argument("--transition", choices=list(TRANSITIONS), default="fade",
                   help="장면 전환 효과 (none: 없음, random: 장면마다 무작위)")
    p.add_argument("--transition-duration", type=float, default=0.5, help="장면 전환 길이(초)")
    p.add_argument("--keep-temp", action="store_true", help="중간 파일 남기기 (디버깅용)")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        options = Options(
            tts_engine=a.tts, voice=a.voice, rate=a.rate, font=a.font,
            font_size=a.font_size, fonts_dir=a.fonts_dir,
            max_caption_chars=a.caption_chars, text_color=a.text_color,
            highlight_color=a.highlight_color, active_color=a.active_color,
            title_size=a.title_size, title_color=a.title_color, title_box=a.title_box,
            thumbnail=not a.no_thumbnail, thumbnail_text=a.thumbnail_text,
            thumbnail_size=a.thumbnail_size,
            bgm=a.bgm, bgm_volume=a.bgm_volume,
            transition=a.transition, transition_duration=a.transition_duration,
            keep_temp=a.keep_temp,
        )
        is_batch = len(a.scripts) > 1 or any(Path(p).is_dir() for p in a.scripts) or a.output_dir
        if is_batch:
            if a.output:
                raise ValueError("대본이 여러 개일 때는 -o 대신 --output-dir 로 저장 폴더를 정하세요.")
            scripts = collect_scripts(a.scripts)
            results = run_batch(scripts, a.output_dir or "output", options,
                                skip_existing=a.skip_existing, thumbnail_only=a.thumbnail_only,
                                title=a.title)
            return 1 if any(r.status == "failed" for r in results) else 0

        scenes = load_script(a.scripts[0], title=a.title)
        output = a.output or "output/shorts.mp4"
        if a.thumbnail_only:
            print(f"썸네일 완료: {make_thumbnail(scenes, output, options)}")
        else:
            make_video(scenes, output, options)
    except (ScriptError, FFmpegError, RuntimeError, FileNotFoundError, ValueError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    return 0
