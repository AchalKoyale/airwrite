"""
Gesture Recognition & Stabilization Module for AIRWRITE.

Detects:
- Index + Thumb Pinch -> DRAW
- Open Palm -> PAUSE
- Closed Fist -> ERASER
- Two Fingers (Index + Middle) -> POINTER
- Horizontal Swipe Left / Right -> Presentation navigation

Includes:
- Scale-invariant pinch normalization (relative to wrist->middle_mcp distance)
- Pinch hysteresis to prevent flickering mid-stroke
- Multi-frame stabilization window to avoid false transitions
- Transition lockout guard to prevent accidental dots when switching gestures
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional, Tuple


class Gesture:
    IDLE = "IDLE"
    DRAW = "DRAW"
    PAUSE = "PAUSE"
    ERASER = "ERASER"
    POINTER = "POINTER"
    THREE_FINGERS = "THREE_FINGERS"
    ROCK_ON = "ROCK_ON"


GESTURE_LABELS: Dict[str, str] = {
    Gesture.IDLE: "Standby",
    Gesture.DRAW: "Pinch • Drawing",
    Gesture.PAUSE: "Open Palm • Paused",
    Gesture.ERASER: "Closed Fist • Eraser",
    Gesture.POINTER: "Two Fingers • Pointer",
    Gesture.THREE_FINGERS: "Three Fingers • Shortcut",
    Gesture.ROCK_ON: "Rock Gesture • Shortcut",
}


@dataclass
class GestureResult:
    gesture: str
    raw_gesture: str
    label: str
    pinch_distance: float
    pinch_ratio: float
    is_drawing: bool
    is_erasing: bool
    is_pointer: bool
    swipe: Optional[str]  # "SWIPE_LEFT" | "SWIPE_RIGHT" | None
    shortcut_trigger: Optional[str]  # Triggered once on entry into THREE_FINGERS / ROCK_ON
    palm_position: Optional[Tuple[float, float]]
    orientation_deg: float
    confidence: float
    fingers_up: Dict[str, bool]


def _dist(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


class GestureRecognizer:
    """Stateful gesture classifier with hysteresis, debounce, and swipe detection."""

    def __init__(
        self,
        stability_frames: int = 3,
        transition_guard_sec: float = 0.14,
        swipe_cooldown_sec: float = 0.90,
    ) -> None:
        self._stability_frames = max(1, stability_frames)
        self._transition_guard_sec = transition_guard_sec
        self._swipe_cooldown_sec = swipe_cooldown_sec

        self._history: Deque[str] = deque(maxlen=self._stability_frames)
        self._committed_gesture: str = Gesture.IDLE
        self._last_non_draw_gesture: str = Gesture.IDLE
        self._draw_guard_until: float = 0.0
        self._was_pinching: bool = False

        # Swipe tracking (timestamp, wrist_x)
        self._wrist_history: Deque[Tuple[float, float]] = deque(maxlen=10)
        self._last_swipe_time: float = 0.0
        self._last_shortcut_time: float = 0.0

    def reset(self) -> None:
        self._history.clear()
        self._committed_gesture = Gesture.IDLE
        self._last_non_draw_gesture = Gesture.IDLE
        self._draw_guard_until = 0.0
        self._was_pinching = False
        self._wrist_history.clear()
        self._last_shortcut_time = 0.0

    @staticmethod
    def _finger_extended(
        pts: List[Tuple[float, float]],
        wrist: Tuple[float, float],
        mcp_idx: int,
        pip_idx: int,
        tip_idx: int,
    ) -> bool:
        """Determine if a finger is extended using wrist-relative distances."""
        tip_d = _dist(pts[tip_idx], wrist)
        pip_d = _dist(pts[pip_idx], wrist)
        mcp_d = _dist(pts[mcp_idx], wrist)
        return tip_d > pip_d * 1.06 and tip_d > mcp_d * 1.15

    @staticmethod
    def _thumb_extended(pts: List[Tuple[float, float]], hand_scale: float) -> bool:
        """Check if thumb tip is meaningfully abducted from index MCP / pinky MCP."""
        thumb_tip = pts[4]
        index_mcp = pts[5]
        pinky_mcp = pts[17]
        return (
            _dist(thumb_tip, pinky_mcp) > hand_scale * 0.95
            and _dist(thumb_tip, index_mcp) > hand_scale * 0.45
        )

    def _detect_swipe(
        self,
        now: float,
        wrist_x: float,
        raw_gesture: str,
    ) -> Optional[str]:
        if raw_gesture in (Gesture.DRAW, Gesture.ERASER):
            self._wrist_history.clear()
            return None

        self._wrist_history.append((now, wrist_x))
        while self._wrist_history and (now - self._wrist_history[0][0]) > 0.45:
            self._wrist_history.popleft()
        if now - self._last_swipe_time < self._swipe_cooldown_sec:
            return None
        if len(self._wrist_history) < 5:
            return None

        t0, x0 = self._wrist_history[0]
        t1, x1 = self._wrist_history[-1]
        dt = t1 - t0
        if dt <= 0.05:
            return None

        dx = x1 - x0
        velocity = dx / dt  # normalized screen widths per second
        if abs(dx) > 0.20 and abs(velocity) > 0.85:
            self._last_swipe_time = now
            self._wrist_history.clear()
            return "SWIPE_RIGHT" if dx > 0 else "SWIPE_LEFT"
        return None

    def update(
        self,
        landmarks: Optional[List[Tuple[float, float]]],
        pinch_threshold: float = 0.36,
        now: Optional[float] = None,
    ) -> GestureResult:
        """
        Classify current frame landmarks into a stabilized gesture.
        landmarks: 21 (x, y) tuples in normalized [0..1] coordinates (already mirrored if configured).
        """
        ts = now if now is not None else time.monotonic()

        if not landmarks or len(landmarks) < 21:
            self._was_pinching = False
            self._history.append(Gesture.IDLE)
            if self._history.count(Gesture.IDLE) >= min(2, self._stability_frames):
                self._committed_gesture = Gesture.IDLE
            self._wrist_history.clear()
            return GestureResult(
                gesture=self._committed_gesture,
                raw_gesture=Gesture.IDLE,
                label=GESTURE_LABELS.get(self._committed_gesture, "No Hand"),
                pinch_distance=1.0,
                pinch_ratio=1.0,
                is_drawing=False,
                is_erasing=False,
                is_pointer=False,
                swipe=None,
                shortcut_trigger=None,
                palm_position=None,
                orientation_deg=0.0,
                confidence=0.0,
                fingers_up={
                    "thumb": False,
                    "index": False,
                    "middle": False,
                    "ring": False,
                    "pinky": False,
                },
            )

        wrist = landmarks[0]
        middle_mcp = landmarks[9]
        hand_scale = max(0.04, _dist(wrist, middle_mcp))
        palm_x = round((wrist[0] + landmarks[5][0] + landmarks[17][0]) / 3.0, 4)
        palm_y = round((wrist[1] + landmarks[5][1] + landmarks[17][1]) / 3.0, 4)
        orientation_deg = round(
            math.degrees(math.atan2(middle_mcp[1] - wrist[1], middle_mcp[0] - wrist[0])),
            1,
        )

        thumb_tip = landmarks[4]
        index_tip = landmarks[8]
        pinch_dist = _dist(thumb_tip, index_tip)
        pinch_ratio = pinch_dist / hand_scale

        # Pinch hysteresis: tighter threshold to enter, wider threshold to release
        enter_thresh = pinch_threshold
        exit_thresh = pinch_threshold * 1.28
        pinch_active = pinch_ratio < (exit_thresh if self._was_pinching else enter_thresh)

        index_up = self._finger_extended(landmarks, wrist, 5, 6, 8)
        middle_up = self._finger_extended(landmarks, wrist, 9, 10, 12)
        ring_up = self._finger_extended(landmarks, wrist, 13, 14, 16)
        pinky_up = self._finger_extended(landmarks, wrist, 17, 18, 20)
        thumb_up = self._thumb_extended(landmarks, hand_scale)

        fingers_up = {
            "thumb": thumb_up,
            "index": index_up,
            "middle": middle_up,
            "ring": ring_up,
            "pinky": pinky_up,
        }

        # Classify raw frame gesture
        # Note: Closed fist can bring thumb close to index; verify not all fingers curled tightly
        curled_count = sum(1 for v in (index_up, middle_up, ring_up, pinky_up) if not v)

        if curled_count == 4 and not thumb_up:
            raw_gesture = Gesture.ERASER
            pinch_active = False
        elif pinch_active and not (middle_up and ring_up and pinky_up and pinch_ratio > enter_thresh * 0.9):
            # Pinching index + thumb to draw
            raw_gesture = Gesture.DRAW
        elif index_up and not middle_up and not ring_up and pinky_up:
            raw_gesture = Gesture.ROCK_ON
        elif index_up and middle_up and ring_up and not pinky_up:
            raw_gesture = Gesture.THREE_FINGERS
        elif index_up and middle_up and not ring_up and not pinky_up:
            raw_gesture = Gesture.POINTER
        elif index_up and middle_up and ring_up and pinky_up:
            raw_gesture = Gesture.PAUSE
        elif curled_count == 4:
            raw_gesture = Gesture.ERASER
        else:
            raw_gesture = Gesture.PAUSE

        self._was_pinching = raw_gesture == Gesture.DRAW

        # Stabilize across consecutive frames (faster exit from DRAW on clear release, steady entry)
        self._history.append(raw_gesture)
        required = self._stability_frames if raw_gesture != self._committed_gesture else 1

        shortcut_trigger: Optional[str] = None
        if self._history.count(raw_gesture) >= required:
            if raw_gesture != self._committed_gesture:
                prev = self._committed_gesture
                self._committed_gesture = raw_gesture
                if raw_gesture == Gesture.DRAW and prev in (Gesture.ERASER, Gesture.POINTER):
                    self._draw_guard_until = ts + self._transition_guard_sec
                if raw_gesture in (Gesture.THREE_FINGERS, Gesture.ROCK_ON) and (ts - self._last_shortcut_time) > 1.2:
                    self._last_shortcut_time = ts
                    shortcut_trigger = raw_gesture
                if raw_gesture != Gesture.DRAW:
                    self._last_non_draw_gesture = raw_gesture

        # Anti-accidental stroke guard right after switching from Eraser/Pointer -> Draw
        active_gesture = self._committed_gesture
        if active_gesture == Gesture.DRAW and ts < self._draw_guard_until:
            active_gesture = Gesture.PAUSE

        swipe = self._detect_swipe(ts, wrist[0], raw_gesture)

        confidence = self._history.count(self._committed_gesture) / max(1, len(self._history))

        return GestureResult(
            gesture=active_gesture,
            raw_gesture=raw_gesture,
            label=GESTURE_LABELS.get(active_gesture, active_gesture),
            pinch_distance=round(pinch_dist, 4),
            pinch_ratio=round(pinch_ratio, 4),
            is_drawing=(active_gesture == Gesture.DRAW),
            is_erasing=(active_gesture == Gesture.ERASER),
            is_pointer=(active_gesture == Gesture.POINTER),
            swipe=swipe,
            shortcut_trigger=shortcut_trigger,
            palm_position=(palm_x, palm_y),
            orientation_deg=orientation_deg,
            confidence=round(confidence, 2),
            fingers_up=fingers_up,
        )
