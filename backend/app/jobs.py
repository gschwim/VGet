"""Download job lifecycle: run yt-dlp on a worker thread, stream progress events,
hold the produced file for retrieval, and clean up (including any per-job cookies).
"""
import asyncio
import logging
import os
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from .ytdlp_path import apply_ytdlp_dir

apply_ytdlp_dir()
import yt_dlp

# Sentinel pushed to a job's event queue to close the SSE stream.
_END = {"type": "_end"}

log = logging.getLogger("vget.jobs")


# yt-dlp retry defaults are already generous (retries=10, fragment_retries=10);
# set them explicitly so they are visible and survive upstream default changes.
_RETRY_OPTIONS: dict = {
    "retries": 10,
    "fragment_retries": 10,
    "extractor_retries": 3,
    "file_access_retries": 3,
}


class JobStatus(str, Enum):
    queued = "queued"
    downloading = "downloading"
    processing = "processing"
    finished = "finished"
    error = "error"


@dataclass
class Job:
    id: str
    url: str
    owner: str
    status: JobStatus = JobStatus.queued
    progress: float = 0.0
    title: str | None = None
    filename: str | None = None
    filepath: Path | None = None
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    # When the job reached finished/error; the TTL counts from here.
    finished_at: float | None = None

    def public(self) -> dict:
        return {
            "jobId": self.id,
            "status": self.status.value,
            "progress": round(self.progress, 1),
            "title": self.title,
            "filename": self.filename,
            "error": self.error,
        }


