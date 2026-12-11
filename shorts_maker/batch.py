"""여러 대본 한 번에 만들기.

대본 파일이나 폴더(안의 .txt 전부)를 받아 같은 설정으로 차례대로 영상을 만듭니다.
하나가 실패해도 기록만 하고 다음 대본으로 넘어가며, 끝나면 결과를 요약합니다.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .render import Options, make_thumbnail, make_video
from .script import load_script
from .thumbnail import thumbnail_path


@dataclass
class BatchResult:
    script: Path
    output: Path
    status: str               # "ok" | "failed" | "skipped"
    error: str = ""
    seconds: float = 0.0      # 만드는 데 걸린 시간

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def collect_scripts(paths: list[str | Path]) -> list[Path]:
    """파일은 그대로, 폴더는 안의 .txt를 이름순으로 모읍니다. 같은 파일은 한 번만."""
    found: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            found += sorted(f for f in p.iterdir() if f.suffix.lower() == ".txt" and f.is_file())
        elif p.is_file():
            found.append(p)
        else:
            raise FileNotFoundError(f"대본을 찾을 수 없습니다: {p}")
    unique: list[Path] = []
    seen: set[Path] = set()
    for f in found:
        key = f.resolve()
        if key not in seen:
            seen.add(key)
            unique.append(f)
    if not unique:
        raise FileNotFoundError("만들 대본(.txt)이 없습니다.")
    return unique


def plan_outputs(scripts: list[Path], out_dir: str | Path) -> list[Path]:
    """대본 이름으로 출력 경로를 정합니다. 이름이 겹치면 _2, _3을 붙입니다."""
    out_dir = Path(out_dir)
    used: dict[str, int] = {}
    outputs = []
    for s in scripts:
        n = used.get(s.stem.lower(), 0) + 1
        used[s.stem.lower()] = n
        outputs.append(out_dir / (f"{s.stem}.mp4" if n == 1 else f"{s.stem}_{n}.mp4"))
    return outputs


def run_batch(scripts: list[Path], out_dir: str | Path, options: Options,
              log: Callable[[str], None] = print,
              on_result: Callable[[int, BatchResult], None] | None = None,
              skip_existing: bool = False, thumbnail_only: bool = False,
              title: str | None = None) -> list[BatchResult]:
    total = len(scripts)
    results: list[BatchResult] = []
    for i, (script, output) in enumerate(zip(scripts, plan_outputs(scripts, out_dir)), 1):
        tag = f"[{i}/{total}] {script.name}"
        target = thumbnail_path(output) if thumbnail_only else output
        if skip_existing and target.exists():
            result = BatchResult(script, output, "skipped")
            log(f"{tag}: 이미 있어서 건너뜀 ({target.name})")
        else:
            log(f"{tag}: 시작")
            started = time.monotonic()
            try:
                scenes = load_script(script, title=title)
                if thumbnail_only:
                    make_thumbnail(scenes, output, options)
                else:
                    make_video(scenes, output, options, log=lambda m, tag=tag: log(f"{tag}: {m}"))
                result = BatchResult(script, output, "ok", seconds=time.monotonic() - started)
            except Exception as exc:  # 한 대본이 실패해도 다음 대본은 계속 만듭니다
                result = BatchResult(script, output, "failed", str(exc).strip().splitlines()[0]
                                     if str(exc).strip() else type(exc).__name__,
                                     time.monotonic() - started)
                log(f"{tag}: 실패 - {result.error}")
        results.append(result)
        if on_result:
            on_result(i, result)
    log(summary(results))
    return results


def summary(results: list[BatchResult]) -> str:
    ok = [r for r in results if r.status == "ok"]
    failed = [r for r in results if r.status == "failed"]
    skipped = [r for r in results if r.status == "skipped"]
    lines = [f"전체 {len(results)}개: 성공 {len(ok)}개, 실패 {len(failed)}개, 건너뜀 {len(skipped)}개"]
    lines += [f"  ✓ {r.script.name} → {r.output.name} ({r.seconds:.0f}초 걸림)" for r in ok]
    lines += [f"  ✗ {r.script.name}: {r.error}" for r in failed]
    lines += [f"  - {r.script.name} (이미 있음)" for r in skipped]
    return "\n".join(lines)
