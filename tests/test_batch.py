"""여러 대본 한 번에 만들기 테스트."""

import shutil
from pathlib import Path

import pytest

from shorts_maker.batch import collect_scripts, plan_outputs, run_batch, summary
from shorts_maker.cli import main
from shorts_maker.render import Options

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 필요")


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_collect_scripts_expands_folders_sorted_and_dedupes(tmp_path):
    b = write(tmp_path / "d" / "b.txt", "비")
    a = write(tmp_path / "d" / "a.TXT", "에이")
    write(tmp_path / "d" / "memo.md", "무시")
    c = write(tmp_path / "c.txt", "씨")
    assert collect_scripts([tmp_path / "d", c, b]) == [a, b, c]


def test_collect_scripts_reports_missing_and_empty(tmp_path):
    with pytest.raises(FileNotFoundError):
        collect_scripts([tmp_path / "없음.txt"])
    (tmp_path / "빈폴더").mkdir()
    with pytest.raises(FileNotFoundError):
        collect_scripts([tmp_path / "빈폴더"])


def test_plan_outputs_avoids_name_clashes(tmp_path):
    scripts = [Path("x/영상.txt"), Path("y/영상.txt"), Path("z/다른.txt")]
    assert [p.name for p in plan_outputs(scripts, tmp_path)] == ["영상.mp4", "영상_2.mp4", "다른.mp4"]


@needs_ffmpeg
def test_batch_continues_after_failure_and_skips_existing(tmp_path):
    good = write(tmp_path / "s" / "1_좋음.txt", "첫 대본입니다.")
    bad = write(tmp_path / "s" / "2_나쁨.txt", "[image: 없음.jpg]\n대사")
    good2 = write(tmp_path / "s" / "3_좋음.txt", "[title: 제목]\n세 번째 대본.")
    opts = Options(tts_engine="silent", transition="none", thumbnail=False)
    seen = []

    results = run_batch([good, bad, good2], tmp_path / "out", opts, log=lambda m: None,
                        on_result=lambda i, r: seen.append((i, r.status)))
    assert seen == [(1, "ok"), (2, "failed"), (3, "ok")]
    assert "미디어 파일" in results[1].error
    assert (tmp_path / "out" / "1_좋음.mp4").exists() and (tmp_path / "out" / "3_좋음.mp4").exists()
    assert "성공 2개, 실패 1개" in summary(results)

    again = run_batch([good, good2], tmp_path / "out", opts, log=lambda m: None, skip_existing=True)
    assert [r.status for r in again] == ["skipped", "skipped"]


@needs_ffmpeg
def test_batch_thumbnail_only(tmp_path):
    s = write(tmp_path / "a.txt", "[thumbnail: 썸네일]\n대사")
    results = run_batch([s], tmp_path / "out", Options(), log=lambda m: None, thumbnail_only=True)
    assert results[0].ok
    assert (tmp_path / "out" / "a_thumbnail.jpg").exists()
    assert not (tmp_path / "out" / "a.mp4").exists()


def test_cli_rejects_output_file_for_many_scripts(tmp_path, capsys):
    a, b = write(tmp_path / "a.txt", "가"), write(tmp_path / "b.txt", "나")
    assert main([str(a), str(b), "-o", "x.mp4", "--tts", "silent"]) == 1
    assert "--output-dir" in capsys.readouterr().err


@needs_ffmpeg
def test_cli_batch_exit_code_reflects_failures(tmp_path):
    write(tmp_path / "s" / "a.txt", "대사")
    write(tmp_path / "s" / "b.txt", "*안 닫힌 강조")
    code = main([str(tmp_path / "s"), "--output-dir", str(tmp_path / "out"), "--tts", "silent",
                 "--transition", "none", "--no-thumbnail"])
    assert code == 1
    assert (tmp_path / "out" / "a.mp4").exists()
