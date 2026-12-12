"""Concurrent traffic violation rules engine with bounded tracking state."""

from __future__ import annotations

import math
from collections import deque
from typing import Any

import cv2
import numpy as np

from config import (
    PRUNE_INTERVAL_FRAMES,
    STALE_TRACK_AGE_FRAMES,
    TRACK_HISTORY_MAXLEN,
)


def _orientation(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> float:
    """2D cross product orientation of ordered triplet (p, q, r)."""
    return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])


def _on_segment(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> bool:
    """Check if collinear point q lies on closed segment pr."""
    return (
        min(p[0], r[0]) - 1e-6 <= q[0] <= max(p[0], r[0]) + 1e-6
        and min(p[1], r[1]) - 1e-6 <= q[1] <= max(p[1], r[1]) + 1e-6
    )


def segment_intersection_alpha(
    p1: tuple[float, float],
    p2: tuple[float, float],
    q1: tuple[float, float],
    q2: tuple[float, float],
) -> float | None:
    """Return interpolation factor alpha in [0, 1] along p1->p2 if segments intersect, else None."""
    r_x = p2[0] - p1[0]
    r_y = p2[1] - p1[1]
    s_x = q2[0] - q1[0]
    s_y = q2[1] - q1[1]

    denom = r_x * s_y - r_y * s_x
    qp_x = q1[0] - p1[0]
    qp_y = q1[1] - p1[1]

    if abs(denom) < 1e-9:
        # Parallel or collinear segments
        if abs(qp_x * r_y - qp_y * r_x) > 1e-6:
            return None
        if _on_segment(p1, q1, p2) or _on_segment(p1, q2, p2) or _on_segment(q1, p1, q2):
            return 0.5
        return None

    t = (qp_x * s_y - qp_y * s_x) / denom
    u = (qp_x * r_y - qp_y * r_x) / denom

    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return float(t)
    return None


class RulesEngine:
    """Evaluates Wrong-Way, Restricted Zone, Dual-Line Speed Trap, and Red-Light Jump rules."""

    def __init__(self) -> None:
        self.center_history: dict[int, deque[tuple[int, int]]] = {}
        self.prev_bottom: dict[int, tuple[tuple[int, int], float]] = {}
        self.speed_state: dict[int, dict[str, Any]] = {}
        self.last_seen_frame: dict[int, int] = {}

    def reset(self) -> None:
        """Clear all per-track state when switching or restarting a stream."""
        self.center_history.clear()
        self.prev_bottom.clear()
        self.speed_state.clear()
        self.last_seen_frame.clear()

    def prune_stale_tracks(self, current_frame_idx: int, max_age_frames: int = STALE_TRACK_AGE_FRAMES) -> int:
        """Remove tracking state for IDs unseen for more than max_age_frames."""
        stale_ids = [
            tid
            for tid, last_frame in self.last_seen_frame.items()
            if (current_frame_idx - last_frame) > max_age_frames
        ]
        for tid in stale_ids:
            self.center_history.pop(tid, None)
            self.prev_bottom.pop(tid, None)
            self.speed_state.pop(tid, None)
            self.last_seen_frame.pop(tid, None)
        return len(stale_ids)

    def evaluate(
        self,
        detections: list[dict[str, Any]],
        config: dict[str, Any],
        frame_idx: int,
        timestamp_s: float,
        active_signal_state: str,
    ) -> tuple[list[dict[str, Any]], dict[int, float]]:
        """Evaluate all enabled rules for current frame detections.

        Returns:
            triggered_violations: list of violation event dicts for EvidenceStore.
            track_speeds: mapping of track_id -> estimated_speed_kmh for live HUD rendering.
        """
        if frame_idx > 0 and frame_idx % PRUNE_INTERVAL_FRAMES == 0:
            self.prune_stale_tracks(frame_idx)

        allowed_dir = config.get("allowed_direction", [0, 1])
        ux, uy = float(allowed_dir[0]), float(allowed_dir[1])
        dir_norm = math.hypot(ux, uy)
        if dir_norm > 0:
            ux /= dir_norm
            uy /= dir_norm

        min_disp = float(config.get("min_displacement_px", 25))
        zone_pts = config.get("restricted_zone") or []
        zone_poly = (
            np.array(zone_pts, dtype=np.int32)
            if len(zone_pts) >= 3
            else None
        )

        line_a = config.get("speed_line_a") or []
        line_b = config.get("speed_line_b") or []
        has_speed_trap = len(line_a) == 2 and len(line_b) == 2
        trap_distance_m = max(1.0, float(config.get("speed_trap_distance_m", 10.0)))
        speed_limit_kmh = max(1.0, float(config.get("speed_limit_kmh", 60.0)))

        stop_line = config.get("stop_line") or []
        has_stop_line = len(stop_line) == 2

        triggered: list[dict[str, Any]] = []
        track_speeds: dict[int, float] = {}

        for det in detections:
            tid = int(det["track_id"])
            cx, cy = det["center"]
            bx, by = det["bottom_center"]
            conf = float(det["confidence"])
            vehicle_type = det["vehicle_type"]
            bbox = det["bbox"]

            self.last_seen_frame[tid] = frame_idx

            # Maintain bounded rolling center trajectory
            history = self.center_history.get(tid)
            if history is None:
                history = deque(maxlen=TRACK_HISTORY_MAXLEN)
                self.center_history[tid] = history
            history.append((cx, cy))

            # 1. Wrong-Way Direction Detection
            if len(history) >= 8 and dir_norm > 0:
                x0, y0 = history[0]
                x1, y1 = history[-1]
                dx = float(x1 - x0)
                dy = float(y1 - y0)
                disp = math.hypot(dx, dy)
                if disp >= min_disp:
                    dot = dx * ux + dy * uy
                    if dot < 0:
                        triggered.append(
                            {
                                "track_id": tid,
                                "vehicle_type": vehicle_type,
                                "violation_type": "WRONG_WAY",
                                "confidence": conf,
                                "bbox": bbox,
                                "details": f"Opposite flow (Conf: {int(round(conf * 100))}%)",
                                "footer_detail": f"CONF: {int(round(conf * 100))}%",
                                "measured_speed_kmh": None,
                                "signal_state": active_signal_state,
                            }
                        )

            # 2. Restricted Zone Intrusion
            if zone_poly is not None:
                inside = cv2.pointPolygonTest(zone_poly, (float(bx), float(by)), False)
                if inside >= 0:
                    triggered.append(
                        {
                            "track_id": tid,
                            "vehicle_type": vehicle_type,
                            "violation_type": "RESTRICTED_ZONE",
                            "confidence": conf,
                            "bbox": bbox,
                            "details": f"Zone intrusion (Conf: {int(round(conf * 100))}%)",
                            "footer_detail": f"CONF: {int(round(conf * 100))}%",
                            "measured_speed_kmh": None,
                            "signal_state": active_signal_state,
                        }
                    )

            # Segment-crossing rules require previous bottom-center point
            prev_entry = self.prev_bottom.get(tid)
            state = self.speed_state.setdefault(
                tid,
                {
                    "crossed_a_time": None,
                    "crossed_b_time": None,
                    "estimated_speed_kmh": None,
                },
            )

            if prev_entry is not None:
                prev_pt, prev_t = prev_entry
                curr_pt = (bx, by)

                # 3. Dual-Line Virtual Speed Trap
                if has_speed_trap:
                    a1 = (float(line_a[0][0]), float(line_a[0][1]))
                    a2 = (float(line_a[1][0]), float(line_a[1][1]))
                    b1 = (float(line_b[0][0]), float(line_b[0][1]))
                    b2 = (float(line_b[1][0]), float(line_b[1][1]))

                    alpha_a = segment_intersection_alpha(prev_pt, curr_pt, a1, a2)
                    if alpha_a is not None and state["crossed_a_time"] is None:
                        state["crossed_a_time"] = prev_t + alpha_a * (timestamp_s - prev_t)

                    alpha_b = segment_intersection_alpha(prev_pt, curr_pt, b1, b2)
                    if alpha_b is not None and state["crossed_b_time"] is None:
                        state["crossed_b_time"] = prev_t + alpha_b * (timestamp_s - prev_t)

                    t_a = state["crossed_a_time"]
                    t_b = state["crossed_b_time"]
                    if t_a is not None and t_b is not None and state["estimated_speed_kmh"] is None:
                        dt = abs(t_b - t_a)
                        if dt >= 0.08:
                            speed_kmh = (trap_distance_m / dt) * 3.6
                            state["estimated_speed_kmh"] = round(speed_kmh, 1)
                            if speed_kmh > speed_limit_kmh:
                                triggered.append(
                                    {
                                        "track_id": tid,
                                        "vehicle_type": vehicle_type,
                                        "violation_type": "OVERSPEEDING",
                                        "confidence": conf,
                                        "bbox": bbox,
                                        "details": f"{speed_kmh:.0f} km/h (Limit: {speed_limit_kmh:.0f} km/h)",
                                        "footer_detail": f"{speed_kmh:.0f} KM/H (LIMIT {speed_limit_kmh:.0f})",
                                        "measured_speed_kmh": round(speed_kmh, 1),
                                        "signal_state": active_signal_state,
                                    }
                                )

                # 4. Red-Light Stop-Line Tripwire
                if has_stop_line and active_signal_state == "RED":
                    s1 = (float(stop_line[0][0]), float(stop_line[0][1]))
                    s2 = (float(stop_line[1][0]), float(stop_line[1][1]))
                    alpha_s = segment_intersection_alpha(prev_pt, curr_pt, s1, s2)
                    if alpha_s is not None:
                        step_dx = float(curr_pt[0] - prev_pt[0])
                        step_dy = float(curr_pt[1] - prev_pt[1])
                        forward_dot = step_dx * ux + step_dy * uy if dir_norm > 0 else 1.0
                        if forward_dot >= 0:
                            triggered.append(
                                {
                                    "track_id": tid,
                                    "vehicle_type": vehicle_type,
                                    "violation_type": "RED_LIGHT_JUMP",
                                    "confidence": conf,
                                    "bbox": bbox,
                                    "details": "Crossed stop line on RED signal",
                                    "footer_detail": "SIGNAL: RED",
                                    "measured_speed_kmh": state.get("estimated_speed_kmh"),
                                    "signal_state": active_signal_state,
                                }
                            )

            if state.get("estimated_speed_kmh") is not None:
                track_speeds[tid] = float(state["estimated_speed_kmh"])

            self.prev_bottom[tid] = ((bx, by), timestamp_s)

        return triggered, track_speeds