class JobManager:
    def __init__(self, work_dir: str, loop: asyncio.AbstractEventLoop,
                 max_filesize_mb: int = 0, ttl_seconds: int = 3600,
                 max_work_bytes: int = 0):
        self._jobs: dict[str, Job] = {}
        self._queues: dict[str, asyncio.Queue] = {}
        self._loop = loop
        self._work_dir = Path(work_dir)
        self._work_dir.mkdir(parents=True, exist_ok=True)
        self._max_filesize_mb = max_filesize_mb
        self._ttl = ttl_seconds
        # Work-dir disk cap in bytes (VGET_MAX_WORK_BYTES). 0 = no cap.
        self._max_work_bytes = max_work_bytes
        self.max_work_bytes = max_work_bytes
        # Serializes capacity check + job creation so concurrent POST /jobs
        # cannot both pass a check that only one of them fits under.
        # Re-entrant: ensure_capacity takes it itself, and POST /jobs holds it
        # across ensure_capacity + create.
        self._capacity_lock = threading.RLock()
        self._lock = threading.Lock()
        # Job dirs are named with uuid4().hex.
        self._known_ids: set[str] = set()

    # -- lookup ------------------------------------------------------------
    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def queue_for(self, job_id: str) -> asyncio.Queue | None:
        return self._queues.get(job_id)

    # -- creation ----------------------------------------------------------
    def create(self, url: str, owner: str, cookies: str | None = None,
               fmt: str | None = None) -> Job:
        job = Job(id=uuid.uuid4().hex, url=url, owner=owner)
        with self._lock:
            self._jobs[job.id] = job
            self._queues[job.id] = asyncio.Queue()
            self._known_ids.add(job.id)
        threading.Thread(
            target=self._run, args=(job, cookies, fmt), daemon=True
        ).start()
        return job


    # -- work-dir disk cap -------------------------------------------------
    @staticmethod
    def _dir_bytes(path: Path) -> int:
        total = 0
        for root, dirs, files in os.walk(path):
            for name in files:
                try:
                    st = os.lstat(os.path.join(root, name))
                except OSError:
                    continue
                if not os.path.islink(os.path.join(root, name)):
                    total += st.st_size
        return total

    def work_dir_bytes(self) -> int:
        """Total bytes of regular files currently in the work dir."""
        return self._dir_bytes(self._work_dir)

    def ensure_capacity(self) -> tuple[bool, int]:
        """Make room for a new download under the work-dir cap.

        Returns (ok, used_bytes). When the work dir holds max_work_bytes or
        more, finished/failed job dirs (and orphan dirs from earlier runs) are
        evicted oldest first until usage is below the cap. Active jobs
        (queued/downloading/processing) are never evicted. ok is False when
        usage is still at or over the cap afterwards. A cap <= 0 disables this.
        """
        cap = self._max_work_bytes
        if cap <= 0:
            return True, 0
        with self._capacity_lock:
            used = self.work_dir_bytes()
            if used < cap:
                return True, used

            candidates: list[tuple[float, str, object]] = []
            with self._lock:
                for j in self._jobs.values():
                    if j.status in (JobStatus.finished, JobStatus.error):
                        age = j.finished_at if j.finished_at is not None else j.created_at
                        candidates.append((age, "job", j.id))
                known = set(self._known_ids)
            try:
                entries = list(self._work_dir.iterdir())
            except FileNotFoundError:
                entries = []
            for p in entries:
                if p.name in known or not p.is_dir() or p.is_symlink():
                    continue
                candidates.append((self._newest_mtime(p), "orphan", p))
            candidates.sort(key=lambda c: c[0])

            evicted = 0
            for _, kind, ident in candidates:
                if kind == "job":
                    self.remove(ident)  # type: ignore[arg-type]
                else:
                    shutil.rmtree(ident, ignore_errors=True)  # type: ignore[arg-type]
                evicted += 1
                used = self.work_dir_bytes()
                if used < cap:
                    break
            if evicted:
                log.info("disk cap: evicted %d finished job dir(s), %d bytes now in use",
                         evicted, used)
            return used < cap, used

    # -- cleanup -----------------------------------------------------------
    def remove(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.pop(job_id, None)
            self._queues.pop(job_id, None)
            self._known_ids.discard(job_id)
        if job is not None:
            shutil.rmtree(self._work_dir / job.id, ignore_errors=True)

    def cleanup(self, now: float | None = None, orphan_grace: float | None = None) -> int:
        """Delete expired jobs and stale job dirs. Returns how many were removed.

        * finished/error jobs whose finished_at is older than the TTL: the job
          dir (including the produced file) and the in-memory record go away.
          Jobs still queued/downloading/processing are never touched.
        * dirs in the work dir that belong to no job this process knows about
          (left by a previous run or crash, possibly partial downloads): removed
          once their newest mtime is older than `orphan_grace` (default: TTL).
        A TTL <= 0 disables cleanup.
        """
        if self._ttl <= 0:
            return 0
        now = time.time() if now is None else now
        grace = self._ttl if orphan_grace is None else orphan_grace
        removed = 0

        with self._lock:
            expired = [
                j.id for j in self._jobs.values()
                if j.status in (JobStatus.finished, JobStatus.error)
                and j.finished_at is not None
                and now - j.finished_at >= self._ttl
            ]
        for job_id in expired:
            self.remove(job_id)
            removed += 1

        try:
            entries = list(self._work_dir.iterdir())
        except FileNotFoundError:
            entries = []
        for path in entries:
            with self._lock:
                known = path.name in self._known_ids
            if known or not path.is_dir() or path.is_symlink():
                continue
            if now - self._newest_mtime(path) >= grace:
                shutil.rmtree(path, ignore_errors=True)
                removed += 1

        if removed:
            log.info("cleanup removed %d job(s)/dir(s)", removed)
        return removed

    def startup_cleanup(self) -> int:
        """At start no job exists yet, so every dir in the work dir is an orphan
        from a previous run (possibly a partial download). Remove them all."""
        if self._ttl <= 0:
            return 0
        return self.cleanup(orphan_grace=0)

    @staticmethod
    def _newest_mtime(path: Path) -> float:
        newest = path.stat().st_mtime
        for root, dirs, files in os.walk(path):
            for name in dirs + files:
                try:
                    newest = max(newest, os.lstat(os.path.join(root, name)).st_mtime)
                except FileNotFoundError:
                    pass
        return newest

    @staticmethod
    def _drop_partial_files(job_dir: Path) -> None:
        """A failed job never serves a file: drop whatever yt-dlp left behind."""
        try:
            entries = list(job_dir.iterdir())
        except FileNotFoundError:
            return
        for p in entries:
            try:
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    p.unlink(missing_ok=True)
            except OSError:
                pass

    # -- internals ---------------------------------------------------------
    def _emit(self, job_id: str, event: dict) -> None:
        """Push an event onto a job's async queue from the worker thread."""
        queue = self._queues.get(job_id)
        if queue is not None:
            self._loop.call_soon_threadsafe(queue.put_nowait, event)

    def _run(self, job: Job, cookies: str | None, fmt: str | None) -> None:
        job_dir = self._work_dir / job.id
        job_dir.mkdir(parents=True, exist_ok=True)
        cookie_file = job_dir / "cookies.txt" if cookies else None

        def hook(d: dict) -> None:
            if d["status"] == "downloading":
                job.status = JobStatus.downloading
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes", 0)
                if total:
                    job.progress = min(done / total * 100, 100.0)
                self._emit(job.id, {"type": "progress", "status": job.status.value,
                                    "progress": round(job.progress, 1)})
            elif d["status"] == "finished":
                # download done; merge/remux may still follow
                job.status = JobStatus.processing
                self._emit(job.id, {"type": "progress",
                                    "status": JobStatus.processing.value,
                                    "progress": 100.0})

        options: dict = {
            "outtmpl": str(job_dir / "%(title).80s.%(ext)s"),
            "restrictfilenames": True,
            "progress_hooks": [hook],
            "quiet": True,
            "noprogress": True,
            "noplaylist": True,
            **_RETRY_OPTIONS,
        }
        if fmt:
            options["format"] = fmt
        if self._max_filesize_mb:
            options["max_filesize"] = self._max_filesize_mb * 1024 * 1024
        if cookie_file is not None:
            cookie_file.write_text(cookies)
            options["cookiefile"] = str(cookie_file)

        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(job.url, download=True)
            produced = self._resolve_output(info, job_dir)
            if produced is None:
                raise RuntimeError("download produced no file")

            job.title = info.get("title")
            job.filepath = produced
            job.filename = produced.name
            job.progress = 100.0
            job.status = JobStatus.finished
            self._emit(job.id, {"type": "done", "status": "finished",
                                "filename": job.filename, "title": job.title})
        except Exception as exc:
            self._drop_partial_files(job_dir)
            job.status = JobStatus.error
            job.error = str(exc)
            self._emit(job.id, {"type": "error", "status": "error",
                                "error": job.error})
        finally:
            if cookie_file is not None:
                cookie_file.unlink(missing_ok=True)  # never persist credentials
            job.finished_at = time.time()
            self._emit(job.id, _END)

    @staticmethod
    def _resolve_output(info: dict, job_dir: Path) -> Path | None:
        """Find the final media file yt-dlp produced (post-merge/remux)."""
        # Most reliable: yt-dlp records the final path here after postprocessing.
        for dl in info.get("requested_downloads") or []:
            fp = dl.get("filepath")
            if fp and Path(fp).exists():
                return Path(fp)
        # Fallback: largest non-cookie file left in the job dir.
        candidates = [
            p for p in job_dir.iterdir()
            if p.is_file() and p.name != "cookies.txt"
        ]
        if candidates:
            return max(candidates, key=lambda p: p.stat().st_size)
        return None
