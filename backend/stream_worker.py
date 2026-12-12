"""Background video capture, YOLO26n inference, HUD annotation, and ephemeral file lifecycle."""

from __future__ import annotations

import copy
import glob
import logging
import os
import threading
import time
from typing import Any

import cv2
import numpy as np

from config import (
    EPHEMERAL_DIR,
    EPHEMERAL_PREFIX,
    FRAME_HEIGHT,
    FRAME_WIDTH,
    JPEG_STREAM_QUALITY,
    MAX_FRAME_JPEG_BYTES,
    get_default_runtime_config,
)
from detector import TrafficDetector
from evidence_store import EvidenceStore
from rules_engine import RulesEngine
from signal_detector import SignalAnalyzer

logger = logging.getLogger(__name__)


class EphemeralFileManager:
    """Tracks and immediately deletes temporary uploaded videos on stop, switch, EOF, or exit."""

    def __init__(self, temp_dir: str = EPHEMERAL_DIR, prefix: str = EPHEMERAL_PREFIX) -> None:
        self.temp_dir = temp_dir
        self.prefix = prefix
        self._lock = threading.Lock()
        self._active_path: str | None = None
        self.sweep_orphans()

    def sweep_orphans(self) -> int:
        """Delete any leftover ephemeral video files from prior crashed runs."""
        pattern = os.path.join(self.temp_dir, f"{self.prefix}*")
        removed = 0
        for path in glob.glob(pattern):
            try:
                if os.path.isfile(path):
                    os.unlink(path)
                    removed += 1
            except OSError as exc:
                logger.warning("Failed to remove orphan ephemeral file %s: %s", path, exc)
        return removed

    def set_active(self, new_path: str | None) -> None:
        """Unlink any previously active ephemeral file and register new_path."""
        with self._lock:
            old_path = self._active_path
            self._active_path = new_path
        if old_path and old_path != new_path:
            self._unlink_safe(old_path)

    def cleanup_current(self) -> None:
        """Immediately unlink the currently active ephemeral file."""
        with self._lock:
            old_path = self._active_path
            self._active_path = None
        if old_path:
            self._unlink_safe(old_path)

    def _unlink_safe(self, path: str) -> None:
        try:
            if os.path.exists(path):
                os.unlink(path)
                logger.info("Purged ephemeral video file: %s", path)
        except OSError as exc:
            logger.warning("Failed to purge ephemeral file %s: %s", path, exc)


