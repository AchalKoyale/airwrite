"""
Real-Time Webcam Hand Tracking Engine for AIRWRITE.

Uses:
- OpenCV VideoCapture for real-time webcam frames
- MediaPipe HandLandmarker (Tasks Vision API, with Solutions fallback if present)
- One Euro Filter for low-latency jitter reduction & smooth air writing
- Calibration coordinate mapping & GestureRecognizer integration
"""

from __future__ import annotations

import math
import os
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import cv2
except ImportError:
    cv2 = None
import numpy as np

from calibration import CalibrationManager
from gesture_recognition import Gesture, GestureRecognizer, GestureResult


BASE_DIR = Path(__file__).resolve().parent
_IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
MODEL_DIR = (Path("/tmp/airwrite") if _IS_VERCEL else BASE_DIR) / "models"
MODEL_PATH = MODEL_DIR / "hand_landmarker.task"
HAND_LANDMARKER_URL = (
    "https://storage.googleapis.com/mediapipe-models/"
    "hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
)

HAND_CONNECTIONS: Tuple[Tuple[int, int], ...] = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
)


class _LowPassFilter:
    def __init__(self) -> None:
        self._y: Optional[float] = None

    def reset(self) -> None:
        self._y = None

    def filter(self, value: float, alpha: float) -> float:
        if self._y is None:
            self._y = value
        else:
            self._y = alpha * value + (1.0 - alpha) * self._y
        return self._y


class OneEuroFilter:
    """Adaptive 1-Euro filter: heavy smoothing when slow, near-zero lag when fast."""

    def __init__(self, min_cutoff: float = 1.6, beta: float = 0.08, d_cutoff: float = 1.0) -> None:
        self._min_cutoff = min_cutoff
        self._beta = beta
        self._d_cutoff = d_cutoff
        self._x_filter = _LowPassFilter()
        self._dx_filter = _LowPassFilter()
        self._last_time: Optional[float] = None
        self._last_raw: Optional[float] = None

    def reset(self) -> None:
        self._x_filter.reset()
        self._dx_filter.reset()
        self._last_time = None
        self._last_raw = None

    def configure(self, min_cutoff: float, beta: float) -> None:
        self._min_cutoff = max(0.2, min_cutoff)
        self._beta = max(0.0, beta)

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2.0 * math.pi * max(1e-5, cutoff))
        return 1.0 / (1.0 + tau / max(1e-5, dt))

    def filter(self, value: float, timestamp: float) -> float:
        if self._last_time is None or self._last_raw is None:
            self._last_time = timestamp
            self._last_raw = value
            return self._x_filter.filter(value, 1.0)

        dt = max(1e-4, timestamp - self._last_time)
        dx = (value - self._last_raw) / dt
        edx = self._dx_filter.filter(dx, self._alpha(self._d_cutoff, dt))
        cutoff = self._min_cutoff + self._beta * abs(edx)
        alpha = self._alpha(cutoff, dt)
        filtered = self._x_filter.filter(value, alpha)

        self._last_time = timestamp
        self._last_raw = value
        return filtered


def ensure_hand_landmarker_model(model_path: Path = MODEL_PATH) -> Path:
    model_path.parent.mkdir(parents=True, exist_ok=True)
    if model_path.exists() and model_path.stat().st_size > 100_000:
        return model_path
    urllib.request.urlretrieve(HAND_LANDMARKER_URL, str(model_path))
    return model_path


