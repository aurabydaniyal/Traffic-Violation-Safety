"""Hybrid traffic signal analyzer (Vision HSV classifier + 5-frame smoother + manual override)."""

from __future__ import annotations

from collections import Counter, deque
from typing import Any

import cv2
import numpy as np


class SignalStateSmoother:
    """5-frame sliding-window majority vote to eliminate single-frame glare flicker."""

    def __init__(self, window_size: int = 5) -> None:
        self._window: deque[str] = deque(maxlen=window_size)

    def reset(self) -> None:
        """Clear accumulated signal state history."""
        self._window.clear()

    def update(self, state: str) -> str:
        """Push a frame state and return the smoothed majority state."""
        if state not in {"RED", "YELLOW", "GREEN"}:
            return self.current_state

        self._window.append(state)
        counts = Counter(self._window)
        best_count = max(counts.values())
        # Break ties in favor of the most recent matching state
        for recent in reversed(self._window):
            if counts[recent] == best_count:
                return recent
        return state

    @property
    def current_state(self) -> str:
        if not self._window:
            return "UNKNOWN"
        counts = Counter(self._window)
        best_count = max(counts.values())
        for recent in reversed(self._window):
            if counts[recent] == best_count:
                return recent
        return "UNKNOWN"


def classify_traffic_light_crop(crop_bgr: np.ndarray, min_active_pixels: int = 12) -> str:
    """Classify a traffic light crop into RED, YELLOW, GREEN, or UNKNOWN via HSV zoning."""
    if crop_bgr is None or crop_bgr.size == 0:
        return "UNKNOWN"

    # Normalize vertical traffic light orientation to 32x96 (Top=Red, Middle=Yellow, Bottom=Green)
    resized = cv2.resize(crop_bgr, (32, 96), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)

    top_zone = hsv[0:32, :, :]
    mid_zone = hsv[32:64, :, :]
    bot_zone = hsv[64:96, :, :]

    # Red Mask: ((H <= 10) | (H >= 170)) & (S >= 110) & (V >= 130)
    h_top, s_top, v_top = top_zone[:, :, 0], top_zone[:, :, 1], top_zone[:, :, 2]
    red_mask = ((h_top <= 10) | (h_top >= 170)) & (s_top >= 110) & (v_top >= 130)

    # Yellow Mask: (15 <= H <= 34) & (S >= 110) & (V >= 130)
    h_mid, s_mid, v_mid = mid_zone[:, :, 0], mid_zone[:, :, 1], mid_zone[:, :, 2]
    yellow_mask = (h_mid >= 15) & (h_mid <= 34) & (s_mid >= 110) & (v_mid >= 130)

    # Green Mask: (40 <= H <= 92) & (S >= 95) & (V >= 120)
    h_bot, s_bot, v_bot = bot_zone[:, :, 0], bot_zone[:, :, 1], bot_zone[:, :, 2]
    green_mask = (h_bot >= 40) & (h_bot <= 92) & (s_bot >= 95) & (v_bot >= 120)

    scores = {
        "RED": int(np.count_nonzero(red_mask)),
        "YELLOW": int(np.count_nonzero(yellow_mask)),
        "GREEN": int(np.count_nonzero(green_mask)),
    }

    best_state = max(scores, key=scores.get)
    if scores[best_state] < min_active_pixels:
        return "UNKNOWN"
    return best_state


class SignalAnalyzer:
    """Resolves active traffic light phase across AUTO vision and manual overrides."""

    def __init__(self) -> None:
        self._smoother = SignalStateSmoother(window_size=5)

    def reset(self) -> None:
        """Reset temporal signal smoothing history."""
        self._smoother.reset()

    def analyze(
        self,
        frame: np.ndarray,
        traffic_lights: list[dict[str, Any]],
        signal_mode: str = "AUTO",
    ) -> dict[str, Any]:
        """Determine active signal state, source label, and chosen traffic-light bbox."""
        mode = (signal_mode or "AUTO").upper()

        if mode == "FORCE_RED":
            return {
                "state": "RED",
                "source": "MANUAL",
                "mode": mode,
                "bbox": None,
            }
        if mode == "FORCE_GREEN":
            return {
                "state": "GREEN",
                "source": "MANUAL",
                "mode": mode,
                "bbox": None,
            }

        # AUTO mode: pick highest-confidence detected traffic light
        if not traffic_lights:
            self._smoother.reset()
            return {
                "state": "UNKNOWN",
                "source": "AUTO",
                "mode": "AUTO",
                "bbox": None,
            }

        best_light = max(traffic_lights, key=lambda item: item["confidence"])
        x1, y1, x2, y2 = best_light["bbox"]
        crop = frame[y1:y2, x1:x2]
        raw_state = classify_traffic_light_crop(crop)

        if raw_state == "UNKNOWN":
            smoothed = self._smoother.current_state
        else:
            smoothed = self._smoother.update(raw_state)

        return {
            "state": smoothed,
            "source": "AUTO",
            "mode": "AUTO",
            "bbox": best_light["bbox"],
        }
