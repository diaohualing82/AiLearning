"""
FastAPI Web Server for YouTube Channel Monitor.

Endpoints:
  GET  /                        → Serve SPA (index.html)
  GET  /api/stats               → Dashboard stats
  GET  /api/channels            → List channels
  POST /api/channels            → Add channel
  DELETE /api/channels/{id}     → Delete channel
  PATCH /api/channels/{id}      → Toggle enable/disable
  GET  /api/videos              → List videos (filterable)
  GET  /api/reports             → List DOCX report files
  GET  /api/reports/download/{filename} → Download DOCX
  GET  /api/config              → Get current config (masked)
  PUT  /api/config              → Update config
  POST /api/pipeline/run        → Trigger pipeline now
  GET  /api/pipeline/status     → Pipeline running status
  GET  /api/logs                → Recent log entries
  GET  /api/logs/stream         → SSE real-time log stream
"""

import asyncio
import json
import os
import sys
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent))

from fastapi import FastAPI, HTTPException, BackgroundTasks, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import database as db
from config import load_config, get_api_key

# ── App setup ─────────────────────────────────────────────────────────────────

app = FastAPI(title="YouTube Channel Monitor", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Pipeline state
_pipeline_state = {
    "running": False,
    "started_at": None,
    "last_run": None,
    "last_status": None,
}

# SSE subscribers
_sse_queues: list[asyncio.Queue] = []
_config: dict = {}


def get_config() -> dict:
    global _config
    if not _config:
        _config = load_config()
    return _config


# ── Pydantic models ────────────────────────────────────────────────────────────

class ChannelCreate(BaseModel):
    url: str
    name: Optional[str] = None


class ChannelToggle(BaseModel):
    enabled: bool


class ConfigUpdate(BaseModel):
    output_dir: Optional[str] = None
    schedule_time: Optional[str] = None
    language: Optional[str] = None
    deepseek_api_key: Optional[str] = None
    gemini_api_key: Optional[str] = None
    volc_access_key: Optional[str] = None
    volc_secret_key: Optional[str] = None
    volc_app_id: Optional[str] = None
    days_back: Optional[int] = None
    max_videos_per_channel: Optional[int] = None


# ── Helper ─────────────────────────────────────────────────────────────────────

def _broadcast_log(level: str, message: str):
    """Send a log entry to all SSE subscribers."""
    entry = json.dumps({"level": level, "message": message,
                        "time": datetime.now().strftime("%H:%M:%S")})
    dead = []
    for q in _sse_queues:
        try:
            q.put_nowait(entry)
        except asyncio.QueueFull:
            dead.append(q)
    for q in dead:
        if q in _sse_queues:
            _sse_queues.remove(q)


def _run_pipeline_thread():
    """Execute pipeline in a background thread."""
    global _pipeline_state
    _pipeline_state["running"] = True
    _pipeline_state["started_at"] = datetime.now().isoformat()

    try:
        from scheduler import run_pipeline, set_log_callback
        set_log_callback(_broadcast_log)
        config = get_config()
        run_pipeline(config)
        _pipeline_state["last_status"] = "success"
    except Exception as e:
        _broadcast_log("ERROR", f"Pipeline crashed: {e}")
        _pipeline_state["last_status"] = "error"
    finally:
        _pipeline_state["running"] = False
        _pipeline_state["last_run"] = datetime.now().isoformat()
        _broadcast_log("INFO", "── Pipeline finished ──")


# ── Startup ────────────────────────────────────────────────────────────────────

@app.on_event("startup")
async def startup():
    db.init_db()
    # Pre-load config
    try:
        get_config()
    except Exception as e:
        print(f"Warning: config load failed: {e}")


# ── API Routes ─────────────────────────────────────────────────────────────────

@app.get("/api/stats")
def get_stats():
    return db.get_dashboard_stats()


# ── Channels ──────────────────────────────────────────────────────────────────

@app.get("/api/channels")
def list_channels():
    return db.list_channels()


@app.post("/api/channels", status_code=201)
def add_channel(body: ChannelCreate):
    url = body.url.strip()
    name = body.name or url.rstrip("/").split("/")[-1].lstrip("@")
    if not url.startswith("http"):
        raise HTTPException(400, "URL must start with http:// or https://")
    try:
        channel_id = db.add_channel(name=name, url=url)
        return {"id": channel_id, "name": name, "url": url}
    except Exception as e:
        if "UNIQUE" in str(e):
            raise HTTPException(409, f"Channel already exists: {url}")
        raise HTTPException(500, str(e))


@app.delete("/api/channels/{channel_id}")
def delete_channel(channel_id: int):
    ok = db.delete_channel(channel_id)
    if not ok:
        raise HTTPException(404, "Channel not found")
    return {"deleted": True}


@app.patch("/api/channels/{channel_id}")
def toggle_channel(channel_id: int, body: ChannelToggle):
    db.toggle_channel(channel_id, body.enabled)
    return {"id": channel_id, "enabled": body.enabled}


# ── Videos ───────────────────────────────────────────────────────────────────

@app.get("/api/videos")
def list_videos(
    channel_id: Optional[int] = Query(None),
    date: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    videos = db.get_videos(
        channel_db_id=channel_id,
        upload_date=date,
        search=search,
        limit=limit,
        offset=offset,
    )
    total = db.get_video_count(channel_db_id=channel_id, upload_date=date)
    return {"total": total, "items": videos}


# ── Reports ───────────────────────────────────────────────────────────────────

@app.get("/api/reports")
def list_reports():
    config = get_config()
    output_dir = Path(config.get("output_dir", "~/youtube_monitor_reports")).expanduser()
    if not output_dir.exists():
        return []

    reports = []
    for f in sorted(output_dir.glob("*.docx"), key=lambda x: x.stat().st_mtime, reverse=True):
        stat = f.stat()
        reports.append({
            "filename": f.name,
            "size": stat.st_size,
            "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            "path": str(f),
        })
    return reports


@app.get("/api/reports/download/{filename}")
def download_report(filename: str):
    config = get_config()
    output_dir = Path(config.get("output_dir", "~/youtube_monitor_reports")).expanduser()
    file_path = output_dir / filename

    if not file_path.exists() or not file_path.suffix == ".docx":
        raise HTTPException(404, "Report not found")

    return FileResponse(
        path=str(file_path),
        filename=filename,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


# ── Config ────────────────────────────────────────────────────────────────────

@app.get("/api/config")
def get_config_api():
    config = get_config()
    # Mask API keys
    apis = {}
    for key in ["deepseek_api_key", "gemini_api_key", "volc_access_key",
                "volc_secret_key", "volc_app_id"]:
        val = config.get("apis", {}).get(key, "")
        if val and len(val) > 8:
            apis[key] = val[:4] + "****" + val[-4:]
        elif val:
            apis[key] = "****"
        else:
            apis[key] = ""
    return {
        "output_dir": config.get("output_dir", ""),
        "schedule_time": config.get("schedule_time", "08:00"),
        "language": config.get("language", "zh"),
        "days_back": config.get("fetch", {}).get("days_back", 1),
        "max_videos_per_channel": config.get("fetch", {}).get("max_videos_per_channel", 20),
        "apis": apis,
    }


@app.put("/api/config")
def update_config(body: ConfigUpdate):
    """Update config.yaml with new values."""
    import yaml
    config_path = Path(__file__).parent / "config.yaml"

    with open(config_path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    if body.output_dir is not None:
        raw["output_dir"] = body.output_dir
    if body.schedule_time is not None:
        raw["schedule_time"] = body.schedule_time
    if body.language is not None:
        raw["language"] = body.language
    if body.days_back is not None:
        raw.setdefault("fetch", {})["days_back"] = body.days_back
    if body.max_videos_per_channel is not None:
        raw.setdefault("fetch", {})["max_videos_per_channel"] = body.max_videos_per_channel

    # API keys — only update if non-empty and not masked
    apis = raw.setdefault("apis", {})
    for field, key in [
        ("deepseek_api_key", "deepseek_api_key"),
        ("gemini_api_key", "gemini_api_key"),
        ("volc_access_key", "volc_access_key"),
        ("volc_secret_key", "volc_secret_key"),
        ("volc_app_id", "volc_app_id"),
    ]:
        val = getattr(body, field)
        if val is not None and "****" not in val and val != "":
            apis[key] = val

    with open(config_path, "w", encoding="utf-8") as f:
        yaml.dump(raw, f, default_flow_style=False, allow_unicode=True)

    # Reload config
    global _config
    _config = {}

    return {"saved": True}


# ── Pipeline control ──────────────────────────────────────────────────────────

@app.post("/api/pipeline/run")
def run_pipeline_now(background_tasks: BackgroundTasks):
    if _pipeline_state["running"]:
        raise HTTPException(409, "Pipeline is already running")

    thread = threading.Thread(target=_run_pipeline_thread, daemon=True)
    thread.start()
    return {"started": True, "message": "Pipeline started in background"}


@app.get("/api/pipeline/status")
def pipeline_status():
    return {
        "running": _pipeline_state["running"],
        "started_at": _pipeline_state["started_at"],
        "last_run": _pipeline_state["last_run"],
        "last_status": _pipeline_state["last_status"],
    }


# ── Logs ──────────────────────────────────────────────────────────────────────

@app.get("/api/logs")
def get_logs(limit: int = Query(200, ge=1, le=1000)):
    return db.get_recent_logs(limit)


@app.get("/api/logs/stream")
async def stream_logs():
    """Server-Sent Events endpoint for real-time log streaming."""
    queue: asyncio.Queue = asyncio.Queue(maxsize=500)
    _sse_queues.append(queue)

    async def event_generator():
        try:
            yield "data: {\"level\":\"INFO\",\"message\":\"Connected to log stream\",\"time\":\"" + \
                  datetime.now().strftime("%H:%M:%S") + "\"}\n\n"
            while True:
                try:
                    entry = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield f"data: {entry}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"  # Keep-alive
        except asyncio.CancelledError:
            pass
        finally:
            if queue in _sse_queues:
                _sse_queues.remove(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ── Static files (SPA) ────────────────────────────────────────────────────────

static_dir = Path(__file__).parent / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/")
def index():
    index_path = static_dir / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return {"message": "YouTube Channel Monitor API", "docs": "/docs"}


@app.get("/{full_path:path}")
def spa_fallback(full_path: str):
    """Serve SPA for all non-API routes."""
    index_path = static_dir / "index.html"
    if index_path.exists() and not full_path.startswith("api"):
        return FileResponse(str(index_path))
    raise HTTPException(404, "Not found")


# ── Dev runner ────────────────────────────────────────────────────────────────

def run_server(host: str = "127.0.0.1", port: int = 8080, reload: bool = False):
    import uvicorn
    uvicorn.run(
        "web_server:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
    )


if __name__ == "__main__":
    run_server()