class HandTracker:
    """Real-time webcam + MediaPipe HandLandmarker tracker."""

    def __init__(
        self,
        calibration: CalibrationManager,
        on_frame_update: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self._calibration = calibration
        self._on_frame_update = on_frame_update
        self._gesture_recognizer = GestureRecognizer()

        self._filter_x = OneEuroFilter(min_cutoff=1.8, beta=0.10)
        self._filter_y = OneEuroFilter(min_cutoff=1.8, beta=0.10)

        self._lock = threading.RLock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._cap: Optional[cv2.VideoCapture] = None
        self._current_camera_index: int = int(calibration.get_config()["camera_index"])

        self._latest_jpeg: Optional[bytes] = None
        self._latest_status: Dict[str, Any] = {
            "camera_active": False,
            "camera_index": self._current_camera_index,
            "camera_error": None,
            "hand_detected": False,
            "gesture": Gesture.IDLE,
            "gesture_label": "Standby",
            "pinch_distance": 1.0,
            "pinch_ratio": 1.0,
            "pointer": None,
            "fps": 0.0,
            "model_ready": MODEL_PATH.exists(),
        }
        self._landmarker = None
        self._mp = None
        self._use_tasks_api = True
        self._last_timestamp_ms = 0

    def _init_mediapipe(self) -> None:
        if self._landmarker is not None:
            return
        import mediapipe as mp

        self._mp = mp
        if hasattr(mp, "tasks") and hasattr(mp.tasks, "vision") and hasattr(mp.tasks.vision, "HandLandmarker"):
            model_path = ensure_hand_landmarker_model()
            vision = mp.tasks.vision
            base_options = mp.tasks.BaseOptions(model_asset_path=str(model_path))
            options = vision.HandLandmarkerOptions(
                base_options=base_options,
                running_mode=vision.RunningMode.VIDEO,
                num_hands=1,
                min_hand_detection_confidence=0.55,
                min_hand_presence_confidence=0.55,
                min_tracking_confidence=0.55,
            )
            self._landmarker = vision.HandLandmarker.create_from_options(options)
            self._use_tasks_api = True
        elif hasattr(mp, "solutions") and hasattr(mp.solutions, "hands"):
            self._landmarker = mp.solutions.hands.Hands(
                static_image_mode=False,
                max_num_hands=1,
                min_detection_confidence=0.6,
                min_tracking_confidence=0.6,
            )
            self._use_tasks_api = False
        else:
            raise RuntimeError("Unsupported MediaPipe installation: neither tasks.vision nor solutions.hands found.")

        with self._lock:
            self._latest_status["model_ready"] = True

    def _open_camera(self, index: int) -> Optional[Any]:
        if cv2 is None:
            return None
        backends = [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY] if os.name == "nt" else [cv2.CAP_ANY]
        for backend in backends:
            cap = cv2.VideoCapture(index, backend)
            if cap is not None and cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
                cap.set(cv2.CAP_PROP_FPS, 30)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                ret, frame = cap.read()
                if ret and frame is not None:
                    return cap
            if cap is not None:
                cap.release()
        return None

    def enumerate_cameras(self, max_index: int = 4) -> List[Dict[str, Any]]:
        if cv2 is None:
            return []
        cameras: List[Dict[str, Any]] = []
        with self._lock:
            active_idx = self._current_camera_index if self._running and self._cap is not None else None

        prev_log_level = None
        try:
            prev_log_level = cv2.getLogLevel()
            cv2.setLogLevel(0)
        except Exception:
            pass

        try:
            for idx in range(max_index):
                if active_idx is not None and idx == active_idx:
                    cameras.append({
                        "index": idx,
                        "label": f"Camera {idx} (Active)",
                        "available": True,
                    })
                    continue
                cap = self._open_camera(idx)
                if cap is not None:
                    ret, _ = cap.read()
                    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                    cap.release()
                    if ret:
                        cameras.append({
                            "index": idx,
                            "label": f"Camera {idx} ({w}x{h})" if w and h else f"Camera {idx}",
                            "available": True,
                        })
        finally:
            if prev_log_level is not None:
                try:
                    cv2.setLogLevel(prev_log_level)
                except Exception:
                    pass
        return cameras

    def start(self, camera_index: Optional[int] = None) -> Dict[str, Any]:
        if cv2 is None or _IS_VERCEL:
            with self._lock:
                self._latest_status["camera_active"] = False
                self._latest_status["camera_error"] = (
                    "Server-side OpenCV webcam tracking requires running locally (py app.py). "
                    "Use Mouse / Touch drawing in cloud mode."
                )
                return self.get_status()
        with self._lock:
            if camera_index is not None:
                self._current_camera_index = max(0, int(camera_index))
                self._calibration.update({"camera_index": self._current_camera_index}, persist=True)
            else:
                self._current_camera_index = int(self._calibration.get_config()["camera_index"])

            if self._running:
                return self.get_status()

            self._running = True
            self._latest_status["camera_error"] = None
            self._latest_status["camera_index"] = self._current_camera_index
            self._thread = threading.Thread(target=self._run_loop, name="AirWriteTracker", daemon=True)
            self._thread.start()
            return self.get_status()

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            self._running = False
            thread = self._thread
            self._thread = None

        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

        with self._lock:
            self._latest_status["camera_active"] = False
            self._latest_status["hand_detected"] = False
            self._latest_status["gesture"] = Gesture.IDLE
            self._latest_status["gesture_label"] = "Camera Stopped"
            self._latest_status["pointer"] = None
            self._latest_jpeg = None
            return self.get_status()

    def switch_camera(self, camera_index: int) -> Dict[str, Any]:
        target_idx = max(0, int(camera_index))
        with self._lock:
            if self._running and self._current_camera_index == target_idx and self._latest_status.get("camera_active"):
                return self.get_status()
        self.stop()
        return self.start(camera_index=target_idx)

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._latest_status)

    def get_latest_jpeg(self) -> Optional[bytes]:
        with self._lock:
            return self._latest_jpeg

    def _apply_smoothing_config(self, cfg: Dict[str, Any]) -> None:
        s = float(cfg.get("smoothing", 0.65))
        # smoothing=0 -> min_cutoff=4.0, beta=0.25 (very responsive)
        # smoothing=1 -> min_cutoff=0.7, beta=0.02 (very smooth)
        min_cutoff = 4.0 - 3.3 * s
        beta = 0.22 - 0.19 * s
        self._filter_x.configure(min_cutoff=min_cutoff, beta=beta)
        self._filter_y.configure(min_cutoff=min_cutoff, beta=beta)

    def _detect_landmarks(self, rgb_frame: np.ndarray) -> Optional[List[Tuple[float, float]]]:
        if self._landmarker is None:
            return None

        if self._use_tasks_api:
            mp_image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb_frame)
            ts_ms = int(time.monotonic() * 1000)
            if ts_ms <= self._last_timestamp_ms:
                ts_ms = self._last_timestamp_ms + 1
            self._last_timestamp_ms = ts_ms
            result = self._landmarker.detect_for_video(mp_image, ts_ms)
            if result and result.hand_landmarks:
                hand = result.hand_landmarks[0]
                return [(float(lm.x), float(lm.y)) for lm in hand]
            return None

        result = self._landmarker.process(rgb_frame)
        if result and result.multi_hand_landmarks:
            hand = result.multi_hand_landmarks[0]
            return [(float(lm.x), float(lm.y)) for lm in hand.landmark]
        return None

    def _draw_preview_overlay(
        self,
        frame: np.ndarray,
        cfg: Dict[str, Any],
        landmarks: Optional[List[Tuple[float, float]]],
        gesture_res: GestureResult,
        fps: float,
    ) -> np.ndarray:
        h, w = frame.shape[:2]

        # Draw ROI or perspective polygon
        if cfg.get("perspective_enabled"):
            pts = np.array(
                [[int(p[0] * w), int(p[1] * h)] for p in cfg["perspective_points"]],
                dtype=np.int32,
            )
            cv2.polylines(frame, [pts], isClosed=True, color=(56, 189, 248), thickness=2)
            for idx, (px, py) in enumerate(pts):
                cv2.circle(frame, (int(px), int(py)), 6, (56, 189, 248), -1)
        else:
            roi = cfg["roi"]
            x1, y1 = int(roi["x_min"] * w), int(roi["y_min"] * h)
            x2, y2 = int(roi["x_max"] * w), int(roi["y_max"] * h)
            cv2.rectangle(frame, (x1, y1), (x2, y2), (56, 189, 248), 2)

        if landmarks:
            px_pts = [(int(x * w), int(y * h)) for x, y in landmarks]
            for a, b in HAND_CONNECTIONS:
                cv2.line(frame, px_pts[a], px_pts[b], (148, 163, 184), 2, cv2.LINE_AA)
            for idx, (px, py) in enumerate(px_pts):
                color = (34, 211, 238) if idx in (4, 8) else (226, 232, 240)
                radius = 6 if idx in (4, 8) else 3
                cv2.circle(frame, (px, py), radius, color, -1, cv2.LINE_AA)

            # Pinch indicator line between thumb (4) and index (8)
            line_color = (52, 211, 153) if gesture_res.is_drawing else (248, 113, 113)
            cv2.line(frame, px_pts[4], px_pts[8], line_color, 2, cv2.LINE_AA)

        # HUD top bar
        cv2.rectangle(frame, (0, 0), (w, 38), (11, 17, 32), -1)
        badge_color = (52, 211, 153) if gesture_res.is_drawing else (
            (251, 191, 36) if gesture_res.is_erasing else (
                (56, 189, 248) if gesture_res.is_pointer else (148, 163, 184)
            )
        )
        cv2.putText(
            frame,
            f"{gesture_res.label}  |  {fps:.0f} FPS",
            (12, 25),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.62,
            badge_color,
            2,
            cv2.LINE_AA,
        )
        return frame

    def _run_loop(self) -> None:
        try:
            self._init_mediapipe()
        except Exception as exc:
            with self._lock:
                self._latest_status["camera_active"] = False
                self._latest_status["camera_error"] = f"MediaPipe init failed: {exc}"
                self._running = False
            if self._on_frame_update is not None:
                self._on_frame_update(self.get_status())
            return

        cap = self._open_camera(self._current_camera_index)
        if cap is None:
            with self._lock:
                self._latest_status["camera_active"] = False
                self._latest_status["camera_error"] = (
                    f"Unable to open webcam index {self._current_camera_index}. "
                    "Check permissions/connection or use mouse fallback."
                )
                self._running = False
            if self._on_frame_update is not None:
                self._on_frame_update(self.get_status())
            return

        self._cap = cap
        with self._lock:
            self._latest_status["camera_active"] = True
            self._latest_status["camera_error"] = None

        self._gesture_recognizer.reset()
        self._filter_x.reset()
        self._filter_y.reset()

        prev_time = time.monotonic()
        fps_ema = 30.0
        was_hand_detected = False
        read_failures = 0

        try:
            while True:
                with self._lock:
                    if not self._running:
                        break

                ret, frame = cap.read()
                if not ret or frame is None:
                    read_failures += 1
                    if read_failures > 45:
                        with self._lock:
                            self._latest_status["camera_active"] = False
                            self._latest_status["camera_error"] = (
                                "Camera stopped returning frames. It may be in use by another app or disconnected."
                            )
                            self._running = False
                        if self._on_frame_update is not None:
                            self._on_frame_update(self.get_status())
                        break
                    time.sleep(0.02)
                    continue
                read_failures = 0

                cfg = self._calibration.get_config()
                self._apply_smoothing_config(cfg)

                if cfg.get("mirror_x", True):
                    frame = cv2.flip(frame, 1)

                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                landmarks = self._detect_landmarks(rgb)

                now = time.monotonic()
                dt = max(1e-4, now - prev_time)
                prev_time = now
                fps_ema = 0.85 * fps_ema + 0.15 * (1.0 / dt)

                pinch_thresh = self._calibration.effective_pinch_threshold()
                gesture_res = self._gesture_recognizer.update(
                    landmarks,
                    pinch_threshold=pinch_thresh,
                    now=now,
                )

                pointer_info: Optional[Dict[str, Any]] = None
                if landmarks:
                    if not was_hand_detected:
                        self._filter_x.reset()
                        self._filter_y.reset()
                    was_hand_detected = True

                    raw_x, raw_y = landmarks[8]  # Index fingertip
                    # When erasing with closed fist, use palm center (landmark 9) so fist position is steady
                    if gesture_res.is_erasing:
                        raw_x, raw_y = landmarks[9]

                    wb_x, wb_y, in_bounds = self._calibration.map_point(raw_x, raw_y)
                    smooth_x = float(np.clip(self._filter_x.filter(wb_x, now), 0.0, 1.0))
                    smooth_y = float(np.clip(self._filter_y.filter(wb_y, now), 0.0, 1.0))

                    pointer_info = {
                        "x": round(smooth_x, 5),
                        "y": round(smooth_y, 5),
                        "raw_x": round(raw_x, 5),
                        "raw_y": round(raw_y, 5),
                        "in_bounds": in_bounds,
                    }
                else:
                    was_hand_detected = False
                    self._filter_x.reset()
                    self._filter_y.reset()

                annotated = self._draw_preview_overlay(
                    frame.copy(),
                    cfg,
                    landmarks,
                    gesture_res,
                    fps_ema,
                )
                ok, jpg = cv2.imencode(".jpg", annotated, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
                if ok:
                    with self._lock:
                        self._latest_jpeg = jpg.tobytes()

                status_payload = {
                    "camera_active": True,
                    "camera_index": self._current_camera_index,
                    "camera_error": None,
                    "hand_detected": landmarks is not None,
                    "gesture": gesture_res.gesture,
                    "gesture_label": gesture_res.label,
                    "pinch_distance": gesture_res.pinch_distance,
                    "pinch_ratio": gesture_res.pinch_ratio,
                    "is_drawing": gesture_res.is_drawing,
                    "is_erasing": gesture_res.is_erasing,
                    "is_pointer": gesture_res.is_pointer,
                    "swipe": gesture_res.swipe,
                    "shortcut_trigger": gesture_res.shortcut_trigger,
                    "palm_position": gesture_res.palm_position,
                    "orientation_deg": gesture_res.orientation_deg,
                    "confidence": gesture_res.confidence,
                    "fingers_up": gesture_res.fingers_up,
                    "pointer": pointer_info,
                    "fps": round(fps_ema, 1),
                    "model_ready": True,
                }

                with self._lock:
                    self._latest_status = status_payload

                if self._on_frame_update is not None:
                    self._on_frame_update(status_payload)

        finally:
            cap.release()
            self._cap = None
