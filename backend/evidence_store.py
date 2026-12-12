"""Forensic snapshot watermarking, cooldown deduplication, and atomic JSON/CSV persistence."""

from __future__ import annotations

import csv
import json
import os
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from config import (
    JPEG_SNAPSHOT_QUALITY,
    MAX_STORAGE_MB,
    OUTPUTS_DIR,
    SNAPSHOTS_DIR,
    VIOLATIONS_CSV_PATH,
    VIOLATIONS_JSON_PATH,
)

CSV_FIELDNAMES: list[str] = [
    "id",
    "timestamp",
    "track_id",
    "vehicle_type",
    "violation_type",
    "confidence",
    "details",
    "measured_speed_kmh",
    "signal_state",
    "snapshot_url",
]


class EvidenceStore:
    """Thread-safe violation store with cooldown filtering and atomic file persistence."""

    def __init__(
        self,
        outputs_dir: Path = OUTPUTS_DIR,
        snapshots_dir: Path = SNAPSHOTS_DIR,
        json_path: Path = VIOLATIONS_JSON_PATH,
        csv_path: Path = VIOLATIONS_CSV_PATH,
        max_storage_mb: int = MAX_STORAGE_MB,
    ) -> None:
        self.outputs_dir = Path(outputs_dir)
        self.snapshots_dir = Path(snapshots_dir)
        self.json_path = Path(json_path)
        self.csv_path = Path(csv_path)
        self.max_storage_mb = max_storage_mb

        self._lock = threading.Lock()
        self._last_recorded: dict[tuple[int, str], float] = {}
        self._records: list[dict[str, Any]] = []
        self._next_id: int = 1

        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self._load_existing()

    def _load_existing(self) -> None:
        """Load existing violations.json if present so audit logs survive restarts."""
        if self.json_path.exists():
            try:
                data = json.loads(self.json_path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    self._records = data
                    max_id = max((int(item.get("id", 0)) for item in data), default=0)
                    self._next_id = max_id + 1
                    return
            except Exception:
                pass
        self._records = []
        self._next_id = 1
        self._flush_files_locked()

    def reset_cooldowns(self) -> None:
        """Reset anti-spam cooldown timers on stream restart or source switch."""
        with self._lock:
            self._last_recorded.clear()

    def _flush_files_locked(self) -> None:
        """Atomically persist violations.json and violations.csv via os.replace()."""
        json_tmp = self.json_path.with_suffix(".json.tmp")
        with open(json_tmp, "w", encoding="utf-8") as jf:
            json.dump(self._records, jf, indent=2)
        os.replace(json_tmp, self.json_path)

        csv_tmp = self.csv_path.with_suffix(".csv.tmp")
        with open(csv_tmp, "w", encoding="utf-8", newline="") as cf:
            writer = csv.DictWriter(cf, fieldnames=CSV_FIELDNAMES)
            writer.writeheader()
            for rec in self._records:
                writer.writerow({key: rec.get(key, "") for key in CSV_FIELDNAMES})
        os.replace(csv_tmp, self.csv_path)

    def _create_forensic_snapshot(
        self,
        raw_frame: np.ndarray,
        bbox: list[int],
        violation_type: str,
        track_id: int,
        vehicle_type: str,
        footer_detail: str,
        iso_timestamp: str,
    ) -> np.ndarray:
        """Crop violator with 16 px padding and append a 34 px dark-slate forensic footer."""
        h, w = raw_frame.shape[:2]
        x1, y1, x2, y2 = bbox
        pad = 16
        cx1 = max(0, x1 - pad)
        cy1 = max(0, y1 - pad)
        cx2 = min(w, x2 + pad)
        cy2 = min(h, y2 + pad)

        crop = raw_frame[cy1:cy2, cx1:cx2]
        if crop.size == 0:
            crop = raw_frame

        crop_h, crop_w = crop.shape[:2]
        footer_text = (
            f"{violation_type} | ID #{track_id} ({vehicle_type.upper()}) | "
            f"{footer_detail} | {iso_timestamp}"
        )

        # Ensure canvas is wide enough so the forensic banner text stays crisp and unclipped
        min_canvas_w = 620
        canvas_w = max(crop_w, min_canvas_w)
        footer_h = 34
        total_h = crop_h + footer_h

        # Dark slate #0F172A in BGR is (42, 23, 15)
        canvas = np.full((total_h, canvas_w, 3), (42, 23, 15), dtype=np.uint8)
        x_offset = (canvas_w - crop_w) // 2
        canvas[0:crop_h, x_offset : x_offset + crop_w] = crop

        # Subtle top border line for the footer bar (amber accent)
        cv2.line(canvas, (0, crop_h), (canvas_w, crop_h), (11, 158, 245), 2)

        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 0.44
        thickness = 1
        text_size, _ = cv2.getTextSize(footer_text, font, font_scale, thickness)
        if text_size[0] > canvas_w - 20:
            font_scale = max(0.32, font_scale * ((canvas_w - 20) / max(1, text_size[0])))

        text_y = crop_h + 23
        cv2.putText(
            canvas,
            footer_text,
            (10, text_y),
            font,
            font_scale,
            (248, 250, 252),
            thickness,
            cv2.LINE_AA,
        )
        return canvas

    def enforce_storage_cap(self, max_mb: int | None = None) -> int:
        """Delete oldest snapshot JPEGs if total snapshot folder size exceeds max_mb."""
        cap_bytes = (max_mb if max_mb is not None else self.max_storage_mb) * 1024 * 1024
        jpg_files = sorted(
            (p for p in self.snapshots_dir.glob("*.jpg") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
        )
        total_bytes = sum(p.stat().st_size for p in jpg_files)
        removed = 0
        for p in jpg_files:
            if total_bytes <= cap_bytes:
                break
            size = p.stat().st_size
            try:
                p.unlink()
                total_bytes -= size
                removed += 1
            except FileNotFoundError:
                pass
        return removed

    def record_violation(
        self,
        raw_frame: np.ndarray,
        event: dict[str, Any],
        cooldown_seconds: float = 15.0,
    ) -> dict[str, Any] | None:
        """Record a violation if outside cooldown window, save snapshot, and flush JSON/CSV."""
        track_id = int(event["track_id"])
        violation_type = str(event["violation_type"])
        now_mono = time.monotonic()

        with self._lock:
            key = (track_id, violation_type)
            last_t = self._last_recorded.get(key)
            if last_t is not None and (now_mono - last_t) < float(cooldown_seconds):
                return None
            self._last_recorded[key] = now_mono

            now_dt = datetime.now()
            iso_ts = now_dt.strftime("%Y-%m-%dT%H:%M:%S")
            compact_ts = now_dt.strftime("%Y%m%d_%H%M%S")
            millis = f"{now_dt.microsecond // 1000:03d}"

            filename = f"{violation_type.lower()}_id{track_id}_{compact_ts}_{millis}.jpg"
            snap_path = self.snapshots_dir / filename

            forensic_img = self._create_forensic_snapshot(
                raw_frame=raw_frame,
                bbox=event["bbox"],
                violation_type=violation_type,
                track_id=track_id,
                vehicle_type=str(event["vehicle_type"]),
                footer_detail=str(event.get("footer_detail", "")),
                iso_timestamp=iso_ts,
            )

            cv2.imwrite(
                str(snap_path),
                forensic_img,
                [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_SNAPSHOT_QUALITY],
            )
            self.enforce_storage_cap()

            record = {
                "id": self._next_id,
                "timestamp": iso_ts,
                "track_id": track_id,
                "vehicle_type": str(event["vehicle_type"]),
                "violation_type": violation_type,
                "confidence": round(float(event["confidence"]), 2),
                "details": str(event.get("details", "")),
                "measured_speed_kmh": event.get("measured_speed_kmh"),
                "signal_state": str(event.get("signal_state", "UNKNOWN")),
                "snapshot_url": f"/snapshots/{filename}",
            }
            self._next_id += 1
            self._records.append(record)
            self._flush_files_locked()
            return record

    def get_summary(self) -> dict[str, Any]:
        """Compute aggregate violation statistics."""
        with self._lock:
            by_type = Counter(rec.get("violation_type", "UNKNOWN") for rec in self._records)
            by_vehicle = Counter(rec.get("vehicle_type", "unknown") for rec in self._records)
            return {
                "total": len(self._records),
                "by_type": {
                    "WRONG_WAY": by_type.get("WRONG_WAY", 0),
                    "RESTRICTED_ZONE": by_type.get("RESTRICTED_ZONE", 0),
                    "OVERSPEEDING": by_type.get("OVERSPEEDING", 0),
                    "RED_LIGHT_JUMP": by_type.get("RED_LIGHT_JUMP", 0),
                },
                "by_vehicle": dict(by_vehicle),
            }

    def get_violations_payload(self) -> dict[str, Any]:
        """Return newest-first violation records and summary counts."""
        with self._lock:
            violations = list(reversed(self._records))
        return {
            "violations": violations,
            "summary": self.get_summary(),
        }

    def clear_all(self) -> None:
        """Delete all violation records and snapshot images."""
        with self._lock:
            self._records.clear()
            self._last_recorded.clear()
            self._next_id = 1
            for jpg in self.snapshots_dir.glob("*.jpg"):
                try:
                    jpg.unlink()
                except FileNotFoundError:
                    pass
            self._flush_files_locked()
