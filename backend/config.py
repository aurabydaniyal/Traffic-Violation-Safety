"""Configuration constants and default runtime rules for Traffic Violation Studio."""

from __future__ import annotations

import copy
import os
import tempfile
from pathlib import Path
from typing import Any

# Normalized processing frame resolution (16:9)
FRAME_WIDTH: int = 960
FRAME_HEIGHT: int = 540

# YOLO26 + ByteTrack model configuration
MODEL_NAME: str = "yolo26n.pt"
IMGSZ: int = 640
TRACKER_CONFIG: str = "bytetrack.yaml"

# COCO class IDs
VEHICLE_CLASS_MAP: dict[int, str] = {
    2: "car",
    3: "motorcycle",
    5: "bus",
    7: "truck",
}
PERSON_CLASS_ID: int = 0
TRAFFIC_LIGHT_CLASS_ID: int = 9

# Memory & ephemeral storage policies
EPHEMERAL_DIR: str = "/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir()
EPHEMERAL_PREFIX: str = "tvs_ephemeral_"
MAX_FRAME_JPEG_BYTES: int = 120 * 1024  # <= 120 KB single-slot frame cap
JPEG_STREAM_QUALITY: int = 78
JPEG_SNAPSHOT_QUALITY: int = 85

# Bounded tracking & disk storage caps
TRACK_HISTORY_MAXLEN: int = 25
PRUNE_INTERVAL_FRAMES: int = 100
STALE_TRACK_AGE_FRAMES: int = 120
MAX_STORAGE_MB: int = 500

# Persistent evidence paths (only snapshots, JSON, CSV)
BASE_DIR: Path = Path(__file__).resolve().parent
OUTPUTS_DIR: Path = BASE_DIR / "outputs"
SNAPSHOTS_DIR: Path = OUTPUTS_DIR / "snapshots"
VIOLATIONS_JSON_PATH: Path = OUTPUTS_DIR / "violations.json"
VIOLATIONS_CSV_PATH: Path = OUTPUTS_DIR / "violations.csv"

ALLOWED_VIDEO_EXTENSIONS: set[str] = {".mp4", ".avi", ".mov", ".mkv", ".webm"}

DEFAULT_RUNTIME_CONFIG: dict[str, Any] = {
    "source": "",
    "source_type": "none",          # "none" | "file" | "dashcam" | "webcam" | "browser_cam"
    "loop_video": True,
    "confidence_threshold": 0.40,
    "monitor_pedestrians": False,
    "allowed_direction": [0, 1],    # [0,1]=Down, [0,-1]=Up, [1,0]=Right, [-1,0]=Left
    "min_displacement_px": 25,
    "cooldown_seconds": 15,
    "restricted_zone": [[70, 330], [340, 330], [340, 490], [70, 490]],
    "speed_line_a": [[180, 260], [780, 260]],
    "speed_line_b": [[140, 410], [820, 410]],
    "speed_trap_distance_m": 10.0,
    "speed_limit_kmh": 60.0,
    "stop_line": [[160, 360], [800, 360]],
    "signal_mode": "AUTO",          # "AUTO" | "FORCE_RED" | "FORCE_GREEN"
}


def get_default_runtime_config() -> dict[str, Any]:
    """Return a deep copy of the default runtime configuration."""
    return copy.deepcopy(DEFAULT_RUNTIME_CONFIG)