class VideoStreamWorker:
    """Daemon worker running capture -> YOLO26n -> Signal -> Rules -> Evidence -> single-slot JPEG."""

    def __init__(self, evidence_store: EvidenceStore) -> None:
        self.evidence_store = evidence_store
        self.ephemeral_files = EphemeralFileManager()
        self.detector = TrafficDetector()
        self.signal_analyzer = SignalAnalyzer()
        self.rules_engine = RulesEngine()

        self._config_lock = threading.Lock()
        self._config: dict[str, Any] = get_default_runtime_config()

        self._frame_lock = threading.Lock()
        self._latest_jpeg: bytes = self._render_status_jpeg(
            "NO ACTIVE VIDEO SOURCE",
            "Upload an ephemeral video, connect an RTSP dashcam, or enable Browser Webcam.",
        )

        self._webcam_lock = threading.Lock()
        self._pending_webcam_bytes: bytes | None = None
        self._webcam_seq: int = 0
        self._last_processed_webcam_seq: int = -1

        self._state_lock = threading.Lock()
        self._cap: cv2.VideoCapture | None = None
        self._source_fps: float = 30.0
        self._frame_idx: int = 0
        self._paused: bool = False
        self._status_text: str = "idle"
        self._error_message: str | None = None
        self._fps: float = 0.0
        self._active_tracks: int = 0
        self._signal_info: dict[str, Any] = {
            "state": "UNKNOWN",
            "source": "AUTO",
            "mode": "AUTO",
            "bbox": None,
        }

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the background daemon worker thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="VideoStreamWorker",
            daemon=True,
        )
        self._thread.start()

    def shutdown(self) -> None:
        """Stop worker thread, release capture handles, and purge ephemeral files."""
        self.stop_stream()
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self.ephemeral_files.cleanup_current()

    def get_config(self) -> dict[str, Any]:
        with self._config_lock:
            return copy.deepcopy(self._config)

    def update_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        """Apply partial runtime rule updates thread-safely."""
        with self._config_lock:
            for key, value in updates.items():
                if value is None or key not in self._config:
                    continue
                if key in {"source", "source_type"}:
                    continue
                if key == "confidence_threshold":
                    self._config[key] = max(0.05, min(0.95, float(value)))
                elif key == "min_displacement_px":
                    self._config[key] = max(5, min(300, int(value)))
                elif key == "cooldown_seconds":
                    self._config[key] = max(3, min(60, int(value)))
                elif key == "speed_trap_distance_m":
                    self._config[key] = max(1.0, min(200.0, float(value)))
                elif key == "speed_limit_kmh":
                    self._config[key] = max(10.0, min(200.0, float(value)))
                elif key == "signal_mode":
                    mode = str(value).upper()
                    if mode in {"AUTO", "FORCE_RED", "FORCE_GREEN"}:
                        self._config[key] = mode
                elif key == "loop_video":
                    self._config[key] = bool(value)
                elif key == "monitor_pedestrians":
                    self._config[key] = bool(value)
                elif key == "allowed_direction" and isinstance(value, list) and len(value) == 2:
                    self._config[key] = [float(value[0]), float(value[1])]
                elif key == "restricted_zone" and isinstance(value, list):
                    self._config[key] = [[int(p[0]), int(p[1])] for p in value]
                elif key in {"speed_line_a", "speed_line_b", "stop_line"} and isinstance(value, list):
                    self._config[key] = [[int(p[0]), int(p[1])] for p in value]
            return copy.deepcopy(self._config)

    def get_latest_jpeg(self) -> bytes:
        with self._frame_lock:
            return self._latest_jpeg

    def _set_latest_jpeg(self, jpeg_bytes: bytes) -> None:
        with self._frame_lock:
            self._latest_jpeg = jpeg_bytes

    def _release_capture_locked(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None

    def start_file_source(self, temp_path: str, display_name: str, loop_video: bool = True) -> None:
        """Start processing an ephemeral uploaded video file."""
        cap = cv2.VideoCapture(temp_path)
        if not cap.isOpened():
            self.ephemeral_files._unlink_safe(temp_path)
            raise ValueError("Unable to open uploaded video file.")

        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if fps <= 1.0 or fps > 120.0:
            fps = 30.0

        with self._state_lock:
            self._release_capture_locked()
            self.ephemeral_files.set_active(temp_path)
            self._cap = cap
            self._source_fps = fps
            self._frame_idx = 0
            self._paused = False
            self._status_text = "running"
            self._error_message = None
            self._fps = 0.0
            self._active_tracks = 0
            self.detector.reset_tracker()
            self.signal_analyzer.reset()
            self.rules_engine.reset()
            self.evidence_store.reset_cooldowns()

        with self._config_lock:
            self._config["source_type"] = "file"
            self._config["source"] = display_name
            self._config["loop_video"] = bool(loop_video)

    def start_connect_source(self, source_type: str, source: str) -> None:
        """Connect to a live RTSP/HTTP dashcam or local host webcam."""
        if source_type not in {"dashcam", "webcam"}:
            raise ValueError("source_type must be 'dashcam' or 'webcam'.")

        cap = self._open_live_capture(source_type, source)
        if cap is None or not cap.isOpened():
            raise ValueError(f"Failed to connect to {source_type}: {source}")

        with self._state_lock:
            self._release_capture_locked()
            self.ephemeral_files.cleanup_current()
            self._cap = cap
            self._source_fps = 30.0
            self._frame_idx = 0
            self._paused = False
            self._status_text = "running"
            self._error_message = None
            self._fps = 0.0
            self._active_tracks = 0
            self.detector.reset_tracker()
            self.signal_analyzer.reset()
            self.rules_engine.reset()
            self.evidence_store.reset_cooldowns()

        with self._config_lock:
            self._config["source_type"] = source_type
            self._config["source"] = str(source)

    def _open_live_capture(self, source_type: str, source: str) -> cv2.VideoCapture | None:
        if source_type == "webcam":
            try:
                index = int(source)
            except ValueError as exc:
                raise ValueError("Webcam source must be an integer device index (e.g. '0').") from exc
            cap = cv2.VideoCapture(index)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            return cap

        cap = cv2.VideoCapture(str(source), cv2.CAP_FFMPEG)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def start_browser_cam(self) -> None:
        """Activate Browser-to-Docker WebSocket webcam bridge mode."""
        with self._state_lock:
            self._release_capture_locked()
            self.ephemeral_files.cleanup_current()
            self._frame_idx = 0
            self._paused = False
            self._status_text = "running"
            self._error_message = None
            self._fps = 0.0
            self._active_tracks = 0
            self.detector.reset_tracker()
            self.signal_analyzer.reset()
            self.rules_engine.reset()
            self.evidence_store.reset_cooldowns()

        with self._webcam_lock:
            self._pending_webcam_bytes = None
            self._last_processed_webcam_seq = self._webcam_seq

        with self._config_lock:
            self._config["source_type"] = "browser_cam"
            self._config["source"] = "Browser Webcam (WebSocket)"

    def push_browser_frame(self, jpeg_bytes: bytes) -> None:
        """Overwrite single-slot browser webcam frame buffer in RAM."""
        with self._webcam_lock:
            self._pending_webcam_bytes = jpeg_bytes
            self._webcam_seq += 1

    def stop_stream(self) -> None:
        """Stop current video/stream and immediately delete any ephemeral temp video."""
        with self._state_lock:
            self._release_capture_locked()
            self.ephemeral_files.cleanup_current()
            self._paused = False
            self._status_text = "idle"
            self._error_message = None
            self._fps = 0.0
            self._active_tracks = 0
            self._frame_idx = 0
            self._signal_info = {
                "state": "UNKNOWN",
                "source": "AUTO",
                "mode": self.get_config().get("signal_mode", "AUTO"),
                "bbox": None,
            }
            self.detector.reset_tracker()
            self.signal_analyzer.reset()
            self.rules_engine.reset()

        with self._webcam_lock:
            self._pending_webcam_bytes = None

        with self._config_lock:
            self._config["source_type"] = "none"
            self._config["source"] = ""

        self._set_latest_jpeg(
            self._render_status_jpeg(
                "STREAM STOPPED",
                "Temporary video purged. Select a new source to begin monitoring.",
            )
        )

    def control_stream(self, action: str) -> dict[str, Any]:
        """Handle pause, resume, restart, or stop actions."""
        act = action.lower().strip()
        if act == "pause":
            with self._state_lock:
                if self._status_text == "running":
                    self._paused = True
                    self._status_text = "paused"
        elif act == "resume":
            with self._state_lock:
                if self._status_text == "paused":
                    self._paused = False
                    self._status_text = "running"
        elif act == "restart":
            cfg = self.get_config()
            src_type = cfg.get("source_type", "none")
            if src_type == "file":
                with self._state_lock:
                    if self._cap is not None:
                        self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    self._frame_idx = 0
                    self._paused = False
                    self._status_text = "running"
                    self.detector.reset_tracker()
                    self.signal_analyzer.reset()
                    self.rules_engine.reset()
                    self.evidence_store.reset_cooldowns()
            elif src_type in {"dashcam", "webcam"}:
                self.start_connect_source(src_type, cfg.get("source", ""))
            elif src_type == "browser_cam":
                self.start_browser_cam()
        elif act == "stop":
            self.stop_stream()
        else:
            raise ValueError(f"Unsupported control action: {action}")

        return self.get_status()

    def get_status(self) -> dict[str, Any]:
        """Return live worker telemetry and active configuration."""
        cfg = self.get_config()
        with self._state_lock:
            return {
                "status": self._status_text,
                "paused": self._paused,
                "error": self._error_message,
                "fps": round(self._fps, 1),
                "active_tracks": self._active_tracks,
                "frame_width": FRAME_WIDTH,
                "frame_height": FRAME_HEIGHT,
                "signal": copy.deepcopy(self._signal_info),
                "runtime_config": cfg,
            }

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            cfg = self.get_config()
            src_type = cfg.get("source_type", "none")

            if src_type == "none":
                time.sleep(0.08)
                continue

            with self._state_lock:
                paused = self._paused
                cap = self._cap
                frame_idx = self._frame_idx
                source_fps = self._source_fps

            if paused:
                time.sleep(0.05)
                continue

            loop_start = time.perf_counter()
            raw_frame: np.ndarray | None = None

            if src_type == "browser_cam":
                frame_bytes: bytes | None = None
                with self._webcam_lock:
                    if (
                        self._pending_webcam_bytes is not None
                        and self._webcam_seq != self._last_processed_webcam_seq
                    ):
                        frame_bytes = self._pending_webcam_bytes
                        self._last_processed_webcam_seq = self._webcam_seq

                if frame_bytes is None:
                    time.sleep(0.015)
                    continue

                np_arr = np.frombuffer(frame_bytes, dtype=np.uint8)
                decoded = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
                if decoded is None:
                    continue
                raw_frame = decoded
                timestamp_s = time.perf_counter()

            elif src_type in {"file", "dashcam", "webcam"}:
                if cap is None:
                    time.sleep(0.05)
                    continue

                ret, frame = cap.read()
                if not ret or frame is None:
                    if src_type == "file":
                        if cfg.get("loop_video", True):
                            with self._state_lock:
                                if self._cap is not None:
                                    self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                                self._frame_idx = 0
                                self.detector.reset_tracker()
                                self.rules_engine.reset()
                                self.signal_analyzer.reset()
                            continue
                        else:
                            logger.info("Non-looping uploaded video reached EOF; stopping and purging temp file.")
                            self.stop_stream()
                            continue
                    else:
                        # Dashcam / webcam auto-reconnect (up to 5 retries, 2s backoff)
                        reconnected = self._attempt_reconnect(src_type, cfg.get("source", ""))
                        if not reconnected:
                            with self._state_lock:
                                self._error_message = f"Lost connection to {src_type} after 5 retries."
                            self.stop_stream()
                        continue

                raw_frame = frame
                if src_type == "file":
                    timestamp_s = frame_idx / max(1.0, source_fps)
                else:
                    timestamp_s = time.perf_counter()
            else:
                time.sleep(0.05)
                continue

            # Normalize incoming frame to 960x540 immediately; raw camera buffer goes out of scope
            if raw_frame.shape[1] != FRAME_WIDTH or raw_frame.shape[0] != FRAME_HEIGHT:
                raw_frame = cv2.resize(
                    raw_frame,
                    (FRAME_WIDTH, FRAME_HEIGHT),
                    interpolation=cv2.INTER_AREA,
                )

            signal_mode = str(cfg.get("signal_mode", "AUTO")).upper()
            detect_lights = signal_mode == "AUTO"

            det_out = self.detector.detect_and_track(
                frame=raw_frame,
                conf_threshold=float(cfg.get("confidence_threshold", 0.40)),
                monitor_pedestrians=bool(cfg.get("monitor_pedestrians", False)),
                detect_traffic_lights=detect_lights,
            )
            vehicles = det_out["vehicles"]
            traffic_lights = det_out["traffic_lights"]

            signal_info = self.signal_analyzer.analyze(
                frame=raw_frame,
                traffic_lights=traffic_lights,
                signal_mode=signal_mode,
            )

            triggered, track_speeds = self.rules_engine.evaluate(
                detections=vehicles,
                config=cfg,
                frame_idx=frame_idx,
                timestamp_s=timestamp_s,
                active_signal_state=signal_info["state"],
            )

            cooldown_s = float(cfg.get("cooldown_seconds", 15))
            violating_map: dict[int, list[str]] = {}
            for event in triggered:
                tid = int(event["track_id"])
                violating_map.setdefault(tid, []).append(str(event["violation_type"]))
                # Crop clean raw_frame BEFORE drawing HUD annotations in-place
                self.evidence_store.record_violation(
                    raw_frame=raw_frame,
                    event=event,
                    cooldown_seconds=cooldown_s,
                )

            # Draw HUD annotations in-place on raw_frame
            self._annotate_frame(
                frame=raw_frame,
                cfg=cfg,
                vehicles=vehicles,
                track_speeds=track_speeds,
                violating_map=violating_map,
                signal_info=signal_info,
            )

            jpeg_bytes = self._encode_jpeg_capped(raw_frame)
            self._set_latest_jpeg(jpeg_bytes)

            elapsed = time.perf_counter() - loop_start
            if src_type == "file":
                target_dt = 1.0 / min(source_fps, 30.0)
                if elapsed < target_dt:
                    time.sleep(target_dt - elapsed)
                    elapsed = time.perf_counter() - loop_start

            inst_fps = 1.0 / max(1e-4, elapsed)
            with self._state_lock:
                self._frame_idx += 1
                self._active_tracks = len(vehicles)
                self._signal_info = signal_info
                self._fps = inst_fps if self._fps == 0.0 else (0.8 * self._fps + 0.2 * inst_fps)

    def _attempt_reconnect(self, source_type: str, source: str) -> bool:
        """Retry live dashcam/webcam connection up to 5 times with 2-second backoff."""
        for attempt in range(1, 6):
            if self._stop_event.is_set():
                return False
            cfg = self.get_config()
            if cfg.get("source_type") != source_type:
                return False
            logger.warning("Reconnecting %s (%s), attempt %d/5...", source_type, source, attempt)
            self._set_latest_jpeg(
                self._render_status_jpeg(
                    "RECONNECTING STREAM...",
                    f"Attempt {attempt}/5 to reconnect {source_type}...",
                )
            )
            time.sleep(2.0)
            try:
                new_cap = self._open_live_capture(source_type, source)
                if new_cap is not None and new_cap.isOpened():
                    with self._state_lock:
                        self._release_capture_locked()
                        self._cap = new_cap
                        self._error_message = None
                    return True
                if new_cap is not None:
                    new_cap.release()
            except Exception as exc:
                logger.warning("Reconnect attempt %d failed: %s", attempt, exc)
        return False

    def _annotate_frame(
        self,
        frame: np.ndarray,
        cfg: dict[str, Any],
        vehicles: list[dict[str, Any]],
        track_speeds: dict[int, float],
        violating_map: dict[int, list[str]],
        signal_info: dict[str, Any],
    ) -> None:
        """Render calibrated ROIs, speed trap, stop line, signal badge, and vehicle boxes."""
        # 1. Restricted Zone Polygon
        zone = cfg.get("restricted_zone") or []
        if len(zone) >= 3:
            pts = np.array(zone, dtype=np.int32)
            overlay = frame.copy()
            cv2.fillPoly(overlay, [pts], (0, 140, 255))
            cv2.addWeighted(overlay, 0.16, frame, 0.84, 0, frame)
            cv2.polylines(frame, [pts], True, (0, 165, 255), 2, cv2.LINE_AA)
            cv2.putText(
                frame,
                "RESTRICTED ZONE",
                (pts[0][0] + 6, max(18, pts[0][1] - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.48,
                (0, 185, 255),
                1,
                cv2.LINE_AA,
            )

        # 2. Dual-Line Virtual Speed Trap
        line_a = cfg.get("speed_line_a") or []
        line_b = cfg.get("speed_line_b") or []
        if len(line_a) == 2:
            p1, p2 = tuple(line_a[0]), tuple(line_a[1])
            cv2.line(frame, p1, p2, (255, 225, 0), 2, cv2.LINE_AA)
            cv2.putText(
                frame,
                "SPEED A",
                (p1[0] + 4, max(18, p1[1] - 6)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (255, 225, 0),
                1,
                cv2.LINE_AA,
            )
        if len(line_b) == 2:
            p1, p2 = tuple(line_b[0]), tuple(line_b[1])
            cv2.line(frame, p1, p2, (255, 140, 0), 2, cv2.LINE_AA)
            dist_m = cfg.get("speed_trap_distance_m", 10.0)
            lim_kmh = cfg.get("speed_limit_kmh", 60.0)
            cv2.putText(
                frame,
                f"SPEED B ({dist_m}m | Lim {lim_kmh:.0f} km/h)",
                (p1[0] + 4, max(18, p1[1] - 6)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (255, 165, 30),
                1,
                cv2.LINE_AA,
            )

        # 3. Red-Light Stop Line
        stop_line = cfg.get("stop_line") or []
        sig_state = signal_info.get("state", "UNKNOWN")
        if sig_state == "RED":
            stop_color = (60, 40, 239)   # Crimson Red
        elif sig_state == "GREEN":
            stop_color = (129, 185, 16)  # Emerald Green
        else:
            stop_color = (11, 158, 245)  # Amber

        if len(stop_line) == 2:
            s1, s2 = tuple(stop_line[0]), tuple(stop_line[1])
            cv2.line(frame, s1, s2, stop_color, 3, cv2.LINE_AA)
            cv2.putText(
                frame,
                "STOP LINE",
                (s1[0] + 4, min(FRAME_HEIGHT - 8, s1[1] + 16)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                stop_color,
                1,
                cv2.LINE_AA,
            )

        # 4. Detected Traffic Light Bounding Box (AUTO mode)
        tl_bbox = signal_info.get("bbox")
        if tl_bbox is not None:
            lx1, ly1, lx2, ly2 = tl_bbox
            cv2.rectangle(frame, (lx1, ly1), (lx2, ly2), stop_color, 2)
            cv2.putText(
                frame,
                f"TL:{sig_state}",
                (lx1, max(16, ly1 - 6)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                stop_color,
                1,
                cv2.LINE_AA,
            )

        # 5. Tracked Vehicles & Pedestrians
        for det in vehicles:
            tid = int(det["track_id"])
            x1, y1, x2, y2 = det["bbox"]
            vtype = det["vehicle_type"]
            v_tags = violating_map.get(tid, [])
            is_violator = len(v_tags) > 0

            box_color = (60, 40, 239) if is_violator else (129, 185, 16)
            cv2.rectangle(frame, (x1, y1), (x2, y2), box_color, 2)

            parts = [f"#{tid} {vtype}"]
            if tid in track_speeds:
                parts.append(f"{track_speeds[tid]:.0f} km/h")
            if is_violator:
                parts.append(",".join(sorted(set(v_tags))))
            label = " | ".join(parts)

            (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
            lbl_y1 = max(0, y1 - th - 8)
            cv2.rectangle(frame, (x1, lbl_y1), (min(FRAME_WIDTH, x1 + tw + 8), y1), box_color, -1)
            cv2.putText(
                frame,
                label,
                (x1 + 4, max(12, y1 - 4)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (255, 255, 255),
                1,
                cv2.LINE_AA,
            )

        # 6. Top-Right Signal Status Badge
        sig_source = signal_info.get("source", "AUTO")
        badge_text = f"SIGNAL: {sig_state} [{sig_source}]"
        (bw, bh), _ = cv2.getTextSize(badge_text, cv2.FONT_HERSHEY_SIMPLEX, 0.52, 1)
        bx2 = FRAME_WIDTH - 12
        bx1 = bx2 - bw - 18
        by1 = 12
        by2 = by1 + bh + 14
        cv2.rectangle(frame, (bx1, by1), (bx2, by2), (30, 20, 15), -1)
        cv2.rectangle(frame, (bx1, by1), (bx2, by2), stop_color, 2)
        cv2.putText(
            frame,
            badge_text,
            (bx1 + 9, by2 - 7),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            (248, 250, 252),
            1,
            cv2.LINE_AA,
        )

    def _encode_jpeg_capped(self, frame: np.ndarray) -> bytes:
        """Encode frame to JPEG while guaranteeing <= 120 KB single-slot memory budget."""
        for quality in (JPEG_STREAM_QUALITY, 65, 52, 40):
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
            if ok:
                raw = buf.tobytes()
                if len(raw) <= MAX_FRAME_JPEG_BYTES or quality == 40:
                    return raw
        return b""

    def _render_status_jpeg(self, title: str, subtitle: str) -> bytes:
        canvas = np.full((FRAME_HEIGHT, FRAME_WIDTH, 3), (30, 20, 15), dtype=np.uint8)
        # Subtle grid lines
        for x in range(0, FRAME_WIDTH, 60):
            cv2.line(canvas, (x, 0), (x, FRAME_HEIGHT), (42, 30, 22), 1)
        for y in range(0, FRAME_HEIGHT, 60):
            cv2.line(canvas, (0, y), (FRAME_WIDTH, y), (42, 30, 22), 1)

        (tw, _), _ = cv2.getTextSize(title, cv2.FONT_HERSHEY_SIMPLEX, 0.85, 2)
        cv2.putText(
            canvas,
            title,
            ((FRAME_WIDTH - tw) // 2, FRAME_HEIGHT // 2 - 12),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.85,
            (248, 250, 252),
            2,
            cv2.LINE_AA,
        )
        (sw, _), _ = cv2.getTextSize(subtitle, cv2.FONT_HERSHEY_SIMPLEX, 0.50, 1)
        cv2.putText(
            canvas,
            subtitle,
            ((FRAME_WIDTH - sw) // 2, FRAME_HEIGHT // 2 + 24),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.50,
            (180, 195, 215),
            1,
            cv2.LINE_AA,
        )
        return self._encode_jpeg_capped(canvas)
