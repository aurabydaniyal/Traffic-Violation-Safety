"""Ultralytics YOLO26n + ByteTrack object detection and tracking wrapper."""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
from ultralytics import YOLO

from config import (
    IMGSZ,
    MODEL_NAME,
    PERSON_CLASS_ID,
    TRACKER_CONFIG,
    TRAFFIC_LIGHT_CLASS_ID,
    VEHICLE_CLASS_MAP,
)

logger = logging.getLogger(__name__)


class TrafficDetector:
    """Single-model YOLO26n + ByteTrack detector for vehicles, pedestrians, and traffic lights."""

    def __init__(self, model_name: str = MODEL_NAME) -> None:
        logger.info("Loading YOLO model '%s'...", model_name)
        self.model = YOLO(model_name)
        logger.info("YOLO model '%s' loaded successfully.", model_name)

    def reset_tracker(self) -> None:
        """Reset ByteTrack internal state when switching or restarting a video stream."""
        predictor = getattr(self.model, "predictor", None)
        if predictor is not None and hasattr(predictor, "trackers"):
            for tracker in predictor.trackers:
                if hasattr(tracker, "reset"):
                    tracker.reset()
            predictor.trackers = []

    def detect_and_track(
        self,
        frame: np.ndarray,
        conf_threshold: float = 0.40,
        monitor_pedestrians: bool = False,
        detect_traffic_lights: bool = True,
    ) -> dict[str, list[dict[str, Any]]]:
        """Run NMS-free YOLO26n + ByteTrack inference on a single normalized frame."""
        active_classes = list(VEHICLE_CLASS_MAP.keys())
        if monitor_pedestrians:
            active_classes.append(PERSON_CLASS_ID)
        if detect_traffic_lights:
            active_classes.append(TRAFFIC_LIGHT_CLASS_ID)

        results = self.model.track(
            source=frame,
            persist=True,
            tracker=TRACKER_CONFIG,
            classes=active_classes,
            conf=float(conf_threshold),
            imgsz=IMGSZ,
            verbose=False,
        )

        vehicles: list[dict[str, Any]] = []
        traffic_lights: list[dict[str, Any]] = []

        if not results or results[0].boxes is None or len(results[0].boxes) == 0:
            return {"vehicles": vehicles, "traffic_lights": traffic_lights}

        boxes = results[0].boxes
        xyxy_list = boxes.xyxy.cpu().numpy()
        cls_list = boxes.cls.cpu().numpy().astype(int)
        conf_list = boxes.conf.cpu().numpy()
        id_list = boxes.id.cpu().numpy().astype(int) if boxes.id is not None else None

        h, w = frame.shape[:2]

        for idx, (coords, cls_id, conf) in enumerate(zip(xyxy_list, cls_list, conf_list)):
            x1 = int(max(0, min(w - 1, round(float(coords[0])))))
            y1 = int(max(0, min(h - 1, round(float(coords[1])))))
            x2 = int(max(0, min(w - 1, round(float(coords[2])))))
            y2 = int(max(0, min(h - 1, round(float(coords[3])))))

            if x2 <= x1 or y2 <= y1:
                continue

            if cls_id == TRAFFIC_LIGHT_CLASS_ID:
                traffic_lights.append(
                    {
                        "confidence": round(float(conf), 3),
                        "bbox": [x1, y1, x2, y2],
                    }
                )
                continue

            if id_list is None:
                continue

            track_id = int(id_list[idx])
            if cls_id in VEHICLE_CLASS_MAP:
                label = VEHICLE_CLASS_MAP[cls_id]
            elif cls_id == PERSON_CLASS_ID and monitor_pedestrians:
                label = "person"
            else:
                continue

            cx = (x1 + x2) // 2
            cy = (y1 + y2) // 2

            vehicles.append(
                {
                    "track_id": track_id,
                    "class_id": int(cls_id),
                    "vehicle_type": label,
                    "confidence": round(float(conf), 3),
                    "bbox": [x1, y1, x2, y2],
                    "center": (cx, cy),
                    "bottom_center": (cx, y2),
                }
            )

        return {"vehicles": vehicles, "traffic_lights": traffic_lights}
