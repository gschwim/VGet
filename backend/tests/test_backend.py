"""Offline tests for root_path, job TTL cleanup and failed-job partial cleanup.

Run from backend/:  python -m pytest -q tests
(or: nix build .#checks.x86_64-linux.backend-tests)
"""
import asyncio
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def _fresh_app(monkeypatch, tmp_path, **env):
    for k in ("VGET_ROOT_PATH", "VGET_JOB_TTL_SECONDS", "VGET_CLEANUP_INTERVAL_SECONDS",
              "VGET_MAX_WORK_BYTES", "VGET_OIDC_ISSUER", "VGET_OIDC_AUDIENCE",
              "VGET_OIDC_ALLOWED_GROUPS", "VGET_YTDLP_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("VGET_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setenv("VGET_DEV_AUTH_BYPASS", "true")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    from app import config, main
    config.get_settings.cache_clear()
    import importlib
    importlib.reload(main)
    return main


def test_root_path_default_empty(monkeypatch, tmp_path):
    main = _fresh_app(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        body = c.get("/healthz").json()
        assert body["ok"] is True
        assert body["yt_dlp_version"]
        spec = c.get("/openapi.json").json()
        assert spec.get("servers", [{"url": ""}])[0]["url"] in ("", "/")


@pytest.mark.parametrize("raw", ["/vget", "vget", "/vget/", "vget/"])
def test_root_path_prefix(monkeypatch, tmp_path, raw):
    main = _fresh_app(monkeypatch, tmp_path, VGET_ROOT_PATH=raw)
    with TestClient(main.app) as c:
        # nginx strips /vget, so the backend still sees unprefixed routes.
        assert c.get("/healthz").status_code == 200
        spec = c.get("/openapi.json").json()
        assert spec["servers"][0]["url"] == "/vget"
        docs = c.get("/docs")
        assert docs.status_code == 200
        assert "/vget/openapi.json" in docs.text
        r = c.get("/docs/", follow_redirects=False)
        assert r.status_code == 307
        assert r.headers["location"].endswith("/vget/docs")


def test_normalize_root_path():
    from app.config import Settings
    assert Settings(root_path="").normalized_root_path == ""
    assert Settings(root_path="/").normalized_root_path == ""
    assert Settings(root_path="/vget/").normalized_root_path == "/vget"
    assert Settings(root_path="api/vget").normalized_root_path == "/api/vget"


def _manager(tmp_path, ttl=10):
    from app.jobs import JobManager
    loop = asyncio.new_event_loop()
    return JobManager(str(tmp_path / "work"), loop, ttl_seconds=ttl)


def test_cleanup_expired_terminal_jobs_only(tmp_path):
    from app.jobs import Job, JobStatus
    m = _manager(tmp_path, ttl=10)
    now = time.time()
    work = Path(m._work_dir)

    def add(jid, status, finished_at):
        j = Job(id=jid, url="x", owner="u", status=status, finished_at=finished_at)
        m._jobs[jid] = j
        m._queues[jid] = asyncio.Queue()
        m._known_ids.add(jid)
        (work / jid).mkdir()
        (work / jid / "file.mp4").write_bytes(b"x")
        return j

    add("a" * 32, JobStatus.finished, now - 11)
    add("b" * 32, JobStatus.error, now - 20)
    add("c" * 32, JobStatus.finished, now - 5)      # not yet expired
    add("d" * 32, JobStatus.downloading, None)       # running: never removed
    old = now - 3600
    os.utime(work / ("d" * 32), (old, old))

    assert m.cleanup(now=now) == 2
    assert set(m._jobs) == {"c" * 32, "d" * 32}
    assert not (work / ("a" * 32)).exists()
    assert not (work / ("b" * 32)).exists()
    assert (work / ("c" * 32) / "file.mp4").exists()
    assert (work / ("d" * 32)).exists()
    assert m.get("a" * 32) is None


def test_cleanup_orphan_dirs(tmp_path):
    m = _manager(tmp_path, ttl=10)
    work = Path(m._work_dir)
    orphan = work / ("e" * 32)
    orphan.mkdir()
    (orphan / "partial.mp4.part").write_bytes(b"x")
    now = time.time()
    assert m.cleanup(now=now) == 0          # fresh orphan: within grace
    assert orphan.exists()
    assert m.cleanup(now=now + 11) == 1     # older than TTL
    assert not orphan.exists()


def test_startup_cleanup_removes_all_orphans(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / ("f" * 32)).mkdir()
    (work / ("f" * 32) / "x.part").write_bytes(b"x")
    m = _manager(tmp_path, ttl=3600)
    assert m.startup_cleanup() == 1
    assert not (work / ("f" * 32)).exists()


def test_ttl_zero_disables_cleanup(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / ("f" * 32)).mkdir()
    m = _manager(tmp_path, ttl=0)
    assert m.startup_cleanup() == 0
    assert (work / ("f" * 32)).exists()


def test_failed_job_drops_partial_files(monkeypatch, tmp_path):
    from app import jobs
    m = _manager(tmp_path, ttl=3600)

    class Boom:
        def __init__(self, options):
            self.opts = options
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def extract_info(self, url, download=True):
            d = Path(self.opts["outtmpl"]).parent
            (d / "video.f401.mp4.part").write_bytes(b"partial")
            (d / "video.f251.webm").write_bytes(b"partial")
            raise RuntimeError("unable to download video data: HTTP Error 403: Forbidden")

    monkeypatch.setattr(jobs.yt_dlp, "YoutubeDL", Boom)
    job = m.create("https://example.invalid/v", "u", cookies="# cookie")
    for _ in range(100):
        if job.finished_at is not None:
            break
        time.sleep(0.05)
    assert job.status == jobs.JobStatus.error
    assert "403" in job.error
    job_dir = Path(m._work_dir) / job.id
    assert list(job_dir.iterdir()) == []     # partials and cookies gone
    # the record stays until the TTL so the client can read the error
    assert m.get(job.id) is job


def test_background_cleanup_runs(monkeypatch, tmp_path):
    main = _fresh_app(monkeypatch, tmp_path, VGET_JOB_TTL_SECONDS="2",
                      VGET_CLEANUP_INTERVAL_SECONDS="1")
    from app.jobs import Job, JobStatus
    with TestClient(main.app) as c:
        m = main.app.state.manager
        jid = "9" * 32
        m._jobs[jid] = Job(id=jid, url="x", owner="dev@local",
                           status=JobStatus.finished, finished_at=time.time() - 5)
        m._known_ids.add(jid)
        d = Path(m._work_dir) / jid
        d.mkdir()
        (d / "f.mp4").write_bytes(b"x")
        time.sleep(2.5)
        assert m.get(jid) is None
        assert not d.exists()
        assert c.get(f"/jobs/{jid}").status_code == 404


# -- work-dir disk cap ------------------------------------------------------
def _seed(m, jid, status, size, finished_at):
    from app.jobs import Job
    j = Job(id=jid, url="x", owner="dev@local", status=status, finished_at=finished_at)
    m._jobs[jid] = j
    m._queues[jid] = asyncio.Queue()
    m._known_ids.add(jid)
    d = Path(m._work_dir) / jid
    d.mkdir(parents=True, exist_ok=True)
    if size:
        (d / "file.mp4").write_bytes(b"x" * size)
    return j


class _SlowDownload:
    """yt-dlp stand-in that writes a little and stays 'downloading' until released."""
    release = None

    def __init__(self, options):
        self.opts = options

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=True):
        d = Path(self.opts["outtmpl"]).parent
        (d / "video.mp4.part").write_bytes(b"p" * 10)
        self.opts["progress_hooks"][0]({"status": "downloading", "downloaded_bytes": 10,
                                        "total_bytes": 100})
        type(self).release.wait(10)
        raise RuntimeError("stopped by test")


def _wait_finished(job, timeout=5):
    end = time.time() + timeout
    while job.finished_at is None and time.time() < end:
        time.sleep(0.02)


def test_default_max_work_bytes_is_8gib(monkeypatch):
    monkeypatch.delenv("VGET_MAX_WORK_BYTES", raising=False)
    from app.config import Settings
    assert Settings(_env_file=None).max_work_bytes == 8589934592


def test_disk_cap_evicts_oldest_finished_jobs(monkeypatch, tmp_path):
    from app import jobs
    from app.jobs import JobStatus
    main = _fresh_app(monkeypatch, tmp_path, VGET_MAX_WORK_BYTES="1000")
    monkeypatch.setattr(jobs.yt_dlp, "YoutubeDL", _SlowDownload)
    _SlowDownload.release = __import__("threading").Event()
    now = time.time()
    with TestClient(main.app) as c:
        m = main.app.state.manager
        _seed(m, "a" * 32, JobStatus.finished, 600, now - 300)   # oldest finished
        _seed(m, "b" * 32, JobStatus.error, 0, now - 200)
        _seed(m, "c" * 32, JobStatus.finished, 500, now - 100)   # newest finished
        assert m.work_dir_bytes() == 1100                          # over the 1000 cap

        r = c.post("/jobs", json={"url": "https://example.invalid/v"})
        assert r.status_code == 200, r.text
        # oldest finished evicted first; the newer finished job is kept
        assert m.get("a" * 32) is None
        assert not (Path(m._work_dir) / ("a" * 32)).exists()
        assert m.get("c" * 32) is not None
        assert (Path(m._work_dir) / ("c" * 32) / "file.mp4").exists()
        new_id = r.json()["jobId"]
        assert m.get(new_id) is not None
        _SlowDownload.release.set()
        _wait_finished(m.get(new_id))


def test_disk_cap_evicts_only_as_many_as_needed(tmp_path):
    from app.jobs import JobManager, JobStatus
    loop = asyncio.new_event_loop()
    m = JobManager(str(tmp_path / "work"), loop, max_work_bytes=1000)
    now = time.time()
    _seed(m, "a" * 32, JobStatus.finished, 300, now - 300)
    _seed(m, "b" * 32, JobStatus.finished, 300, now - 200)
    _seed(m, "c" * 32, JobStatus.finished, 500, now - 100)
    ok, used = m.ensure_capacity()
    assert ok and used == 800
    assert set(m._jobs) == {"b" * 32, "c" * 32}


def test_disk_cap_507_when_active_jobs_fill_it(monkeypatch, tmp_path):
    from app import jobs
    from app.jobs import JobStatus
    main = _fresh_app(monkeypatch, tmp_path, VGET_MAX_WORK_BYTES="1000")
    monkeypatch.setattr(jobs.yt_dlp, "YoutubeDL", _SlowDownload)
    _SlowDownload.release = __import__("threading").Event()
    now = time.time()
    with TestClient(main.app) as c:
        m = main.app.state.manager
        _seed(m, "d" * 32, JobStatus.downloading, 1200, None)    # active: not evictable
        _seed(m, "a" * 32, JobStatus.finished, 100, now - 300)   # finished: evicted first

        r = c.post("/jobs", json={"url": "https://example.invalid/v"})
        assert r.status_code == 507, r.text
        detail = r.json()["detail"]
        assert "insufficient storage" in detail
        assert "1200" in detail and "1000" in detail
        assert m.get("a" * 32) is None                           # tried eviction
        assert m.get("d" * 32) is not None                       # active kept
        assert (Path(m._work_dir) / ("d" * 32) / "file.mp4").exists()
        assert set(m._jobs) == {"d" * 32}                        # no new job created


def test_disk_cap_zero_disables(monkeypatch, tmp_path):
    from app import jobs
    from app.jobs import JobStatus
    main = _fresh_app(monkeypatch, tmp_path, VGET_MAX_WORK_BYTES="0")
    monkeypatch.setattr(jobs.yt_dlp, "YoutubeDL", _SlowDownload)
    _SlowDownload.release = __import__("threading").Event()
    with TestClient(main.app) as c:
        m = main.app.state.manager
        _seed(m, "d" * 32, JobStatus.downloading, 5000, None)
        r = c.post("/jobs", json={"url": "https://example.invalid/v"})
        assert r.status_code == 200, r.text
        assert m.get("d" * 32) is not None
        _SlowDownload.release.set()
        _wait_finished(m.get(r.json()["jobId"]))


def test_disk_cap_under_cap_evicts_nothing(monkeypatch, tmp_path):
    from app import jobs
    from app.jobs import JobStatus
    main = _fresh_app(monkeypatch, tmp_path, VGET_MAX_WORK_BYTES="1000")
    monkeypatch.setattr(jobs.yt_dlp, "YoutubeDL", _SlowDownload)
    _SlowDownload.release = __import__("threading").Event()
    with TestClient(main.app) as c:
        m = main.app.state.manager
        _seed(m, "a" * 32, JobStatus.finished, 999, time.time() - 300)
        r = c.post("/jobs", json={"url": "https://example.invalid/v"})
        assert r.status_code == 200
        assert m.get("a" * 32) is not None
        _SlowDownload.release.set()
        _wait_finished(m.get(r.json()["jobId"]))


def test_healthz_includes_yt_dlp_version(monkeypatch, tmp_path):
    import yt_dlp

    main = _fresh_app(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        body = c.get("/healthz").json()
        assert body["ok"] is True
        assert body["yt_dlp_version"] == yt_dlp.version.__version__


def test_apply_ytdlp_dir_prepends_existing_overlay(monkeypatch, tmp_path):
    import sys

    from app.ytdlp_path import apply_ytdlp_dir

    overlay = tmp_path / "overlay"
    (overlay / "yt_dlp").mkdir(parents=True)
    (overlay / "yt_dlp" / "__init__.py").write_text("")
    monkeypatch.setattr(sys, "path", ["sentinel"] + sys.path)
    resolved = apply_ytdlp_dir(str(overlay))
    assert resolved == str(overlay.resolve())
    assert sys.path[0] == str(overlay.resolve())


@pytest.mark.parametrize("setup", ["unset", "empty", "missing", "no-package"])
def test_apply_ytdlp_dir_falls_back_when_overlay_unusable(monkeypatch, tmp_path, setup):
    import sys

    from app.ytdlp_path import apply_ytdlp_dir

    monkeypatch.delenv("VGET_YTDLP_DIR", raising=False)
    before = list(sys.path)
    if setup == "empty":
        monkeypatch.setenv("VGET_YTDLP_DIR", "  ")
        assert apply_ytdlp_dir() is None
    elif setup == "missing":
        assert apply_ytdlp_dir(str(tmp_path / "does-not-exist")) is None
    elif setup == "no-package":
        empty = tmp_path / "empty-overlay"
        empty.mkdir()
        assert apply_ytdlp_dir(str(empty)) is None
    else:
        assert apply_ytdlp_dir() is None
    assert sys.path == before


def test_vget_ytdlp_dir_overlay_used_at_import(tmp_path):
    """Fresh interpreter: overlay on VGET_YTDLP_DIR wins over the packaged yt-dlp."""
    import subprocess
    import sys

    overlay = tmp_path / "overlay"
    pkg = overlay / "yt_dlp"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("from .version import __version__\n")
    (pkg / "version.py").write_text('__version__ = "2099.01.01"\n')

    env = os.environ.copy()
    env["VGET_YTDLP_DIR"] = str(overlay)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from app.ytdlp_path import apply_ytdlp_dir; apply_ytdlp_dir(); "
            "import yt_dlp, yt_dlp.version, sys; "
            "print(yt_dlp.version.__version__); print(yt_dlp.__file__); print(sys.path[0])",
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(Path(__file__).resolve().parents[1]),
    )
    version, loaded_from, sys_path0 = proc.stdout.strip().splitlines()
    assert version == "2099.01.01"
    assert str(overlay.resolve()) in loaded_from
    assert sys_path0 == str(overlay.resolve())
