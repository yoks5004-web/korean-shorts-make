"""영상 제작 작업 대기열과 임시 파일 자동 정리.

- 영상 합성은 CPU와 메모리를 많이 쓰므로 한 번에 하나씩 차례대로 만듭니다.
- 완성된 영상은 다운로드할 때까지 보관합니다. 다운로드 후 DOWNLOAD_GRACE 동안은 다시 받을 수 있고,
  그 뒤 자동으로 지웁니다. 다운로드하지 않은 영상도 RESULT_TTL이 지나면 지웁니다(디스크 보호).
"""

from __future__ import annotations

import logging
import queue
import shutil
import tempfile
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from shorts_maker.ffmpeg import FFmpegError

from .pipeline import JobParams, Settings, UserError, build_short

log = logging.getLogger(__name__)


@dataclass
class Job:
    id: str
    params: JobParams
    status: str = "queued"          # queued | running | done | error
    progress: int = 0
    message: str = "대기 중"
    error: str | None = None
    result: dict | None = None
    created: float = field(default_factory=time.time)
    finished: float | None = None
    downloaded: float | None = None
    preview: str = ""               # 대본 앞부분 (목록 표시용)

    def public(self, position: int = 0) -> dict:
        data = {k: v for k, v in asdict(self).items() if k not in ("params",)}
        data["duration_target"] = self.params.duration
        data["queue_position"] = position
        return data


def friendly_error(exc: BaseException) -> str:
    """예외를 초보자도 이해할 수 있는 한국어 안내로 바꿉니다."""
    text = str(exc)
    if isinstance(exc, UserError):
        return text
    if "edge TTS" in text or "음성 생성 실패" in text:
        return ("AI 음성을 만들지 못했습니다. 음성 서버와 연결이 잠시 불안정할 수 있습니다. "
                "1~2분 뒤 다시 시도해 주세요.")
    if isinstance(exc, FFmpegError):
        if "설치되어 있지 않습니다" in text:
            return "서버에 FFmpeg가 설치되어 있지 않습니다. 관리자에게 문의해 주세요."
        return ("영상 합성 중 오류가 발생했습니다. 올린 사진이나 음악 파일이 손상되었을 수 있습니다. "
                "파일을 빼고 다시 시도해 보세요.")
    if isinstance(exc, MemoryError):
        return "서버 메모리가 부족합니다. 영상 길이를 줄이거나 잠시 후 다시 시도해 주세요."
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == 28:
        return "서버 저장 공간이 부족합니다. 잠시 후 다시 시도해 주세요."
    return "알 수 없는 오류로 영상을 만들지 못했습니다. 잠시 후 다시 시도해 주세요."


