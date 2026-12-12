"""FastAPI backend serving MJPEG stream, WebSocket webcam bridge, rules config, and evidence APIs."""

from __future__ import annotations

import asyncio
import atexit
import logging
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from config import (
    ALLOWED_VIDEO_EXTENSIONS,
    EPHEMERAL_DIR,
    EPHEMERAL_PREFIX,
    SNAPSHOTS_DIR,
    VIOLATIONS_CSV_PATH,
    VIOLATIONS_JSON_PATH,
)
from evidence_store import EvidenceStore
from stream_worker import VideoStreamWorker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

evidence_store = EvidenceStore()
worker = VideoStreamWorker(evidence_store=evidence_store)
atexit.register(worker.shutdown)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    worker.ephemeral_files.sweep_orphans()
    worker.start()
    logger.info("Traffic Violation Studio backend started.")
    try:
        yield
    finally:
        logger.info("Shutting down Traffic Violation Studio backend...")
        worker.shutdown()


app = FastAPI(
    title="Live Traffic & Safety Violation Studio API",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/snapshots", StaticFiles(directory=str(SNAPSHOTS_DIR)), name="snapshots")


class ConnectSourceRequest(BaseModel):
    source_type: str = Field(..., pattern="^(dashcam|webcam)$")
    source: str


class StreamControlRequest(BaseModel):
    action: str = Field(..., pattern="^(pause|resume|restart|stop)$")


class ConfigUpdateRequest(BaseModel):
    loop_video: bool | None = None
    confidence_threshold: float | None = None
    monitor_pedestrians: bool | None = None
    allowed_direction: list[float] | None = None
    min_displacement_px: int | None = None
    cooldown_seconds: int | None = None
    restricted_zone: list[list[int]] | None = None
    speed_line_a: list[list[int]] | None = None
    speed_line_b: list[list[int]] | None = None
    speed_trap_distance_m: float | None = None
    speed_limit_kmh: float | None = None
    stop_line: list[list[int]] | None = None
    signal_mode: str | None = None


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/status")
def get_status() -> dict[str, Any]:
    status = worker.get_status()
    status["summary"] = evidence_store.get_summary()
    return status


@app.get("/api/video_feed")
async def video_feed() -> StreamingResponse:
    async def frame_generator():
        while True:
            jpeg_bytes = worker.get_latest_jpeg()
            if jpeg_bytes:
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n" + jpeg_bytes + b"\r\n"
                )
            await asyncio.sleep(0.033)

    return StreamingResponse(
        frame_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
        },
    )


@app.post("/api/source/upload")
async def upload_video(
    file: UploadFile = File(...),
    loop_video: bool = Form(True),
) -> dict[str, Any]:
    filename = file.filename or "upload.mp4"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_VIDEO_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported video format '{ext}'. Allowed: {sorted(ALLOWED_VIDEO_EXTENSIONS)}",
        )

    temp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=EPHEMERAL_PREFIX,
            suffix=ext,
            dir=EPHEMERAL_DIR,
            delete=False,
        ) as tmp:
            temp_path = tmp.name
            while True:
                chunk = await file.read(65536)
                if not chunk:
                    break
                tmp.write(chunk)
    except Exception as exc:
        if temp_path and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError:
                pass
        raise HTTPException(status_code=500, detail=f"Failed to stream upload: {exc}") from exc
    finally:
        await file.close()

    try:
        worker.start_file_source(temp_path=temp_path, display_name=filename, loop_video=loop_video)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "message": "Ephemeral video stream started.",
        "ephemeral_path": temp_path,
        "status": worker.get_status(),
    }


@app.post("/api/source/connect")
def connect_source(payload: ConnectSourceRequest) -> dict[str, Any]:
    try:
        worker.start_connect_source(source_type=payload.source_type, source=payload.source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": f"Connected to {payload.source_type}.", "status": worker.get_status()}


@app.websocket("/ws/webcam")
async def webcam_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    worker.start_browser_cam()
    logger.info("Browser webcam WebSocket connected.")
    try:
        while True:
            data = await websocket.receive_bytes()
            if data:
                worker.push_browser_frame(data)
    except WebSocketDisconnect:
        logger.info("Browser webcam WebSocket disconnected.")
    except Exception as exc:
        logger.warning("Browser webcam WebSocket error: %s", exc)
    finally:
        cfg = worker.get_config()
        if cfg.get("source_type") == "browser_cam":
            worker.stop_stream()


@app.post("/api/stream/control")
def stream_control(payload: StreamControlRequest) -> dict[str, Any]:
    try:
        status = worker.control_stream(payload.action)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": status}


@app.post("/api/config")
def update_config(payload: ConfigUpdateRequest) -> dict[str, Any]:
    updates = payload.model_dump(exclude_none=True)
    updated = worker.update_config(updates)
    return {"runtime_config": updated}


@app.get("/api/violations")
def get_violations() -> dict[str, Any]:
    return evidence_store.get_violations_payload()


@app.delete("/api/violations")
def clear_violations() -> dict[str, str]:
    evidence_store.clear_all()
    return {"message": "All violation records and snapshots cleared."}


@app.get("/api/export/csv")
def export_csv() -> FileResponse:
    if not VIOLATIONS_CSV_PATH.exists():
        evidence_store.get_violations_payload()
    return FileResponse(
        path=str(VIOLATIONS_CSV_PATH),
        media_type="text/csv",
        filename="violations.csv",
    )


@app.get("/api/export/json")
def export_json() -> FileResponse:
    if not VIOLATIONS_JSON_PATH.exists():
        evidence_store.get_violations_payload()
    return FileResponse(
        path=str(VIOLATIONS_JSON_PATH),
        media_type="application/json",
        filename="violations.json",
    )
