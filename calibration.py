"""
Calibration & Coordinate Mapping Module for AIRWRITE.

Handles:
- Persisting calibration settings (camera, ROI, sensitivity, perspective warp, display target)
- Coordinate mapping from raw normalized webcam coordinates [0..1] to whiteboard coordinates [0..1]
- Optional 4-point OpenCV perspective transformation for angled webcams or wall alignment
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import cv2
except ImportError:
    cv2 = None
import numpy as np


BASE_DIR = Path(__file__).resolve().parent
_IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
CONFIG_PATH = (Path("/tmp/airwrite") if _IS_VERCEL else BASE_DIR) / "calibration_config.json"

DEFAULT_CONFIG: Dict[str, Any] = {
    "camera_index": 0,
    "mirror_x": True,
    "display_target": "projector",  # "laptop" or "projector"
    "projector_monitor_index": 1,
    "roi": {
        "x_min": 0.12,
        "y_min": 0.12,
        "x_max": 0.88,
        "y_max": 0.88,
    },
    "perspective_enabled": False,
    "perspective_points": [
        [0.12, 0.12],  # top-left
        [0.88, 0.12],  # top-right
        [0.88, 0.88],  # bottom-right
        [0.12, 0.88],  # bottom-left
    ],
    "sensitivity": 1.0,       # 0.4 .. 2.0 (affects pinch threshold & responsiveness)
    "pinch_threshold": 0.36,  # normalized thumb-index distance ratio
    "smoothing": 0.65,        # 0.0 (raw/fast) .. 1.0 (very smooth)
    "canvas_width": 1920,
    "canvas_height": 1080,
}


class CalibrationManager:
    """Thread-safe calibration store and coordinate mapper."""

    def __init__(self, config_path: Path = CONFIG_PATH) -> None:
        self._path = Path(config_path)
        self._lock = threading.RLock()
        self._config: Dict[str, Any] = self._deep_copy(DEFAULT_CONFIG)
        self._homography: Optional[np.ndarray] = None
        self.load()

    @staticmethod
    def _deep_copy(data: Dict[str, Any]) -> Dict[str, Any]:
        return json.loads(json.dumps(data))

    def load(self) -> Dict[str, Any]:
        with self._lock:
            if self._path.exists():
                try:
                    raw = json.loads(self._path.read_text(encoding="utf-8"))
                    merged = self._deep_copy(DEFAULT_CONFIG)
                    for key, val in raw.items():
                        if key == "roi" and isinstance(val, dict):
                            merged["roi"].update(val)
                        else:
                            merged[key] = val
                    self._config = self._sanitize(merged)
                except (OSError, json.JSONDecodeError):
                    self._config = self._deep_copy(DEFAULT_CONFIG)
            self._rebuild_homography()
            return self.get_config()

    def save(self) -> Dict[str, Any]:
        with self._lock:
            self._path.write_text(
                json.dumps(self._config, indent=2),
                encoding="utf-8",
            )
            return self.get_config()

    def reset(self) -> Dict[str, Any]:
        with self._lock:
            self._config = self._deep_copy(DEFAULT_CONFIG)
            self._rebuild_homography()
            self.save()
            return self.get_config()

    def get_config(self) -> Dict[str, Any]:
        with self._lock:
            return self._deep_copy(self._config)

    def update(self, patch: Dict[str, Any], persist: bool = True) -> Dict[str, Any]:
        with self._lock:
            updated = self._deep_copy(self._config)
            for key, val in patch.items():
                if key == "roi" and isinstance(val, dict):
                    updated["roi"].update(val)
                elif key in updated:
                    updated[key] = val
            self._config = self._sanitize(updated)
            self._rebuild_homography()
            if persist:
                self.save()
            return self.get_config()

    def _sanitize(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        cfg["camera_index"] = max(0, int(cfg.get("camera_index", 0)))
        cfg["mirror_x"] = bool(cfg.get("mirror_x", True))
        cfg["display_target"] = (
            cfg.get("display_target")
            if cfg.get("display_target") in ("laptop", "projector")
            else "projector"
        )
        cfg["projector_monitor_index"] = max(0, int(cfg.get("projector_monitor_index", 1)))

        roi = cfg.get("roi", {})
        x_min = float(np.clip(roi.get("x_min", 0.12), 0.0, 0.85))
        y_min = float(np.clip(roi.get("y_min", 0.12), 0.0, 0.85))
        x_max = float(np.clip(roi.get("x_max", 0.88), x_min + 0.1, 1.0))
        y_max = float(np.clip(roi.get("y_max", 0.88), y_min + 0.1, 1.0))
        cfg["roi"] = {
            "x_min": round(x_min, 4),
            "y_min": round(y_min, 4),
            "x_max": round(x_max, 4),
            "y_max": round(y_max, 4),
        }

        cfg["perspective_enabled"] = bool(cfg.get("perspective_enabled", False))
        pts = cfg.get("perspective_points", DEFAULT_CONFIG["perspective_points"])
        if not (isinstance(pts, list) and len(pts) == 4):
            pts = DEFAULT_CONFIG["perspective_points"]
        clean_pts: List[List[float]] = []
        for p in pts:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                clean_pts.append([
                    round(float(np.clip(p[0], 0.0, 1.0)), 4),
                    round(float(np.clip(p[1], 0.0, 1.0)), 4),
                ])
            else:
                clean_pts = self._deep_copy(DEFAULT_CONFIG["perspective_points"])
                break
        cfg["perspective_points"] = clean_pts

        cfg["sensitivity"] = round(float(np.clip(cfg.get("sensitivity", 1.0), 0.4, 2.0)), 3)
        cfg["pinch_threshold"] = round(float(np.clip(cfg.get("pinch_threshold", 0.36), 0.18, 0.70)), 3)
        cfg["smoothing"] = round(float(np.clip(cfg.get("smoothing", 0.65), 0.0, 1.0)), 3)
        cfg["canvas_width"] = max(640, int(cfg.get("canvas_width", 1920)))
        cfg["canvas_height"] = max(480, int(cfg.get("canvas_height", 1080)))
        return cfg

    def _rebuild_homography(self) -> None:
        if not self._config.get("perspective_enabled") or cv2 is None:
            self._homography = None
            return
        src = np.array(self._config["perspective_points"], dtype=np.float32)
        dst = np.array(
            [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]],
            dtype=np.float32,
        )
        try:
            self._homography = cv2.getPerspectiveTransform(src, dst)
        except Exception:
            self._homography = None

    def map_point(self, norm_x: float, norm_y: float) -> Tuple[float, float, bool]:
        """
        Map normalized webcam coordinate (already mirrored if mirror_x is enabled)
        into normalized whiteboard coordinate [0.0..1.0].

        Returns:
            (wb_x, wb_y, in_bounds)
        """
        with self._lock:
            if self._config["perspective_enabled"] and self._homography is not None and cv2 is not None:
                pt = np.array([[[norm_x, norm_y]]], dtype=np.float32)
                warped = cv2.perspectiveTransform(pt, self._homography)
                wx = float(warped[0][0][0])
                wy = float(warped[0][0][1])
            else:
                roi = self._config["roi"]
                span_x = max(0.05, roi["x_max"] - roi["x_min"])
                span_y = max(0.05, roi["y_max"] - roi["y_min"])
                wx = (norm_x - roi["x_min"]) / span_x
                wy = (norm_y - roi["y_min"]) / span_y

            in_bounds = (0.0 <= wx <= 1.0) and (0.0 <= wy <= 1.0)
            wx = float(np.clip(wx, 0.0, 1.0))
            wy = float(np.clip(wy, 0.0, 1.0))
            return wx, wy, in_bounds

    def effective_pinch_threshold(self) -> float:
        """Scale base pinch threshold using user sensitivity (higher sensitivity = easier pinch)."""
        with self._lock:
            base = float(self._config["pinch_threshold"])
            sens = float(self._config["sensitivity"])
            # sensitivity 1.0 -> base, 1.5 -> slightly wider pinch trigger, 0.5 -> tighter pinch
            adjusted = base * (0.75 + 0.25 * sens)
            return float(np.clip(adjusted, 0.16, 0.72))