class JobManager:
    def __init__(self, data_dir: Path, settings: Settings, max_queue: int = 3,
                 result_ttl: float = 24 * 3600, download_grace: float = 3600,
                 runner: Callable = build_short):
        self.data_dir = Path(data_dir)
        self.jobs_dir = self.data_dir / "jobs"
        self.uploads_dir = self.data_dir / "uploads"
        self.settings = settings
        self.max_queue = max_queue
        self.result_ttl = result_ttl
        self.download_grace = download_grace
        self.runner = runner
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.queue: "queue.Queue[str]" = queue.Queue()
        self._started = False
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        if settings.bgm_cache is None:
            settings.bgm_cache = self.data_dir / "bgm_cache"

    # ---------- 시작 ----------

    def start(self) -> None:
        with self.lock:
            if self._started:
                return
            self._started = True
        self._remove_leftovers()
        threading.Thread(target=self._worker, name="shorts-worker", daemon=True).start()
        threading.Thread(target=self._janitor, name="shorts-cleaner", daemon=True).start()

    def _remove_leftovers(self) -> None:
        """서버가 다시 시작되면 이전 작업 정보는 사라지므로 남은 파일을 지웁니다."""
        for d in (self.jobs_dir, self.uploads_dir):
            for child in d.iterdir():
                shutil.rmtree(child, ignore_errors=True) if child.is_dir() else child.unlink(missing_ok=True)

    # ---------- 작업 ----------

    def new_upload_dir(self) -> tuple[str, Path]:
        job_id = uuid.uuid4().hex
        path = self.uploads_dir / job_id
        path.mkdir(parents=True)
        return job_id, path

    def submit(self, params: JobParams, job_id: str | None = None) -> Job:
        with self.lock:
            waiting = sum(1 for j in self.jobs.values() if j.status in ("queued", "running"))
            if waiting >= self.max_queue:
                raise UserError(f"지금 만들고 있는 영상이 많습니다 ({waiting}개). "
                                "앞의 영상이 끝난 뒤 다시 시도해 주세요.")
            job = Job(job_id or uuid.uuid4().hex, params,
                      preview=" ".join(params.script.split())[:40])
            self.jobs[job.id] = job
        self.queue.put(job.id)
        return job

    def get(self, job_id: str) -> Job | None:
        with self.lock:
            return self.jobs.get(job_id)

    def position(self, job: Job) -> int:
        if job.status != "queued":
            return 0
        with self.lock:
            ahead = [j for j in self.jobs.values()
                     if j.status in ("queued", "running") and j.created < job.created]
        return len(ahead)

    def list(self) -> list[Job]:
        with self.lock:
            return sorted(self.jobs.values(), key=lambda j: j.created, reverse=True)

    def job_dir(self, job_id: str) -> Path:
        return self.jobs_dir / job_id

    def mark_downloaded(self, job: Job) -> None:
        if job.downloaded is None:
            job.downloaded = time.time()

    def delete(self, job_id: str) -> bool:
        with self.lock:
            job = self.jobs.get(job_id)
            if not job or job.status in ("queued", "running"):
                return False
            del self.jobs[job_id]
        self._remove_files(job_id)
        return True

    def _remove_files(self, job_id: str) -> None:
        shutil.rmtree(self.job_dir(job_id), ignore_errors=True)
        shutil.rmtree(self.uploads_dir / job_id, ignore_errors=True)

    def _worker(self) -> None:
        while True:
            job_id = self.queue.get()
            job = self.get(job_id)
            if job is None:
                continue
            self.run_job(job)

    def run_job(self, job: Job) -> None:
        job.status, job.message = "running", "시작하는 중"

        def progress(pct: int, message: str) -> None:
            job.progress = max(job.progress, min(99, int(pct)))
            job.message = message

        try:
            job.result = self.runner(job.params, self.job_dir(job.id), self.settings, progress)
            job.status, job.progress, job.message = "done", 100, "완성되었습니다!"
        except Exception as exc:  # noqa: BLE001 - 어떤 오류든 사용자에게 안내
            log.error("작업 %s 실패:\n%s", job.id, traceback.format_exc())
            job.status, job.error = "error", friendly_error(exc)
            job.message = "영상을 만들지 못했습니다"
            shutil.rmtree(self.job_dir(job.id), ignore_errors=True)
        finally:
            job.finished = time.time()
            shutil.rmtree(self.uploads_dir / job.id, ignore_errors=True)  # 올린 원본은 바로 지움

    # ---------- 정리 ----------

    def cleanup(self, now: float | None = None) -> list[str]:
        """기한이 지난 작업과 파일을 지우고, 지운 작업 id를 돌려줍니다."""
        now = now or time.time()
        expired = []
        with self.lock:
            for job in list(self.jobs.values()):
                if job.finished is None:
                    continue
                if job.status == "error":
                    gone = now - job.finished > 3600
                elif job.downloaded is not None:
                    gone = now - job.downloaded > self.download_grace
                else:
                    gone = now - job.finished > self.result_ttl
                if gone:
                    expired.append(job.id)
                    del self.jobs[job.id]
        for job_id in expired:
            self._remove_files(job_id)
            log.info("만료된 작업 정리: %s", job_id)
        self._cleanup_temp(now)
        return expired

    @staticmethod
    def _cleanup_temp(now: float) -> None:
        """렌더러가 비정상 종료로 남긴 임시 폴더(shorts_*)를 지웁니다."""
        tmp = Path(tempfile.gettempdir())
        for d in tmp.glob("shorts_*"):
            try:
                if d.is_dir() and now - d.stat().st_mtime > 3 * 3600:
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass

    def _janitor(self) -> None:
        while True:
            time.sleep(600)
            try:
                self.cleanup()
            except Exception:  # noqa: BLE001
                log.exception("정리 작업 실패")
