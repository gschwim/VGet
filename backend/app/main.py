"""VGet backend API.

Endpoints:
  POST /auth/google        exchange a Google ID token for a session JWT (allowlist-gated)
  POST /jobs               create a download job  -> {jobId}
  GET  /jobs/{id}          poll job status
  GET  /jobs/{id}/events   Server-Sent Events stream of progress
  GET  /jobs/{id}/file     download the produced media file
  GET  /healthz            liveness
"""
import asyncio
import contextlib
import json
import logging
import shutil
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from .auth import (
    check_allowlist,
    get_current_user,
    issue_session_token,
    verify_google_id_token,
)
from .config import get_settings
from .jobs import JobManager

log = logging.getLogger("vget")


def _settings_root_path() -> str:
    return get_settings().normalized_root_path


async def _cleanup_loop(manager: JobManager, interval: float) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(manager.cleanup)
        except Exception:  # never let one bad sweep kill the loop
            log.exception("job cleanup failed")


def cleanup_interval(settings) -> float:
    if settings.cleanup_interval_seconds > 0:
        return float(settings.cleanup_interval_seconds)
    return float(max(1, min(60, settings.job_ttl_seconds // 2)))


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    manager = JobManager(
        settings.work_dir,
        asyncio.get_running_loop(),
        max_filesize_mb=settings.max_filesize_mb,
        ttl_seconds=settings.job_ttl_seconds,
        max_work_bytes=settings.max_work_bytes,
    )
    app.state.manager = manager
    manager.startup_cleanup()

    # yt-dlp needs a JavaScript runtime (deno) on PATH for YouTube.
    if shutil.which("deno") is None:
        log.warning("deno not found on PATH: YouTube extraction runs without a JS runtime")
    else:
        log.info("deno found at %s", shutil.which("deno"))

    task = None
    if settings.job_ttl_seconds > 0:
        task = asyncio.create_task(_cleanup_loop(manager, cleanup_interval(settings)))
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


app = FastAPI(title="VGet backend", lifespan=lifespan)


class RootPathMiddleware:
    """Set the ASGI root_path from VGET_ROOT_PATH (e.g. "/vget").

    The reverse proxy strips the public prefix before forwarding, so routing is
    unchanged; root_path only makes generated URLs right: /docs and /redoc load
    <prefix>/openapi.json, the OpenAPI "servers" entry, and trailing-slash
    redirects (Location: <prefix>/docs instead of /docs).

    Done here rather than with uvicorn --root-path so it works however the app
    is started, and rather than FastAPI(root_path=...), which is deprecated and
    does not reach redirect URLs.
    """

    def __init__(self, app, root_path: str):
        self.app = app
        self.root_path = root_path

    async def __call__(self, scope, receive, send):
        if self.root_path and scope["type"] in ("http", "websocket"):
            scope = dict(scope)
            path = scope.get("path", "")
            if not (path == self.root_path or path.startswith(self.root_path + "/")):
                # Behave like uvicorn --root-path: the prefix goes in front of
                # path, and routing strips it again via root_path. Starlette's
                # trailing-slash redirect builds Location from path, so this is
                # what keeps the prefix in those redirects.
                scope["path"] = self.root_path + path
                raw = scope.get("raw_path")
                if raw is not None:
                    scope["raw_path"] = self.root_path.encode() + raw
            scope["root_path"] = self.root_path
        await self.app(scope, receive, send)


_settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Added last = outermost, so root_path is set before anything else looks at it.
app.add_middleware(RootPathMiddleware, root_path=_settings_root_path())


def manager(request: Request) -> JobManager:
    return request.app.state.manager


# --- models ----------------------------------------------------------------
class GoogleLogin(BaseModel):
    id_token: str


class JobCreate(BaseModel):
    url: str
    cookies: str | None = None
    format: str | None = None


# --- routes ----------------------------------------------------------------
@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.post("/auth/google")
def auth_google(body: GoogleLogin, settings=Depends(get_settings)):
    info = verify_google_id_token(body.id_token, settings)
    email = info["email"]
    check_allowlist(email, settings)
    return {"token": issue_session_token(email, settings), "email": email}


@app.post("/jobs")
def create_job(body: JobCreate, request: Request, user: str = Depends(get_current_user)):
    if not body.url.strip():
        raise HTTPException(status_code=400, detail="url is required")
    m = manager(request)
    # Disk cap: check usage, evict old finished jobs if needed, and create the
    # job under one lock (ensure_capacity + create run in the same thread).
    with m._capacity_lock:
        ok, used = m.ensure_capacity()
        if not ok:
            cap = m.max_work_bytes
            raise HTTPException(
                status_code=507,
                detail=(
                    f"insufficient storage: download work directory holds {used} bytes, "
                    f"limit is {cap} bytes, and no finished downloads can be removed "
                    f"to make room; retry when running downloads finish"
                ),
            )
        job = m.create(
            body.url.strip(), user, cookies=body.cookies, fmt=body.format
        )
    return {"jobId": job.id}


def _owned_job(request: Request, job_id: str, user: str):
    job = manager(request).get(job_id)
    if job is None or job.owner != user:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@app.get("/jobs/{job_id}")
def get_job(job_id: str, request: Request, user: str = Depends(get_current_user)):
    return _owned_job(request, job_id, user).public()


@app.get("/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request, user: str = Depends(get_current_user)):
    job = _owned_job(request, job_id, user)
    queue = manager(request).queue_for(job_id)
    if queue is None:
        raise HTTPException(status_code=404, detail="job not found")

    async def stream():
        # Emit current state immediately so late subscribers are in sync.
        yield f"data: {json.dumps(job.public())}\n\n"
        while True:
            event = await queue.get()
            if event.get("type") == "_end":
                break
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/jobs/{job_id}/file")
def job_file(job_id: str, request: Request, user: str = Depends(get_current_user)):
    job = _owned_job(request, job_id, user)
    if job.filepath is None or not job.filepath.exists():
        raise HTTPException(status_code=409, detail=f"file not ready ({job.status.value})")
    return FileResponse(
        job.filepath, filename=job.filename, media_type="application/octet-stream"
    )
